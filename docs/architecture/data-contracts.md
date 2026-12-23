# Receipt data contracts · G4.2

Domain validation, the async interface, invocation service, bounded JSON parser
and processing error contracts exist. G4.0 adds offline assessment. Extraction accuracy remains open.

```mermaid
flowchart LR
    D[ReceiptUpload] --> I1[Preliminary inspection · G3.1]
    I1 --> P[Static image checks · G3.2]
    I1 --> PDF[PDF_UNAVAILABLE · G3-SEC-01]
    P --> PI[PreparedImage · G3.4-A]
    PI --> A[ReceiptDocument via invocation service]
    A --> F[Injected fake provider]
    F --> V[ProviderAnalysis]
    V --> I[ProviderInvocationService revalidation]
    I --> S[Application assessment · G4.0]
    P --> L[Local measurements]
    L --> S
    S --> R[AnalysisResult]
    R --> H[Independent human verification · required]
```

```mermaid
flowchart TD
    X[AIObservation or ExtractedTransaction] --> M[Application assigns AI source]
    Y[Local inspection or rule] --> N[Application assigns local source]
    M --> E[Evidence]
    N --> E
    E --> R[AnalysisResult]
```

## Vocabulary

Each row lists the exact case-sensitive StrEnum wire strings in app/schemas/enums.py.
JPG and JPEG are equivalent filename suffixes. Only the signature selects the preliminary format.

| Type and line | Values |
|---|---|
| DocumentFormat 6 | PNG, JPEG, PDF |
| DocumentType 12 | PAYMENT_RECEIPT, OTHER_DOCUMENT, UNKNOWN |
| ReceiptLanguage 18 | BURMESE, ENGLISH, OTHER, UNKNOWN |
| AssessmentStatus 25 | NO_OBVIOUS_ANOMALIES, SUSPICIOUS, INCONCLUSIVE |
| ObservationSeverity 31 | INFORMATIONAL, LOW, MEDIUM, HIGH |
| EvidenceSource 38 | AI_VISUAL_OBSERVATION, AI_EXTRACTED_CONTENT, LOCAL_FILE_METADATA, DETERMINISTIC_RULE |
| ObservationCategory 45 | VISUAL_INCONSISTENCY, TEXT_INCONSISTENCY, MISSING_INFORMATION, UNREADABLE_INFORMATION, DOCUMENT_QUALITY, OTHER |
| DocumentQuality 54 | READABLE, PARTIALLY_READABLE, UNREADABLE, UNKNOWN |

Severity indicates importance. Neither quality nor severity measures fraud probability.
Even NO_OBVIOUS_ANOMALIES requires independent payment verification. No bank connection exists.

## Inventory and input forms

Paths below are relative to app/schemas. Contract (common.py:8) is a fieldless
BaseModel policy shared by all records. It rejects extras at every level, freezes
ordinary assignment, revalidates submitted instances and suppresses some error
inputs. Use constructors or model_validate with typed Python data, including
enum members, UUID4 objects, tuples, actual integers and dates. Nested mappings
with typed values are allowed. Use model_validate_json for wire data, including
enum strings, UUID strings, arrays and ISO dates. Do not weaken validation via
call overrides. The explicit exceptions for money and time are below.

Required fields have no default. Optional scalars and nested records default to
None and serialize to null. Default collections are empty tuples, serialized as
arrays. A generated identifier defaults to uuid4() and can be restored as a
validated UUID4 by trusted code. Never let a submitter assign it.

