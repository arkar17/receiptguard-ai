# ReceiptGuard AI — Project Progress

| Field | Value |
| --- | --- |
| Project | ReceiptGuard AI — Telegram-first, Burmese/English, AI-assisted payment receipt analysis |
| Current gate | G6.1 — GitHub publication and portfolio preparation |
| G1.1 status | Conditionally accepted at `2e1335d` for offline development only |
| Next decision | Owner authorization for one G5.12-DEMO-2 session. DEMO-1 is spent. G3.3 deferred under G3-SEC-01. |
| Last updated | 2026-12-23 |

## Roadmap

| Gate | Name | Status |
| --- | --- | --- |
| G0 | Customer Discovery (incl. G0.1 stakeholder discovery & requirements validation) | Completed |
| **G1.1** | **Project Foundation** | Implemented (`9fb7a9c`); review failed on R-01 |
| **G1.1-R1** | **Foundation Security and Reliability Remediation** | Conditionally accepted for offline work |
| G1.2 | Technical Architecture and Data Contracts | Conditionally complete offline |
| G1.2.1 | Domain Models and Structured Data Contracts | Conditionally accepted at `0c0d380` for offline progression |
| G1.2.2 | AI Provider Interfaces and Dependency Injection | Conditionally accepted at `0196807` for offline progression |
| G1.2.3 | Safe Error Contracts and Architecture Verification | Conditionally complete at `ce7fe2a` |
| G2 | AI Proof of Concept | CONDITIONAL PASS for integration approved by owner, strict extraction FAIL preserved |
| G2.1 | Gemini SDK | Provisionally accepted for offline work |
| G2.1-R | Integration review and one-shot transport preparation | Offline checks complete |
| G2.2 | Live experiment | Two earlier outcomes unresolved, R2 strict extraction failed |
| G2.2-R1 | Synthetic evaluation and failure diagnostics | Offline diagnostics implemented |
| G2.2-R2 | Authorized synthetic diagnostic run | Owner reports HTTP 200, 13/14 fields matched, strict FAIL |
| G2.2-R3 | Integration closeout review | Conditional closure approved by owner |
| G3 | Document Processing | Incomplete, image-only preparation implemented |
| G3.1 | File inspection and validation | Accepted at engineering report review |
| G3.2 | Image processing | Accepted at report review |
| G3.3 | PDF processing | Deferred under [G3-SEC-01](security/G3-SEC-01.md) |
| G3.4-A | Image-only preparation | Accepted at report review |
| G4.0 | Receipt assessment and evidence policy | Accepted at report review |
| G4.1 | Telegram command foundation | Accepted at engineering report review |
| G4.2 | Bounded receipt workflow | Accepted at engineering report review |
| G4.3.1 | Restricted session | Offline preparation complete, 792 tests passed |
| G4.3.2 | Controlled synthetic experiment | [PASS on owner-reported evidence](reports/G4.3.2-live-integration-report.md) |
| G5.1 | Evaluation dataset and ground truth | Accepted at report review |
| G5.2 | Evaluation metrics | Offline checks passed |
| G5.3.1 | Development runner | Prepared, engineering review pending |
| G5.1-R1 | Development corrections | [Offline checks passed](reports/G5.1-R1-completion-report.md) |
| G5.3.2 | Development evaluation | Partial and incomplete: 6 of 14 attempted after R1, 8 unattempted |
| G5.3.2-R1 | [Continuation](runbooks/G5.3.2-R1-continuation.md) | Ran once; stopped at f04-clean invalid response. Reports preserved |
| G5.4 | Accuracy, reliability and explainability | [Implemented offline](reports/G5.4-completion-report.md), 1015 tests |
| G5.5 | Post-improvement development run (G5.4-DEV-1) | [Execution PASS, detection readiness FAIL](reports/G5.5-evaluation-review.md). Reports preserved |
| G5.6 | Detection and reliability remediation | [Implemented offline](reports/G5.6-completion-report.md), 1090 tests |
| G5.7 | Targeted evaluation (G5.6-TGT-1) | [Execution PASS, targeted FAIL](reports/G5.7-targeted-evaluation-review.md): 9 pass, 2 fail, 1 not evaluated. Run closed, artifacts preserved |
| G5.8 | Restricted Telegram MVP demonstration | [Closed](reports/G5.8-live-demonstration-report.md) · Technical PASS · Business FAIL |
| G5.8.1 | English Telegram reports | [Ready for review](reports/G5.8.1-completion-report.md) · 1,142 tests |
| G5.9 | Restricted KBZPay evaluation | [Initial implementation](reports/G5.9-completion-report.md) · G5.9 and R1 spent |
| G5.9-R2 | Transaction time compatibility | Spent. HTTP 503, no assessment |
| G5.9-R3 | One authorized recovery run | [Recognition PASS, date FAIL, inconclusive](reports/G5.9-final-evaluation-report.md) |
| G5.9-R4 | Receipt date check and closeout | [Implemented offline](reports/G5.9-R4-completion-report.md), 1,289 tests |
| G5.10 | AI-generated receipt feasibility | [Extraction PASS, detection objective NOT MET](reports/G5.10-evaluation-review.md) · Live check spent |
| G5.11 | Local AI-origin detection and provenance | [Provenance verified, classifier missed](reports/G5.11-completion-report.md) · 1,379 tests |
| G5.12 | Combined evidence and Telegram integration | [Ready offline](reports/G5.12-completion-report.md) · DEMO-1 completed · [DEMO-2 authorization pending](runbooks/G5.12-demo.md) · 1,421 tests |
| G6.1 | GitHub publication and portfolio preparation | [Sanitized public snapshot](reports/G6.1-publication-report.md) · 1,424 tests |
| G6 | Security and Privacy | Not started |
| G7 | Cloud Deployment | Not started |
| G8 | Customer Acceptance | Not started |
| G9 | Portfolio Completion | Not started |

