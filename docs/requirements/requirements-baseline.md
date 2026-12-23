# ReceiptGuard AI — V1 Requirements Baseline

| Field | Value |
| --- | --- |
| Document status | Baseline agreed in G0 / G0.1; recorded in G1.1 |
| Applies to | V1 |
| Last updated | 2026-12-21 (G4.3.1 restricted readiness) |

## 1. Simulated customer

**Meridian Commerce Myanmar** is a **fictional** customer used to frame this
portfolio project. It does not exist, and no real organisation has commissioned
or endorsed this work. Requirements were derived from simulated customer and
stakeholder discovery (G0, G0.1).

Profile (simulated): a Myanmar retail and online-commerce business whose
customers pay by mobile-wallet or mobile-banking transfer and send a receipt
screenshot or PDF as proof of payment. Staff coordinate largely through
Telegram.

## 2. Business problem

- Staff manually inspect large numbers of payment screenshots, many in Burmese
  or mixed Burmese-English.
- Manual checking is slow, inconsistent between staff, and error-prone at
  peak times.
- Edited or fabricated screenshots are a known fraud vector; visual review
  does not reliably detect them.
- Extracting amounts, references and names for reconciliation is repetitive.

The goal is to **assist** staff by extracting transaction details and
highlighting characteristics that warrant a closer look, while leaving the
payment decision with a human who checks a trusted source.

## 3. Intended operational workflow (V1)

```mermaid
sequenceDiagram
    actor Staff as Authorized staff member
    participant Bot as ReceiptGuard Telegram bot
    participant Core as ReceiptGuard core
    participant AI as Multimodal AI provider
    Staff->>Bot: Send / forward receipt image or PDF (private chat)
    Bot->>Bot: Check user is on the allow-list
    Bot->>Core: Submit document (within size/page limits)
    Core->>AI: Request structured extraction + anomaly observations
    AI-->>Core: Structured response
    Core->>Core: Validate schema, normalise numerals/currency, assess
    Core-->>Bot: Assessment + evidence
    Bot-->>Staff: Reply in Burmese or English, incl. "verify in your banking app"
    Staff->>Staff: Confirms payment through a trusted channel
```

## 4. Functional requirements (V1)

| ID | Requirement |
| --- | --- |
| FR-01 | Accept receipts via Telegram private bot conversations only. |
| FR-02 | Accept directly sent images, forwarded images, images sent as documents, and PDF receipts. |
| FR-03 | Accept PNG, JPG/JPEG and PDF; reject other formats with a clear message. |
| FR-04 | Enforce configurable limits on file size, PDF page count and concurrent analyses. |
| FR-05 | Restrict use to an explicit allow-list of Telegram user IDs; an empty list denies everyone. |
| FR-06 | Process English, Burmese (Myanmar Unicode) and mixed-language receipts. |
| FR-07 | Extract structured transaction information (e.g. amount, currency, date/time, transaction reference, sender/recipient names, provider) where readable. |
| FR-08 | Normalise Myanmar numerals (၀–၉) and currency expressions (e.g. Ks, MMK, ကျပ်) to canonical forms. |
| FR-09 | Preserve original Burmese names and text alongside any normalised values. |
| FR-10 | Never invent missing fields; unreadable fields are reported as absent. |
| FR-11 | Inspect available image and PDF metadata as additional evidence. |
| FR-12 | Use multimodal AI to identify potentially suspicious document characteristics. |
| FR-13 | Validate every AI response against a Pydantic schema; invalid responses are not presented as results. |
| FR-14 | Return one assessment status with supporting evidence: `NO_OBVIOUS_ANOMALIES`, `SUSPICIOUS` or `INCONCLUSIVE`. |
| FR-15 | Report unsupported documents, authorization failures and processing errors separately from assessment statuses. |
| FR-16 | Reply in Burmese or English. |
| FR-17 | Support interchangeable multimodal AI providers for comparison (Gemini first). |
| FR-18 | Record latency and estimated cost per analysis for evaluation. |