| Record and owner | Required | Optional, generated or derived |
|---|---|---|
| ReceiptDocument (document.py:17), internal envelope of untrusted bytes | format DocumentFormat, content nonempty Python bytes | document_id generated UUID4, size_bytes read-only int from len(content) |
| DocumentMetadata (document.py:11), application operational projection | document_id UUID4, format DocumentFormat, size_bytes positive int | none |
| ExtractedTransaction (transaction.py:37), AI claims | none | provider_name, sender_name, recipient_name, transaction_reference, original_currency_text each str ≤128, original_amount_text and original_datetime_text str ≤256, amount and fee Decimal, currency str, transaction_date date, transaction_time time |
| AIObservation (observation.py:11), AI claims | category ObservationCategory, severity ObservationSeverity, description str ≤512 | supporting_excerpt str ≤512, page int 1–9999 |
| Evidence (observation.py:19), application provenance | source EvidenceSource, category ObservationCategory, description str ≤512 | evidence_id generated UUID4, supporting_excerpt str ≤512, page int 1–9999 |
| ProviderAnalysis (provider.py:13), validated AI claims | document_type DocumentType, languages tuple of 1–3 ReceiptLanguage, quality DocumentQuality | transaction ExtractedTransaction, observations tuple of ≤32 AIObservation, limitations tuple of ≤12 strings each ≤512 |
| AnalysisResult (analysis.py:14), application completed assessment | document_id UUID4, status AssessmentStatus | analysis_id generated UUID4, transaction ExtractedTransaction, evidence tuple of ≤64 Evidence, limitations as above, payment_verified Literal[False] defaults false, independent_verification_required Literal[True] defaults true |

- Text limits count Unicode code points. Reject empty or whitespace-only fields,
  C0/C1 controls, DEL and Unicode line/paragraph separators. Preserve original
  spacing, combining marks, Myanmar digits and leading zeros in references.
  No normalization, transliteration or interpretation of embedded instructions.
  Future rendering needs context-specific escaping and review of invisible text.
- Money accepts only unsigned fixed-point ASCII strings in JSON. Use 1–18
  integer digits without redundant leading zeros, optionally a dot and 1–6
  fractional digits (25 characters maximum). Python also accepts finite unsigned
  Decimal with exponent −6 through 0 and fewer than 10^18 units. Reject signed
  zero, floats, integers, booleans, separators and scientific strings. A Decimal
  object carries scale but cannot recover its original spelling. Amount > 0,
  fee ≥ 0. No rounding. Output strings preserve scale. These bounds accommodate
  large transfers and fractional fees without guessing currency precision.
  For unclear amounts retain visible text and leave amount null. Myanmar numeral
  parsing remains future work. Currency matches [A-Z]{3} only, without registry
  checks. Leave ambiguous symbols in original_currency_text.
- JSON dates use YYYY-MM-DD with calendar validation. For extraction-v4,
  `transaction_time` is an optional ASCII wall clock in 24-hour HH:MM or
  HH:MM:SS form, with 1–6 optional fractional digits after seconds. An explicit
  Z or signed HH:MM offset stays attached to the clock as a fixed offset.
  Accept whole minutes up to ±14:00. Reject -00:00 (unknown offset), named
  zones in the normalized field, invalid clock components and fold=1.
  Python inputs use naive or fixed-offset `datetime.time` with fold=0.
  Serialization includes seconds and may represent Z as +00:00.
- Copy all printed date and time text into `original_datetime_text` unchanged,
  including English AM/PM, Myanmar digits, precision and zone spelling. Only
  normalize unambiguous readings. Leave unknown time null. Keep ambiguous
  zone labels in the original text alone. Never infer an offset from a
  provider, language or currency. Never convert the clock or date to UTC.
  A reported offset is a provider claim. Syntax validation cannot establish
  that the offset was printed. Gemini extraction-v1 through v3 continue to
  require offset-free normalized clocks.