## Completed work

**Before G1.1 (reported by project owner):** customer and stakeholder
discovery; V1 scope; Telegram as sole V1 interface; Burmese + English
mandatory; Gemini as initial provider; zero-budget constraint; local tooling
installed; Telegram bot registered; Gemini API key created in a dedicated
free-tier Google project. *Credentials were not shared with the implementer and
API connectivity has not been verified.*

**G1.1:**
- uv-managed Python 3.13 project (`pyproject.toml`, `.python-version`, `uv.lock`, `.venv`).
- `app/config.py`: typed `AppSettings`, validation, `SecretStr` secrets,
  credential accessors, secret-safe `load_settings()`.
- `app/logging_config.py`: idempotent stdlib logging, UTC timestamps, HTTP-client loggers capped.
- Package boundaries (`api`, `bot`, `providers`, `schemas`, `services`, `security`) documented, no code.
- 108 offline tests with environment isolation and a network guard.
- Ruff lint/format and strict mypy configuration.
- `.gitignore`, `.env.example`.
- Documentation: README, requirements baseline, architecture overview,
  ADR-0001..0003, security baseline, evaluation plan, this file, G1.1 report.
- Local Git repository with one foundation commit (no remote).

**G1.1 implementation-agent review (2026-12-14):** failed — blocking finding R-01
(`load_settings()` retained the raw `ValidationError` in `__context__`), plus
R-02…R-10 (non-blocking). The review was performed by the same AI agent that
implemented G1.1, so it is not fully independent.

**G1.1-R1 remediation:**
- R-01/R-03: `load_settings()` raises a sanitised `ConfigurationError` after the
  handler (no `__cause__`/`__context__`), withholds unknown key names, and also
  handles `SettingsError`, `UnicodeDecodeError` and env-file `OSError`.
- R-02: case-insensitive removal of settings variables in tests.
- R-05: receipt-like images/PDFs ignored everywhere; `.envrc`, secret config
  files and rotated logs ignored.
- R-06/R-07: real UTC test under Asia/Yangon; log level validated before any
  logging state changes.
- R-04, R-08, R-09, R-10: documented; R-04 and R-08 remain open (deferred).
- 132 tests: 30 new regression tests added, 6 superseded `load_settings` tests removed (net +24).

**G1.2.1** — [Contracts](architecture/data-contracts.md) implement ReceiptDocument,
DocumentMetadata, ExtractedTransaction, AIObservation, Evidence, ProviderAnalysis,
AnalysisResult and eight enums. No provider compatibility, document inspection,
assessment or AI accuracy claims. [Verification report](reports/G1.2.1-completion-report.md)
records 281 passing tests including 149 new schema cases, environment overrides
and outbound-denied reruns, clean Ruff and strict mypy, unchanged lock and dependencies.