## 5. Non-functional requirements

| ID | Requirement |
| --- | --- |
| NFR-01 | **Safety:** wording must never state that a receipt is genuine or a payment verified. |
| NFR-02 | **Privacy:** no permanent storage of uploaded receipts by default; no receipt contents or personal financial data in logs. |
| NFR-03 | **Security:** credentials kept outside version control; secrets masked in representations and errors. |
| NFR-04 | **Cost:** zero paid expenditure during development; free tiers only. |
| NFR-05 | **Performance:** see provisional latency target (§9). |
| NFR-06 | **Maintainability:** modular monolith; core logic independent of Telegram and provider SDKs. |
| NFR-07 | **Testability:** automated tests run offline without real credentials. |
| NFR-08 | **Reproducibility:** pinned Python version and locked dependencies. |
| NFR-09 | **Observability:** privacy-safe structured logging of events, latency and errors. |

## 6. Supported languages

- English.
- Burmese / Myanmar Unicode.
- Mixed Burmese-English documents.

(Handling of legacy Zawgyi-encoded text is an open question for G1.2/G3.)

## 7. Proposed resource limits

These are configuration and discovery baselines, configurable through
`app.config.AppSettings`. Enforcement is **not** implemented in G1.1. The
[Telegram cloud Bot API](https://core.telegram.org/bots/api#getfile)
documents a 20 MB download limit. PTB 22.8 defines 20,000,000 bytes.
The default 10 MiB (10,485,760 bytes) fits. The configured ceiling of 20 MiB
(20,971,520 bytes) exceeds the conservative transport cap by 971,520 bytes.
Keep the settings unchanged. G4.2 enforces the smaller cap in offline tests before and
during streaming. Compressed byte size cannot establish decoded image safety.
The 8192 per-axis and 20 million pixel ceilings still apply independently.

| Limit | Proposed value | Setting |
| --- | --- | --- |
| Maximum file size | 10 MiB (10 × 1,048,576 bytes) | `MAX_FILE_SIZE_MB` |
| Maximum image width | 8192 pixels | `MAX_IMAGE_WIDTH` |
| Maximum image height | 8192 pixels | `MAX_IMAGE_HEIGHT` |
| Maximum image area | 20,000,000 pixels | `MAX_IMAGE_PIXELS` |
| Maximum PDF page count | 5 | `MAX_PDF_PAGES` |
| Initial concurrency target | 3 analysis requests | `MAX_CONCURRENT_ANALYSES` |

## 8. Target receipt sources

The evaluation dataset may include **authorized or synthetic** examples
representing receipts from KBZPay, WavePay, AYA Pay, CB Pay, uabpay and other
mobile banking providers.

ReceiptGuard AI has **no partnership, integration or affiliation** with any of
these providers. Provider names are used only to describe receipt layouts.

## 9. Assessment statuses

| Status | Meaning |
| --- | --- |
| `NO_OBVIOUS_ANOMALIES` | No suspicious characteristics were identified. **This is not a statement that the receipt is genuine.** |
| `SUSPICIOUS` | One or more characteristics warrant closer human inspection; evidence is listed. |
| `INCONCLUSIVE` | The document could not be assessed with adequate confidence (e.g. low quality, partial, ambiguous). |

Separate, non-assessment outcomes: unsupported document, unauthorized user,
limit exceeded, processing/provider error.

## 10. Financial safety boundaries

- No automatic payment approval.
- No claim of definitive document authenticity.
- No invented transaction details.
- No uncalibrated authenticity percentages or confidence scores presented to users.
- No claim of independent payment verification.
- Human verification through a trusted channel remains necessary.
- No permanent storage of uploaded financial receipts by default.

## 11. V1 scope exclusions

React or any web frontend · Flutter mobile app · Viber integration · real bank
API integration · ERP integration · payment execution · automatic financial
approval · PostgreSQL · Redis · persistent receipt history · historical
duplicate detection · custom model training · fine-tuning · RAG · vector
databases · LangChain · LangGraph · Kubernetes · microservices.

## 12. Provisional acceptance targets

> **These are proposed experimental objectives for the G5 evaluation. They are
> not achieved metrics, production guarantees or verified model capabilities.
> No representative dataset evaluation has been performed.**

| Metric | Proposed target |
| --- | --- |
| Receipt classification accuracy | 95% |
| Readable amount extraction accuracy | 98% |
| Burmese critical-field extraction accuracy | 90% |
| English critical-field extraction accuracy | 95% |
| Fabricated or manipulated receipt flagging recall | 80% |
| Successful structured response schema validity | 100% |
| Genuine receipt false positive rate | ≤ 10% |
| Inconclusive rate on readable receipts | ≤ 15% |
| Standard receipt processing latency | 95% within 30 s under defined pilot conditions |

"Critical fields" and "defined pilot conditions" will be specified in G1.2/G5.

## 13. Preliminary evaluation plan

- Approximately **100 samples**, authorized or synthetic only.
- Split into a **development** partition (used for prompt and logic iteration)
  and a **held-out** partition (used only for final measurement).
- The held-out partition is not inspected or used for tuning.
- Ground truth labels are recorded independently of model output.

Details: [evaluations/README.md](../../evaluations/README.md).

## G2.1 experiment limits

[ADR 0007](../adr/0007-gemini-integration.md) restricts offline extraction to
synthetic PNG and JPEG files up to 1 MiB. The actual SDK must use a mock HTTP
transport, one attempt and no model switching. Cost target USD 0. No PDF,
customer data, real credentials, live inference or assessment decisions.
V1 format requirements and evaluation targets remain open.

## G3.1 acceptance criteria

FR-03 and DocumentFormat agree on PNG, JPG/JPEG and PDF. G3.1 addresses
preliminary identification and the byte-size portion of FR-04. FR-02 intake,
PDF metadata under FR-11, PDF pages and concurrency remain future work.
The earlier 1 MiB experiment limit applies only to that experiment.

| Criterion | Offline acceptance test |
| --- | --- |
| FR-03 identification | Accept the [specified prefixes](../architecture/data-contracts.md#preliminary-file-inspection) only at offset zero. Reject unknown, partial and ambiguous inputs. |
| FR-03 consistency | Accept omitted labels, matching case variants and generic MIME. Reject conflicting and unsafe labels before hashing. |
| FR-04 size | Reject empty bytes. Accept a valid sample at the configured limit and reject one extra byte before inspection or hashing. |
| Local integrity | Repeated inputs yield the same SHA-256. A one-byte fixture change yields a different digest. Original bytes remain intact. |
| NFR-01 and NFR-02 | Return only local measurements or controlled failures. No receipt storage, network calls, sensitive logging or financial decisions. |

[Offline verification](../reports/G3.1-completion-report.md) covers the
component only. Image validation follows below. PDF validation remains pending.

## G3.2 acceptance criteria

| Requirement | Evidence required from offline tests |
| --- | --- |
| FR-02, FR-03 | Decode static PNG and JPEG only after G3.1. Reject PDF, animation, corruption, truncation and format disagreement. |
| FR-04 | Retain upload limits. Enforce positive dimensions, per-axis and area ceilings before load on both opens. |
| FR-11 | Return only scoped carrier flags alongside technical measurements. Omit raw metadata, including GPS and comments. |
| NFR-01, NFR-02 | Keep originals unchanged, match SHA-256, close resources, sanitize failures and avoid persistence or external calls. |

The [verification report](../reports/G3.2-completion-report.md) covers the offline
component. No assessment, payment confirmation or upload path is authorized.

## G3.4-A acceptance criteria

FR-02, FR-03, FR-04 and FR-11 still include PDF receipts. The owner deferred
G3.3 under [G3-SEC-01](../security/G3-SEC-01.md). Full G3 remains incomplete.

- Prepare static PNG and JPEG through G3.1 and G3.2 with one source hash and
  one pixel decode. Return unchanged content, original provenance and measurements.
- Propagate controlled rejection of invalid, conflicting, oversized or unsupported
  uploads. Return PDF_UNAVAILABLE for PDFs passing G3.1 before any parser or provider.
- Maintain offline operation without durable storage, sensitive logs, normalized
  derivatives, external calls or payment decisions.

## G4.0 acceptance criteria

- FR-07, FR-10 and FR-13 require the existing validated transaction contract.
  Preserve supplied values and missing fields. No independent extraction
  or normalization accuracy is established here.
- FR-11 through FR-15 require attributed local and AI evidence, exactly one
  approved status on success and separate processing failures. Apply the
  [G4.0-v1 table](../architecture/data-contracts.md#assessment-policy).
- FR-04 and FR-17 require bounded active analyses per shared service and
  provider injection. Reject invalid uploads before invocation. Preserve
  PDF_UNAVAILABLE and G3-SEC-01. Propagate cancellation without retries.
- NFR-01 through NFR-03 and NFR-07 require independent verification on all
  results, false payment verification, offline fakes and no sensitive logging.
  Assessment presentation, FR-18 metrics and G5 performance targets remain pending.

## G4.1 acceptance criteria

- FR-01 and FR-05 apply to mocked command dispatch only. A private human sender
  on the strict numeric allow-list may request /start, /help or /status.
  All other inputs remain silent. No command can download or assess receipts.
- FR-16 begins with reviewed-in-code English and Myanmar Unicode templates.
  Native language review and assessment result localization remain pending.
- NFR-01 through NFR-03 and NFR-07 require no payment verification claims,
  synthetic tokens, in-memory mock requests, no real API calls, controlled
  errors and credential-safe application representations.
- G4.2 file intake and G4.3 integration are outside this gate. The PDF
  requirement and G3-SEC-01 remain open.

## G4.2 acceptance criteria

- FR-01 through FR-05 require private allow-listed human senders before
  file lookup. Select one largest photo or a PNG/JPEG document. Do not
  silently downgrade quality. Declared PDFs receive the unavailable message
  without retrieval. Retain G3-SEC-01 and the PDF requirement.
- Bound metadata, declared and streamed size, admission and time. Reject partial
  responses, release capacity on failure and wait for native work on cancellation.
- FR-13 through FR-16 require G4.0-v1 via the existing validation boundary,
  fixed bilingual plain text, honest missing fields and independent confirmation.
- Synthetic tests only. Live delivery, forwarded updates and external customer
  processing remain outside this gate.

## G4.3.1 acceptance criteria

Verify with [offline transport tests](../../tests/unit/test_telegram_experiment.py).
G4.3.2 requires separate owner approval under the [runbook](../runbooks/G4.3.1-synthetic-session.md).

- Imports, missing opt-in, missing secrets, invalid or empty allowlists and
  altered fixtures cause zero external calls. No dotenv or CLI secret input.
- Require an authorized direct private sender before retrieval. Photos and
  declared PDFs cause zero downloads. Only a 41,327-byte digest match to the
  approved 800 × 540 PNG may reach native decoding or Gemini.
- Refuse active webhooks and pending updates. Poll only messages, one at a
  time. Process before advancing the offset. No queue purge or webhook deletion.
- Assert one dispatch on mocked success and at most one across replays,
  concurrent users, cancellation, timeout, provider failure and reply failure.
  No fallback, restart, persistence or cross-session idempotency.
- Stop after the result attempt, failure, Ctrl+C or a maximum 300-second
  work window. Drain active work and close resources. Retain bilingual
  independent verification guidance and G4.0-v1. No payment decision.