- **Date check (G5.9-R4, `date-check-v1`).** For G5.6-v3 results,
  [receipt_date.py](../../app/services/receipt_date.py) compares
  `transaction_date` with `original_datetime_text` and records
  `AnalysisResult.date_check` (optional, null for older policies).

  | DateCheck | Meaning | Normalized date in the result |
  |---|---|---|
  | NOT_CHECKED | No normalized date to compare | Absent |
  | CONSISTENT | Printed text gives the same date | Kept |
  | UNCONFIRMED | No printed date in a supported form | Kept, labelled as not confirmed |
  | AMBIGUOUS | Day/month order, century or date not settled | Withheld |
  | CONFLICT | Printed text gives a different date | Withheld |
  | INVALID | Not a calendar date in any permitted order | Withheld |

  A withheld date is never replaced by a computed one. Printed text, clock and
  explicit offset are unchanged. ProviderAnalysis keeps the original claim. A
  provider convention applies only through the `date_conventions` argument of
  ReceiptAssessmentService, which is empty by default. The check is not evidence
  of editing. It never changes a G5.6-v3 status. Under G5.10-v4, AMBIGUOUS,
  CONFLICT and INVALID turn "no indicators observed" into INCONCLUSIVE
  (`DATE_UNCERTAIN`).
- **Amount magnitude and sign.** `amount` is an unsigned magnitude.
  `original_amount_text` and `original_amount_line` keep the printed form,
  including any minus sign. `original_currency_text` and `currency` hold the
  printed and normalized currency. No signed amount or transaction direction is
  derived. A minus sign often marks an outgoing transfer, but it proves neither
  direction nor successful payment.
- Languages are unique. UNKNOWN stands alone. Use both BURMESE and ENGLISH
  for mixed content. Only PAYMENT_RECEIPT permits transaction, even an empty
  object. Any classification allows absence. Withhold uncertain extraction to
  prevent downstream use of unrelated numbers. Pages are one-based. Verify
  actual page count later. Collection caps bound output volume and leave room
  for local evidence alongside provider observations.
- ProviderAnalysis.model_json_schema() produces a closed object with three
  required fields, seven $defs (five enums and two closed nested records),
  bounded arrays and nullable values including patterned decimal strings.
  Runtime checks such as positive payment and language consistency still apply.
  G2 must check official Gemini schema support and actual behavior. Model accuracy,
  Burmese reading and manipulation detection are untested.
- Never deserialize provider data as Evidence or AnalysisResult. Trusted code must
  assign sources along controlled paths. Provenance labels alone prove nothing.
  Structure cannot establish factual correctness. AI descriptions may themselves
  make false claims. No probability, approval, processing failure or decision
  algorithm belongs to these provider records. Application results accept only
  the two exact boolean constants and leave status selection to the G4.0 policy.

## Preliminary file inspection

[app/services/file_inspection.py](../../app/services/file_inspection.py)
provides two frozen, slotted dataclasses. ReceiptUpload precedes ReceiptDocument
because the latter already requires a format. The inspector accepts a
ReceiptUpload with exact built-in bytes, optional filename and optional
declared_mime. The validated AppSettings instance comes from the trusted caller.
Constructing the input alone performs no checks.

1. Reject invalid types and empty content. Read the byte count from the
   original bytes and reject sizes above `settings.max_file_size_bytes`.
   Equality passes the size check.
2. Match exactly one prefix at offset zero using at most eight bytes.

| DocumentFormat | Required prefix | Canonical MIME | Allowed suffix |
| --- | --- | --- | --- |
| PNG | `89 50 4E 47 0D 0A 1A 0A` (hex) | image/png | .png |
| JPEG | `FF D8 FF` (hex) | image/jpeg | .jpg or .jpeg |
| PDF | ASCII `%PDF-1.0` through `%PDF-1.7`, or `%PDF-2.0` | application/pdf | .pdf |

3. Omit either label with None. Supplied names must be printable strings
   up to 255 code points with one dot, a nonempty stem without surrounding
   whitespace and the matching case-insensitive extension. Reject slash,
   backslash, colon, control characters, hidden names, missing suffixes and
   multiple dots. No filename is interpreted as a path. A declared MIME type
   must be printable ASCII up to 128 characters. Ignore outer ASCII spaces
   and case. Accept the canonical type or generic application/octet-stream.
   Reject blanks, parameters, aliases and conflicting declarations.
4. Compute SHA-256 over the complete accepted bytes. FileInspection carries
   `format`, `mime_type`, `size_bytes` and lowercase hexadecimal `sha256`.
   It retains neither bytes nor labels. No document ID or assessment is created.