**G1.2.2** — Async AIProvider protocol, constructor-injected ProviderInvocationService,
test-only FakeAIProvider and isolated import, cancellation and validation tests.
[Verification report](reports/G1.2.2-completion-report.md) records 281 existing
plus 14 new tests, 295 passing in normal, environment-override and outbound-denied
runs. Ruff and strict mypy passed. Dependencies unchanged. Internal exceptions
remain sensitive. No live provider, Telegram integration or assessment engine.

**G1.2.3** — [Verification report](reports/G1.2.3-completion-report.md).
Implemented controlled processing errors, the 128 KiB UTF-8 response parser
with 16-container nesting guard and duplicate checks (S-01, parser portion of
S-02), and detached invocation failures (S-05). Preserved cancellation and
strict JSON forms. All 353 tests passed, including 58 new cases, in normal,
environment-override and outbound-denied runs. Ruff, strict mypy and lock
checks passed. No provider SDK or live integration.

**Pre-G2** conditionally passed. Separate R-01/F-6 source and synthetic
verification completed for the reviewed configuration path only.

**G2.1** uses the installed SDK with a local HTTP transport, synthetic inputs,
bounded responses and vendor log suppression. See the [report](reports/G2.1-completion-report.md)
for PG-01 through PG-14 and the proposed live checklist.

**G2.1-R** [Readiness report](reports/G2.1-R-readiness-report.md).
465 tests passed in each of three runs. Dispatch was replaced locally on the
real transport configuration. No live execution during that offline gate.

**G2.2** The owner reported PROVIDER_UNAVAILABLE followed by
SAMPLE_FIELDS_DIFFER, both exit 1. Neither root cause nor exact field differences
were retained. Two launches do not establish server request count or charges.

**G2.2-R1** [Diagnostic review](reports/G2.2-R1-evaluation-diagnostics-report.md).
Added opt-in field comparisons and per-run progress without changing the
legacy decision. No additional live activity. Burmese recognition and
fraud or manipulation detection remain unverified.

**G2.2-R2 / R3** [Live experiment and review](reports/G2.2-R2-live-experiment-report.md).
The owner reported one additional dispatch, successful structured extraction
and schema validation. The amount and currency matched. Including MMK in
the original amount text caused SAMPLE_FIELDS_DIFFER and exit 1. This
does not resolve the earlier runs. R3 verified the comparison offline.

**G2 decision.** The owner approved conditional integration closure as proposed
in R3. Strict extraction remains failed. The historical R2 report records the
proposal at review time. No further live call or customer upload is authorized.

**G3.1** [Completion report](reports/G3.1-completion-report.md). The in-memory
inspector checks size, offset-zero signatures and optional metadata, then
fingerprints the accepted bytes. It has no ingestion, decoder or AI connection.

**G3.2** [Completion report](reports/G3.2-completion-report.md). Pillow 13.0.0
verifies and decodes bounded static images in memory. Metadata is limited to
carrier flags. The single-dot filename rule may reject names containing dates or
version numbers. G4.2 keeps this conservative rule. Revisit before live intake.
G3.3 PDF validation and bounded rendering,
streaming download limits, consent, retention and access controls remain open.

**G3.4-A** [Completion report](reports/G3.4-A-completion-report.md).
Static images retain their original bytes. PDF support remains required and
blocked. Full G3.4 and G3 remain incomplete.

**G4.0** [Completion report](reports/G4.0-completion-report.md). Policy G4.0-v1
uses validated claims and application evidence with synthetic images and fake
providers. Compliance with the decision table has been tested. Detection accuracy
remains unknown. Customer intake stays disabled.

**G4.1** [Completion report](reports/G4.1-completion-report.md). Private
allow-listed users can exercise /start, /help and /status through mocked HTTP.
No live connectivity was tested.

**G4.2** [Completion report](reports/G4.2-completion-report.md). Synthetic
private submissions use bounded HTTPX mock streams, one image preparation,
G4.0-v1 with a fake provider and bilingual results. PDF remains deferred.

