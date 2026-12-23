# ReceiptGuard AI

[![CI](https://github.com/arkar17/receiptguard-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/arkar17/receiptguard-ai/actions/workflows/ci.yml)

An AI-assisted payment receipt reviewer for Telegram, built for shops in Myanmar that accept mobile-wallet transfers. It reads a receipt image, checks the AI's answer with fixed rules, verifies signed AI-generation credentials where they exist, and explains what a person should check next.

**Status: proof of concept (v0.1.0).** It assists a human reviewer. It does not verify payments, does not prove that a receipt is genuine, and does not detect AI-generated images in general.

> A portfolio project. The customer, *Meridian Commerce Myanmar*, is fictional.

## Business problem

Many merchants in Myanmar accept a screenshot as proof of a mobile-wallet or bank transfer. Staff check these by eye. That is slow and inconsistent, and edited or fabricated screenshots get through. Many receipts are in Burmese or mixed Burmese and English.

The dangerous failure is false reassurance: a tool that says "looks fine" when it does not know. ReceiptGuard is designed to say "inconclusive" in that case, and always sends the reviewer back to the bank or wallet app.

## What is demonstrated, and what is not

| Capability | Status | Evidence |
| --- | --- | --- |
| Verify a signed AI-generation credential (C2PA) in an image | **Demonstrated** on one real AI-generated image | [G5.11](docs/reports/G5.11-completion-report.md), [G5.12](docs/reports/G5.12-completion-report.md) |
| Telegram → Gemini → Telegram, end to end | **Demonstrated** in restricted, owner-run sessions | [G4.3.2](docs/reports/G4.3.2-live-integration-report.md), [G5.10](docs/reports/G5.10-evaluation-review.md) |
| Extract fields from a receipt | **Demonstrated on individual samples.** No accuracy rate | [G2.2](docs/reports/G2.2-R2-live-experiment-report.md), [G5.9](docs/reports/G5.9-final-evaluation-report.md) |
| Reject unsafe or malformed input, survive provider failures | **Tested offline** | [Test suite](tests/unit) |
| Detect edited receipts | **Not established.** 0 of 5 flagged in the first run. 1 of 3 in a later targeted run, where one got no result | [G5.5](docs/reports/G5.5-evaluation-review.md), [G5.7](docs/reports/G5.7-targeted-evaluation-review.md) |
| Detect AI-generated images without a credential | **Not established.** The tested classifier missed the only known AI image | [G5.11](docs/reports/G5.11-completion-report.md) |
| Confirm that a payment happened or is authentic | **Not performed.** Out of scope | — |
| Customer use, deployment, PDF receipts | **Not available** | [G3-SEC-01](docs/security/G3-SEC-01.md) |

## Architecture

A modular monolith. Telegram is a thin edge around a core that does not depend on it.

```mermaid
flowchart LR
    U[Allow-listed user] -->|image| T[Telegram adapter<br/>private chat only]
    T --> B[Original bytes in memory]
    B --> P[C2PA provenance check<br/>isolated process, no network]
    B --> D[File and image inspection<br/>size, signature, bounded decode]
    D --> Q[Local quality screen]
    D --> G[Gemini adapter<br/>one request, no retries]
    G --> V[Bounded parser and<br/>strict schema validation]
    V --> R[Rule checks<br/>amount, date, completeness]
    Q --> R
    R --> C[Combined evidence policy]
    P --> C
    G -. failure .-> C
    C --> M[Plain-language report]
    M --> H[Human checks the bank or wallet app]
    X[Detectra classifier<br/>research only] -. not connected .- C
```

More detail: [architecture overview](docs/architecture/architecture-overview.md), [data contracts](docs/architecture/data-contracts.md), [decision records](docs/adr).

## Receipt processing workflow

1. **Admit.** Only an allow-listed person in a private chat is served. Everyone else is ignored without a reply.
2. **Download in memory** with a hard byte limit. Nothing is written to disk by the general pipeline.
3. **Check provenance** on the untouched original bytes, before anything can strip the metadata.
4. **Inspect and decode** the file within fixed size and pixel limits.
5. **Extract** the transaction and visual observations with Gemini, as structured JSON.
6. **Validate** the response, then apply fixed rules. The AI never decides the verdict.
7. **Combine** the independent evidence and send one report.

The general pipeline runs offline with mock transports. Only separate, one-use session runners can contact live services, and each needs an explicit authorization flag.

## Validation layers

| Layer | What it does |
| --- | --- |
| Access | Numeric allow-list. An empty list denies everyone |
| File | Size limit, signature at byte zero, name and MIME consistency |
| Image | Container checks, one frame, pixel limits, decompression bounds |
| Transport | Fixed host, 512 KiB response cap, no redirects, no retries |
| Response | 128 KiB JSON limit, nesting limit, duplicate-key rejection, strict Pydantic contracts |
| Amount | Compares the printed amount with the extracted number, including Myanmar digits |
| Date | Re-reads the printed date without AI. Withholds ambiguous or conflicting dates |
| Quality | Weak or blurred images lead to "inconclusive", not reassurance |
| Provenance | Trusted signer, valid signature and intact content binding are all required |
| Policy | Versioned rules. A provider failure cannot remove a verified finding |

## AI model selection

| Model | Role | Reason |
| --- | --- | --- |
| `gemini-3.5-flash-lite` | Receipt extraction | Reads images, returns structured output, and suited a zero-budget proof of concept. Pinned, with no automatic fallback |
| `gemini-3.8-flash` | Optional comparison model | Selectable in the offline adapter. No comparison has been run |
| Detectra v3 (ONNX) | Research only | Small, local and MIT-licensed. It failed our check, so it is disabled |

The provider sits behind a small async interface, so another model can be added without touching the rules or the bot.

## C2PA provenance verification

Some image generators sign their output with a [C2PA](https://c2pa.org) content credential. ReceiptGuard verifies it locally with the official `c2pa-python` library against a pinned copy of the C2PA trust list.

- A verified AI statement leads the report: "AI-generated image detected", with the signer's name.
- Untrusted, invalid or missing credentials give "Image origin: Unknown". They are never treated as proof either way.
- If the check cannot run, the report says so.

**The limit matters.** Screenshots and chat apps usually remove the credential, so most AI-made receipts will show no provenance. Verified AI origin is also not proof of fraud.

## Experimental Detectra results

We tested whether a pixel classifier could cover images without a credential. It runs locally in a sandboxed process. The publisher's threshold is a raw score of +0.10.

| Input | Count | Flagged as AI | Raw score |
| --- | ---: | ---: | --- |
| Known AI-generated receipt | 1 | **0 (missed)** | −1.284 |
| Real receipt, redacted | 1 | 0 | −7.254 |
| Program-made test images | 14 | 0 | −9.484 to −7.508 |

We did not lower the threshold to fit one image. The classifier stays out of the product, and a test enforces that. Sixteen images cannot establish an accuracy rate. See the [detector research](docs/reports/G5.11-detector-research.md).

## Technology stack

Python 3.13 · uv · Pydantic v2 · google-genai · python-telegram-bot · c2pa-python · Pillow · HTTPX · ONNX Runtime and NumPy (research only) · pytest · Ruff · mypy (strict) · GitHub Actions

## Local installation

Requires [uv](https://docs.astral.sh/uv/) and Git. Use **macOS on Apple silicon** for the full project: the provenance check depends on the macOS sandbox. On other systems it reports itself as unavailable and some tests will fail.

```bash
git clone https://github.com/arkar17/receiptguard-ai.git
cd receiptguard-ai
uv sync --locked
```

Optional: download the pinned trust list and research model (about 44 MB). Both are checked by size and SHA-256 and are not part of this repository.

```bash
uv run --locked python -m tools.origin_artifacts --fetch
```

## Safe offline demo

No API key, network access or receipt image is needed.

```bash
uv run --locked --offline python -m tools.public_demo
```

It prints seven reports made by the real policy and report code. The receipts are fictional and the provenance states are simulated. You can also read the [saved report previews](docs/previews/G5.12-telegram-previews.md).

> **Do not run the commands in [docs/runbooks](docs/runbooks).** They record closed or restricted live sessions, need private files that are not published, and could contact live services. Never send real customer receipts to this software.

## Configuration

The demo and tests need no configuration. For development, copy the placeholders:

```bash
cp .env.example .env    # git-ignored, never commit it
```

| Variable | Default | Meaning |
| --- | --- | --- |
| `APP_ENV` | `development` | `development`, `test` or `production` |
| `LOG_LEVEL` | `INFO` | Standard Python levels |
| `TELEGRAM_BOT_TOKEN` | *(empty)* | Secret. Empty means not configured |
| `GEMINI_API_KEY` | *(empty)* | Secret. A key alone never enables network access |
| `ALLOWED_TELEGRAM_USER_IDS` | `[]` | JSON array, for example `[123456789]`. Empty denies everyone |
| `MAX_FILE_SIZE_MB` | `10` | 1–20 MiB |
| `MAX_IMAGE_WIDTH`, `MAX_IMAGE_HEIGHT` | `8192` | 1–8192 pixels |
| `MAX_IMAGE_PIXELS` | `20000000` | 1–20,000,000 |
| `MAX_PDF_PAGES` | `5` | 1–20. Reserved, PDF is not supported yet |
| `MAX_CONCURRENT_ANALYSES` | `3` | 1–10 |

Load settings only through `app.config.load_settings()`. Its errors never contain the supplied values.

## Testing

```bash
uv run --locked --offline pytest -q
uv run --locked --offline ruff check .
uv run --locked --offline ruff format --check .
uv run --locked --offline mypy app tests tools
```

Tests use synthetic fixtures and mock transports, ignore your `.env`, and block Python network connections. A few tests skip in a fresh clone because they need private images, the downloaded model, or the exact macOS fonts used to draw the test receipts. CI runs the same checks without any secrets.

## Engineering achievements

- **Independent evidence.** Provenance, AI extraction and rule checks fail separately. Losing Gemini does not lose a verified finding.
- **The AI is untrusted input.** Strict contracts and fixed rules stand between the model and the verdict.
- **Real defects led to real controls.** A day/month swap in a live test became a date check that uses no AI. A false negative became a policy that abstains on incomplete evidence.
- **One-use live experiments.** Each run reserves its attempt on disk before sending, so a crash cannot cause a silent repeat.
- **Isolated native code.** Credential parsing and inference run in a short-lived process without network, file writes or credentials.
- **Honest evaluation.** Failed runs, missed detections and our own process errors are kept in the [gate reports](docs/reports).
- **More than 1,400 offline tests** with strict typing.

## Known limitations

- All evaluations are very small. No accuracy, precision or recall figure is claimed.
- Edited receipts are mostly not caught. Myanmar receipts are sometimes read as other documents.
- Provenance works only while a trusted credential is still in the file.
- The signer certificate on the demonstrated image expires in April 2027, and its result may change after that.
- Provenance checks need macOS. Linux needs an equivalent sandbox first.
- PDF receipts are blocked by an open [dependency security decision](docs/security/G3-SEC-01.md).
- Pillow 13.0.0 has one open advisory (GHSA-rr9w-vmjp-9cg9) in `ImageMath`, which this project does not use.
- Burmese wording still needs review by a native speaker.
- There is no deployment, user interface, database or production monitoring.

See the [risk register](docs/RISK_REGISTER.md).

## Roadmap

1. Collect a larger, consented and independent evaluation set.
2. Improve Myanmar document classification and field completeness.
3. Provide a Linux sandbox so the provenance check can be deployed.
4. Resolve PDF support safely.
5. Look for a receipt-specific way to assess images without credentials.
6. Match receipts against real bank or wallet records. Only this can confirm a payment.

## Engineering record

The project was built in reviewed stages called gates (G1 to G6). The [progress log](docs/PROJECT_PROGRESS.md) and [reports](docs/reports) are published as written, including failures. Commit IDs in them refer to the private development repository. This public repository starts from a reviewed snapshot.

## Licence and third-party material

**No licence has been chosen for this project yet, so all rights are reserved.** You can read the code here, but no permission to reuse it is given.

Dependencies are installed from PyPI under their own licences and are not copied here. Most are MIT, BSD or Apache-2.0. `python-telegram-bot` is LGPL-3.0-only, and `certifi` and `pathspec` are MPL-2.0. The optional downloads are also not redistributed: the C2PA trust list (CC BY 4.0) and Detectra v3 (MIT). Product names belong to their owners. This project is not affiliated with or endorsed by them.