The rules deliberately reject some benign names and noncanonical headers.
Partial supported prefixes and multiple matches fail as INVALID_DOCUMENT.
Unrelated signatures fail as UNSUPPORTED_FILE. No embedded signature search
or body interpretation occurs. The digest can identify identical bytes but
cannot establish origin, authenticity or payment.

## Static image inspection

`inspect_image(ReceiptUpload, AppSettings) -> ImageInspection` reruns G3.1.
An existing FileInspection cannot authorize decoding. Frozen results contain
format, mime_type, width, height, derived pixel_count, mode, frame_count (1),
metadata and sha256 (excluded from repr). Never log dumps or the linkable digest.

MetadataPresence booleans measure only these top-level carriers.

| Flag | PNG | JPEG |
| --- | --- | --- |
| exif | eXIf | Exif APP1 |
| xmp | Adobe XMP keyword in a text chunk | Standard or extended Adobe XMP APP1 |
| icc | iCCP | ICC_PROFILE APP2 |
| text | tEXt, zTXt or iTXt including XMP | COM |

False means the specified carrier was absent. Nested fields, other encodings
and payload validity remain unknown. A carrier can be empty or malformed.
No metadata value, thumbnail, decoded image or source buffer is returned.
Presence and absence carry no fraud or AI-generation judgment.

Unsupported formats and frame policies use UNSUPPORTED_FILE. Byte, dimension
and bomb limits use FILE_TOO_LARGE. Framing, secondary budgets, decoder errors
and mismatches use INVALID_DOCUMENT. Unsafe decoder settings or bypassed image
limits use INTERNAL_ERROR. Invalid environment limits use ConfigurationError
through load_settings. Only ProcessingError.public() is suitable for presentation.

## Prepared original image

`prepare_document(ReceiptUpload, AppSettings) -> PreparedImage` accepts only raw
uploads through G3.1. The frozen result holds content by reference, derived
size_bytes, literal provenance `original` and the validated ImageInspection
in image. Its image.sha256 belongs to the source. There is no derivative,
filename, random ID or provider invocation. A caller-created result offers no
proof of validation. Never accept prepared objects from an untrusted caller.

## Telegram submission projection

Only the authorized offline adapter maps a single completed file stream to
ReceiptUpload. Documents retain optional filename and MIME claims for G3.1
consistency checks. Photos supply only their selected bytes. A declared PDF
or recognized PDF signature maps to the PDF_UNAVAILABLE response, including
a misleading image filename. No PDF parser or AI invocation occurs in this case.

PreparedImage provenance describes exactly the bytes received from Telegram.
It cannot establish camera provenance or recover a pre-compression original.
The assessment uses the existing ReceiptDocument and AnalysisResult contracts.
No Telegram file ID, token, filename, digest or raw evidence enters the reply.

The formatter uses the status enum, fixed-point amount, validated currency,
ISO date and a 1–64 character ASCII alphanumeric, underscore or hyphen reference.
Missing or unsafe values display as unavailable. No model prose, excerpts,
names or markup are echoed. Results include an independent check reminder
in both languages. All errors use static templates. Duplicate updates after
completion may repeat assessment because there is no persistent deduplication.

## Privacy and future responsibilities

ReceiptDocument.metadata() projects the supplied format without inspection.
Only G3.1 checks the preliminary signature and configured size. Future callers
must enforce streaming limits and use the appropriate structural inspector. ReceiptDocument rejects JSON content and excludes bytes from repr,
model_dump and model_dump_json. Dumps omit derived size and cannot reconstruct
a document. Raw attributes, dict(doc), introspection and debugging remain
sensitive. repr suppression provides no encryption.

All transaction, observation, evidence, provider and result dumps are sensitive
business data. Do not log them, raw responses or raw exceptions. User output
needs separate safe presentation. Use only the controlled error projection described below. model_construct, unchecked model_copy(update=...),
and malicious in-process Python can bypass validation. Revalidate at boundaries.
Future adapters must preserve raw input until the parser checks duplicate keys.