**G4.3.1** [Completion report](reports/G4.3.1-completion-report.md).
792 offline tests passed. The [proposed session](runbooks/G4.3.1-synthetic-session.md)
admits only the pinned document for up to five minutes and one Gemini dispatch.
G4.3.1 used mocks only.

**G4.3.2 — PASS.** The [owner-reported live experiment](reports/G4.3.2-live-integration-report.md)
timed out on the first attempt. Authorized reconciliation acknowledged the
pending synthetic update without calling Gemini. The second session returned
a manual review recommendation, matched all four displayed fields and ended
with `SESSION_COMPLETE`. This closes the controlled synthetic workflow only.
G2 remains conditional and G5-E01 and G3-SEC-01 remain open.

**G5.1** [Bilingual report](reports/G5.1-completion-report.md).
G4 accepted at report review. The [frozen design](../evaluations/README.md)
contains 24 programmatic PNGs across 12 families. The 14 development and
10 held-out samples have separate source families. All 809 offline tests
passed. Human Myanmar review is outstanding. No model evaluation has run.

**G5.2 + G5.3.1** [Completion report](reports/G5.2-G5.3.1-completion-report.md).
827 tests passed offline. Mocked dispatches covered only the 14 pinned
development images. The 10 held-out samples remain reserved for final
evaluation after prompt improvements. No model performance was measured.

**G5.3.2-R1** [Bilingual recovery report](reports/G5.3.2-R1-completion-report.md).
Two validated rows reported 3,071 tokens. The third attempt failed with
`PROVIDER_UNAVAILABLE`. The underlying cause and actual expenditure are unknown.
The initial start is retired. No continuation has run live.

**G5.5 — execution PASS, detection readiness FAIL.** [Review](reports/G5.5-evaluation-review.md).
14 of 14 dispatches completed. 6 responses validated. There were 4 unavailable,
2 timeout and 2 Myanmar `<root>:value_error` failures. 0 of 5 modified
samples were flagged, and f05-modified was a decisive false negative. Number-only
amount transcription was 4 of 4, and Myanmar digits were kept in 1 of 1.

**G5.6** [Bilingual report](reports/G5.6-completion-report.md).
Changes:

- Specific validation codes and extraction-v3 consistency rules.
- Conservative decision policy G5.6-v3, with a local quality gate and a
  material-field gate that can only abstain.
- Pillow-only quality screen, with no new dependencies.
- Allowlisted timeout policies and persisted transport diagnostics.
- Bilingual offline previews.
- The six-sample G5.6-TGT-1 runbook, with acceptance criteria defined in advance.

1090 offline tests passed. No live calls were made. Detection readiness is
not established. See the [risk register](RISK_REGISTER.md).

**G5.7 — execution PASS, targeted FAIL.** [Review](reports/G5.7-targeted-evaluation-review.md).
Myanmar validation was fixed: both clean receipts validated and there were
no root errors. f02-modified was flagged as suspicious. E1 and E2 failed
because two Myanmar receipts were classified as other documents. C1 was not
evaluated because of HTTP 503. Detection readiness is not established.

**G5.8** [Bilingual report](reports/G5.8-completion-report.md).
A restricted Telegram demonstration entry point now exists. It admits only
three pinned synthetic PNGs, verified by hash twice. It uses a persistent
once-per-sample ledger, allows at most 3 checks per session and stops after
10 minutes, with no retries. It runs the real extraction-v3 and G5.6-v3 path.
The [live session](reports/G5.8-live-demonstration-report.md) used all three
dispatches. One service failure and two inconclusive reviews yielded technical
integration PASS and business requirement FAIL. Preserve all reservations.

**G5.8.1** [English interface](reports/G5.8.1-completion-report.md).
Receipt values retain Myanmar Unicode. Historical translations remain available.

**G5.9–R2** [Restricted KBZPay evaluation](runbooks/G5.9-kbzpay.md).
The owner approved the replacement anonymized JPEG. G5.9 recorded
INVALID_PROVIDER_OUTPUT. R1 reached schema validation and rejected
transaction_time. R2 uses extraction-v4 for time compatibility, with
G5.6-v3 unchanged. Both previous ledgers remain spent.

**G5.9-R3** [Final evaluation](reports/G5.9-final-evaluation-report.md). R2 ended
with HTTP 503. The separately authorized R3 run recognized one genuine English
KBZPay receipt. The owner confirmed the amount and time. The date had day and
month swapped. The verdict was inconclusive because the reference was masked.

**G5.9-R4** [Bilingual report](reports/G5.9-R4-completion-report.md). A
deterministic check compares the AI date with the printed text and withholds
ambiguous, conflicting or invalid dates. extraction-v4 and G5.6-v3 decisions are
unchanged. No provider convention is configured. No live calls were made.

**G5.10** [Bilingual report](reports/G5.10-completion-report.md). Policy G5.10-v4
abstains on an uncertain date and closes E-05. A separate one-use Telegram session
admits one pinned, owner-generated fictional PNG. Its embedded origin metadata is
removed from the model input.

**G5.10 evaluation** [Review](reports/G5.10-evaluation-review.md). The owner ran the
one live check. All 8 recognition items matched. The verdict was green for a known
AI-generated image, because no AI-origin detector existed.

**G5.11** [Bilingual report](reports/G5.11-completion-report.md). Local C2PA
verification confirmed the AI origin of the G5.10 image. The experimental classifier
missed it and flagged none of the 15 other approved inputs. Neither check affected the
bot or the G5.10-v4 verdict at that gate.

**G5.12** [Bilingual report](reports/G5.12-completion-report.md). Policy G5.12-v5 places
verified provenance above the unchanged G5.10-v4 review. A Gemini failure cannot remove
a verified finding. The classifier stays disabled. Both DEMO-1
checks completed: verified AI origin for the generated image, and Inconclusive with
unknown origin for the redacted KBZPay image. The recording failed, so DEMO-2 repeats
the same session with a separate ledger. It has not run.

## Pending work

- Review the [offline Telegram examples](previews/G5.8.1-english-telegram-previews.md).
  No further live session is authorized.
- Document classification and extraction completeness for Myanmar receipts
  (register D-07, D-08) before any further evaluation.