## Valid synthetic payloads

English receipt

```json
{"document_type":"PAYMENT_RECEIPT","languages":["ENGLISH"],"quality":"READABLE","transaction":{"provider_name":"Example Pay","sender_name":"Test A","recipient_name":"Test B","amount":"12.3400","currency":"USD","transaction_reference":"0007","transaction_date":"2026-01-02","fee":"0"}}
```

Burmese receipt

```json
{"document_type":"PAYMENT_RECEIPT","languages":["BURMESE"],"quality":"READABLE","transaction":{"sender_name":"မောင်မောင်","amount":"1200","currency":"MMK","original_amount_text":"၁၂၀၀ ကျပ်","original_currency_text":"ကျပ်"}}
```

Mixed receipt

```json
{"document_type":"PAYMENT_RECEIPT","languages":["BURMESE","ENGLISH"],"quality":"READABLE","transaction":{"recipient_name":"မမ Test","transaction_time":"09:15","transaction_reference":"0009"}}
```

Incomplete extraction

```json
{"document_type":"PAYMENT_RECEIPT","languages":["BURMESE"],"quality":"PARTIALLY_READABLE","transaction":{"amount":null,"original_amount_text":"၁?၀"},"limitations":["One digit obscured"]}
```

Suspicious observation, without a conclusion

```json
{"category":"TEXT_INCONSISTENCY","severity":"HIGH","description":"Two different totals appear","supporting_excerpt":"12 / 21","page":1}
```

Application-only inconclusive result

```json
{"document_id":"00000000-0000-4000-8000-000000000001","status":"INCONCLUSIVE","limitations":["Total obscured"],"payment_verified":false,"independent_verification_required":true}
```

## Provider invocation boundary

Use `await ProviderInvocationService(provider).analyze(document)` with a
ReceiptDocument instance. The service revalidates it before dispatch, preserving
its UUID. Calling model_validate alone can accept a mapping, so explicit instance
checks precede revalidation. Wrong types and invalid records yield controlled failures.
Contract.revalidate_instances is configured as
always, including nested transactions and observations. The service returns
the validated record, never the unchecked input reference.

Adapters must translate vendor payloads into ProviderAnalysis using supported
validation methods. Pydantic can only check information still present in the
model. For example, model_construct may discard unknown keys before invocation.
Validate raw responses at the adapter boundary. The service cannot recover
discarded fields or detect plausible false statements. No assessment or
provenance is assigned. Cancellation passes through await.

## Raw provider responses

`app.providers.parsing.parse_provider_response(raw: str | bytes) -> ProviderAnalysis`
accepts exact built-in str or bytes containing one complete JSON object.
Future adapters must use this parser or an equivalently verified boundary.
No pre-decoded mappings, UTF-16, byte-order marks, prose, fences, trailing
content, repairs, empty input or non-standard NaN/Infinity constants.

1. Reject inputs longer than 131072 bytes (128 KiB). Bytes and ASCII text use
   length directly. Code point count is a cheap lower bound for other text.
   Only bounded non-ASCII strings require measuring a UTF-8 encoding. Decode
   bytes strictly as UTF-8 after the size check. A valid exact-limit input passes.
2. Count open arrays and objects, including the root, up to 16. Ignore delimiters
   in quoted strings and honor escapes. The scan limits recursion before decoding.
   The standard decoder checks actual syntax. Recursion failures are sanitized.
3. json.loads with object_pairs_hook checks every object's decoded names before
   insertion. Identical values and equivalent escaped names still conflict.
   Distinct objects can reuse names. parse_constant rejects non-standard tokens.
4. Discard the safety-pass object and run ProviderAnalysis.model_validate_json
   on the original text. JSON arrays, string enums, canonical amounts and date
   strings retain strict JSON semantics. Python mode has different input rules.

The provisional byte cap applies to already received data. Escaped output may
exceed it even when individual field lengths fit. G2 must separately constrain
transport, SDK buffering and token generation before relying on a live provider.