- [G5-E03](../evaluations/README.md#g5-e03) requires independent held-out
  date review before final evaluation. The development runner now pins R1.

- [G5-E02](../evaluations/README.md#g5-e02) is tracked for G5.4. Review the
  [Myanmar checklist](runbooks/G5.3.1-development-evaluation.md) before interpreting results.

- [G5-E01](../evaluations/README.md#g5-e01) remains open for amount
  transcription boundaries. Preserve the original strict failure.

- F-1 clarified in security baseline. Deferred F-2 additional financial file
  formats, F-3 possible scanner baseline exception, F-4 optional settings-source
  regression test, F-5 redundant timestamp test. R-04 and R-08 remain open.
- The owner’s 28-day free-tier dashboard is consistent with experiment history.
  Per-session attribution and actual expenditure remain unverified.
  Obtain new permission before any further run.
- [Outstanding obligations](architecture/data-contracts.md#pending-obligations)
  include S-02 transport, SDK and token limits, S-03 Gemini schema compatibility,
  S-04 structural validation and streaming limits, S-06 Myanmar numerals, S-07 provenance, S-08 strict input
  forms and S-09 severity mapping. Critical fields and Zawgyi remain open.
- Before live G2 requests, reverify R-04 HTTP
  logging protections, transport bounds and vendor error classification, and
  review current free-tier data terms and costs. No live authorization granted.
- All later gates per roadmap.

## Architecture decisions

| ADR | Decision | Status |
| --- | --- | --- |
| [0001](adr/0001-python-and-dependency-management.md) | Python 3.13 + uv + committed lockfile | Accepted, pending review |
| [0002](adr/0002-modular-monolith.md) | Modular monolith; Telegram-independent core | Accepted, pending review |
| [0003](adr/0003-local-development-and-secrets.md) | Local dev, free-tier experimentation, secrets outside VCS, no real data to unpaid AI | Accepted, pending review |
| [0004](adr/0004-domain-models-and-trust-boundaries.md) | Domain models and trust boundaries | Proposed |
| [0005](adr/0005-provider-abstraction-and-dependency-injection.md) | Async provider abstraction and constructor injection | Proposed |
| [0006](adr/0006-safe-provider-response-boundaries.md) | Bounded provider JSON and safe processing failures | Proposed |
| [0007](adr/0007-gemini-integration.md) | Offline Gemini SDK boundaries | Proposed |
| [0008](adr/0008-versioned-extraction-and-decision-policies.md) | Versioned extraction and decision policies | Proposed |
| [0009](adr/0009-conservative-assessment-and-local-quality.md) | Conservative assessment, local quality screen, timeout policies | Proposed |
| [0010](adr/0010-uncertain-dates-and-origin-metadata.md) | Uncertain dates and origin metadata | Proposed |
| [0011](adr/0011-local-origin-evidence.md) | Local origin evidence | Proposed |
| [0012](adr/0012-combined-evidence-policy.md) | Combined evidence policy | Proposed |

## Known risks

| Risk | Impact | Mitigation |
| --- | --- | --- |
| AI may miss well-made manipulated receipts (G5.4-DEV-1: 0/5 flagged) | False reassurance | Never claim genuineness. G5.6-v3 abstains on incomplete evidence. Human verification mandatory. See [register](RISK_REGISTER.md) D-01 to D-06 |
| Local quality screen false positives/negatives | Extra inconclusive replies; no reassurance from sharpness alone | Can only abstain. Not forensic. Register L-01 to L-06 |
| Free-tier unavailability and timeouts | No assessment | HTTP status now recorded. No retries or fallback. "Service unavailable" reply. Register P-01 and P-02 |
| Free-tier data-use terms | Privacy exposure | Synthetic/authorized data only (ADR-0003) |
| Free-tier quotas / rate limits | Slow or blocked evaluation | Small dataset; per-user limits; track usage |
| Burmese OCR/extraction quality, Zawgyi text | Low Burmese accuracy | Dedicated metrics; decision in G1.2/G3 |
| Prompt injection via receipt text | Manipulated output | Schema validation; deterministic assessment (G2/G4) |
| Synthetic data not representative | Overstated metrics | Report data provenance with every result |
| Secrets pasted outside `.env` | Credential exposure | Masking, `.gitignore`, review; secret scanner planned (G6) |
| R-04: logs can still contain token-bearing URLs (WARNING records, exception text, other libraries) | Credential exposure | Gemini and Telegram paths tested offline. Recheck before live use and review in G6 |
| R-08: frozen settings bypassable via `model_copy(update=)` / `object.__setattr__` | Authorization bypass if misused | G4.1 authorizes only against the `load_settings()` instance |
| Git ignore rules do not cover already-tracked or force-added files | Receipt/secret commit | Review staged files; secret scanner planned (G6) |

## Unresolved questions

1. Telegram long polling vs webhook for deployment (G1.2/G7).
2. Exact critical-field list and "defined pilot conditions" for latency (G1.2/G5).
3. Handling of Zawgyi-encoded Burmese text (G1.2/G3).
4. Review provenance and authorization before expanding beyond G5.1.
5. Which second AI provider to compare, if any, within zero budget (G2/G5).
6. Whether upper bounds on resource settings (20 MiB, 20 pages, 10 concurrent) suit the final design.
7. Recheck the G4.2 hosted download cap before any broader live intake.

## Historical foundation verification results

Original G1.1 results are recorded in the
[G1.1 report](reports/G1.1-completion-report.md) (108 tests). Recorded results
after G1.1-R1:

| Check | Result |
| --- | --- |
| `uv run --locked python --version` | Python 3.13.18 (arm64) |
| `uv lock --check` / `uv sync --locked` | Pass; `pyproject.toml` and `uv.lock` unchanged by R1 |
| `uv run --locked pytest -v` | 132 passed, 0 failed, 0 skipped, 0 warnings |
| Same suite with `max_pdf_pages=7 log_level=debug` (previously 4 failed) | 132 passed |
| Same suite with mixed-case and conflicting settings variables | 132 passed |
| pytest under OS outbound-IP-deny sandbox (`sandbox-exec`) | 132 passed |
| `ruff check .` / `ruff format --check .` | Pass (29 files formatted) |
| `mypy app` (strict) / `mypy tests` | Pass |
| `git check-ignore` on 31 sensitive paths; 8 legitimate paths | All ignored; all trackable |

Full evidence: [reports/G1.1-R1-remediation-report.md](reports/G1.1-R1-remediation-report.md).