## Assessment policy

`ReceiptAssessmentService(provider, settings).assess(upload)` returns AnalysisResult
on successful completion. The original image enters ReceiptDocument with a new
UUID shared by the invocation and result. Evidence and analysis UUIDs vary.
G4.0-v1 decisions and controlled reason text are deterministic for the same
validated claims. The final DETERMINISTIC_RULE evidence records the version.
Read the table top to bottom. First match wins.

| Condition | Outcome | Rationale |
| --- | --- | --- |
| Preparation rejects input, including recognized PDF | ProcessingError | No eligible image. PDF_UNAVAILABLE remains distinct. |
| Provider error, timeout or invalid output | ProcessingError | No validated claims. Cancellation propagates separately. |
| OTHER_DOCUMENT or UNKNOWN | INCONCLUSIVE | No identified receipt to assess. |
| Quality other than READABLE | INCONCLUSIVE | Partial, unknown or unreadable content limits review. |
| Missing transaction, amount, currency or transaction reference | INCONCLUSIVE | A value with denomination and a reference are the provisional minimum for human comparison. |
| Any provider limitations or omitted observation list | INCONCLUSIVE | Unresolved caveats or silence cannot support a clean observation report. |
| Page outside 1, or any category besides visual or text inconsistency | INCONCLUSIVE | Contradiction, quality, missing data or unclassified concerns override stronger flags. An absent page is allowed. |
| At least one MEDIUM or HIGH visual or text inconsistency | SUSPICIOUS | A structured report warrants closer inspection. |
| Only LOW or INFORMATIONAL inconsistencies | INCONCLUSIVE | Weak signals do not justify either stronger conclusion. |
| Explicitly empty observations after all checks | NO_OBVIOUS_ANOMALIES | The provider reported no observations within this limited review. |

The minimum fields and severity threshold are provisional engineering choices.
Names, dates, fee and other optional fields can be absent. No matching of prose,
financial calculation, metadata inference, comparison with bank data or scoring
occurs. The distinction between omitted and empty uses Pydantic model_fields_set.
Adapters must preserve omission through validation. Materializing defaults before
submission loses this distinction.

| EvidenceSource | Meaning in G4.0 |
| --- | --- |
| LOCAL_FILE_METADATA | Locally decoded format and dimensions. Hashes and metadata values stay out of results. |
| AI_EXTRACTED_CONTENT | Provider classification, readability, transaction attribution, text inconsistency and missing information. |
| AI_VISUAL_OBSERVATION | Other provider observation categories, including quality and unclassified reports. This label describes the image-based report without independent corroboration. |
| DETERMINISTIC_RULE | Application policy version and first applicable reason. |

The application projects category and severity into fixed templates. Page 1
may be retained. An impossible page triggers abstention and is omitted from the
page field. Descriptions, excerpts and free-form limitations could contain
instructions or unsupported guarantees. Limitations cause abstention and their
count is retained with the independent-verification reminder. Structured
transaction fields remain sensitive, untrusted claims. A maximum of 32 AI
observations plus three application-created entries fits the existing 64 limit.
Use a separate safe presentation layer before any human-facing output.

## Processing errors

`app.errors.ProcessingError.public()` returns only code and fixed message.
Example output is `{"code":"INVALID_PROVIDER_OUTPUT","message":"Provider response is invalid."}`.
No arbitrary details, retry flags, assessment, payment or approval fields exist.
No retry policy is executed. Localization is deferred.

| ProcessingErrorCode wire value | Classification |
|---|---|
| UNSUPPORTED_FILE | No supported header or recognized partial prefix |
| PDF_UNAVAILABLE | PDF processing is temporarily unavailable after successful preliminary inspection |
| FILE_TOO_LARGE | Upload or image resource limit exceeded |
| INVALID_DOCUMENT | Empty, truncated, ambiguous, contradictory or invalid input |
| PROVIDER_TIMEOUT | Adapter explicitly identifies a provider timeout |
| PROVIDER_RATE_LIMITED | Adapter explicitly identifies a provider limit |
| PROVIDER_UNAVAILABLE | Adapter explicitly identifies unavailability |
| PROVIDER_RESPONSE_TOO_LARGE | Raw response exceeds the parser byte limit |
| INVALID_PROVIDER_OUTPUT | Wire, Unicode, depth, JSON or schema failure, adapter ValidationError, wrong returned type or failed revalidation |
| UNAUTHORIZED_USER | Reserved for future authorization |
| INTERNAL_ERROR | Unexpected invocation exception, including unclassified TimeoutError, or malformed error code |

Adapters can raise application-owned ProcessingError. The service extracts
only an actual enum code and raises a new exception after leaving the handler.
A bare TimeoutError has no proven origin. Unexpected defects surface as a
distinct INTERNAL_ERROR for future safe operational handling. No raw messages
or stack traces should reach users. See ADR 0006 for exception-context limits.

## Pending obligations

| ID | Required follow-up |
|---|---|
| S-01 | Implemented for raw input. Future adapters must preserve this boundary. |
| S-02 | Parser limit implemented. G2.1 tests a 512 KiB identity envelope and 2048 output tokens. Verify live transport separately. |
| S-03 | SDK accepts the projection locally. Server compilation remains unknown. |
| S-04 | G3.1 covers size and signatures of in-memory bytes. G3.2 checks static images. G4.2 enforces mocked streaming limits. PDF inspection remains pending. |
| S-05 | Implemented for parser and invocation. Vendor classification and presentation remain future work. |
| S-06 | Normalize Myanmar numerals while retaining visible text. |
| S-07 | G4.0 assigns evidence provenance in the assessment service. |
| S-08 | Respect differing strict Python and JSON input forms in each adapter. |
| S-09 | G4.0 uses AIObservation severity and preserves its enum label in controlled evidence descriptions. |
| R-04 | Review provider logging for credential and receipt exposure before live requests. |
| R-08 | Use validated settings directly for Telegram authorization. |
| F-2 | Extend financial file protections to additional formats. |
| F-6 | Separate R-01 configuration verification completed in Pre-G2 for the reviewed source. |

## G2.2-R1 synthetic diagnostics

The optional terminal event identifies fixture, prompt, model and ground
truth. The provider section records local durations, dispatch count, observed
HTTP status, headers, complete bounded body, accepted candidate, validated
analysis, service revalidation, processing code and failure category.
A false progress flag means the stage was never observed to complete.
Unavailable status and times are null. Dispatch is a local attempt only.

The evaluation section is null on failure. On success it contains 14 typed
field comparisons projected to safe display values, totals, presence,
transcription, numeric, scale and representation checks and the unchanged
legacy outcome. Missing scale is null. Numeric amount contributes one field.
Scale is supplementary. See [evaluation conventions](../../evaluations/README.md).
The event is ephemeral and gives no payment authority.

## G5.11 independent origin evidence

`app/schemas/origin.py` defines `IndependentEvidence` with five separate fields:
extraction, visual review, classifier, provenance and payment verification. There is
no combined score or verdict. The classifier field stores a raw logit and is always
marked experimental. An AI scope can exist only with `VERIFIED_AI_ORIGIN`. Unavailable
checks carry a sanitized failure code and no score. Payment status is always
`NOT_PERFORMED`. See [ADR-0011](../adr/0011-local-origin-evidence.md).

## G5.12 combined assessment

`app/schemas/combined.py` defines `CombinedAssessment` under policy `G5.12-v5`. It holds
the SHA-256 of the original bytes, the unchanged G5.10-v4 `AnalysisResult` or the reason
there is none, the provenance evidence, a fixed `DISABLED` classifier marker and the
payment status `NOT_PERFORMED`. Recognition, extraction and visual evidence are separate
views. A validator recomputes the headline finding, so it cannot contradict the evidence.
See [ADR-0012](../adr/0012-combined-evidence-policy.md).
