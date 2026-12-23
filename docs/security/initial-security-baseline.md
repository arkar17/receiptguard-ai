# ReceiptGuard AI — Initial Security Baseline

| Field | Value |
| --- | --- |
| Gate | G4.3.1 restricted synthetic readiness |
| Status legend | **Implemented** = exists in code and is tested; **Planned** = not yet built |

> Planned controls are design intentions. They are **not operational**.

## 1. Secret management

| Control | Status | Evidence |
| --- | --- | --- |
| Credentials stored as `SecretStr`; masked in `repr`/`str`/JSON | **Implemented** | `app/config.py`; `test_secrets_are_masked_in_representations` |
| Empty credential placeholders treated as absent | **Implemented** | `test_empty_credential_placeholders_are_treated_as_absent` |
| No settings instantiated at import time | **Implemented** | `test_all_app_modules_import_without_credentials` (clean subprocess) |
| Fail-fast credential accessors that name only the variable | **Implemented** | `require_telegram_bot_token()`, `require_gemini_api_key()` |
| `load_settings()` converts `ValidationError`, `SettingsError`, `UnicodeDecodeError` and env-file `OSError` into a sanitised `ConfigurationError`: allow-listed variable names only (unknown key names withheld), fixed or schema-derived messages, no supplied values | **Implemented (G1.1-R1)** | `tests/unit/test_config_error_safety.py` |
| The underlying exception is **removed, not merely hidden**: `ConfigurationError` is raised after the `except` block, so `__cause__` is `None` and, for a standalone call, `__context__` is `None`; nothing else stores it | **Implemented (G1.1-R1)** | `test_validation_failures_are_sanitised_and_unchained`, `test_nested_handler_context_is_caller_owned_only` |
| Programming errors (e.g. `TypeError`) are not masked as configuration errors | **Implemented (G1.1-R1)** | `test_unexpected_programming_errors_are_not_masked` |
| `.env`, `.envrc`, secret config files, keys, receipt-like images/PDFs (everywhere), uploads, temp files, private evaluation data and logs (incl. rotated) git-ignored; `.env.example` tracked with placeholders only | **Implemented** (extended in G1.1-R1) | `.gitignore`; `git check-ignore` evidence in the G1.1-R1 report |
| Well-formed `.env` lines with an unknown key rejected (catches misspelt variables) | **Implemented** | `test_unknown_key_in_dotenv_is_rejected` |
| Tests isolated from every case variant of settings variables in the developer's environment | **Implemented (G1.1-R1)** | `tests/env_isolation.py`, `tests/unit/test_env_isolation.py` |
| Pre-commit secret scanning (e.g. gitleaks) | Planned (G6) | — |
| Platform secret store for deployment | Planned (G7) | — |

**Known caveats and limitations:**

- F-1 clarification. Even with `hide_input_in_errors=True`, raw Pydantic
  error text and repr can expose unknown field names in error locations.
  Use only `load_settings()` for application configuration. Never log raw
  errors, including schema failures or provider responses.
- Pydantic's raw `ValidationError.errors()` / `.json()` can contain input values
  even with `hide_input_in_errors=True` (verified by
  `test_raw_validation_error_details_can_still_hold_input`). Only
  `load_settings()` is safe; never log a raw settings `ValidationError`.
- `raise ... from None` only suppresses traceback *display*; the original
  exception stays reachable via `__context__`. This was the G1.1 defect R-01,
  fixed in G1.1-R1 by raising outside the handler.
- If a caller invokes `load_settings()` inside its own `except` block,
  `ConfigurationError.__context__` is the caller's exception (caller-owned).
  Callers must not put secrets in their own exceptions.
- Debuggers, profilers, `sys.settrace`-based tools or monitoring agents that
  inspect live frames *while* the settings exception is being handled, or that
  capture frame locals, are outside the guarantee.
- Malformed `.env` lines (no `=`, unterminated quote) may be skipped by
  python-dotenv with a warning rather than rejected.
- `frozen=True` settings are not a security sandbox: `model_copy(update=...)`
  and `object.__setattr__` bypass validation and immutability (R-08). G4.1
  authorization must use only the instance returned by `load_settings()` and
  never accept derived copies or user-controlled updates.
- Git ignore rules do not protect files that are already tracked or added with
  `git add -f`.

**If a credential is exposed:** revoke/regenerate it immediately (BotFather
`/revoke` for Telegram; Google AI Studio for Gemini), then update the local
`.env`.

## 2. Telegram authorization · offline G4.1

[TelegramCommands](../../app/bot/application.py) loads settings once with
load_settings. By default env_file=None disables dotenv. The immutable settings
instance is captured directly. Neither user input, bot data nor environment
changes after construction supply authorization. R-08 remains relevant to code
that can bypass Pydantic or mutate process state. The adapter trusts composition.

Only ordinary private messages with matching positive integer chat and user IDs
are eligible. Require an explicitly human sender and membership in the validated
allow-list. An empty list denies everyone. Ignore usernames and display names.
Silently drop unauthorized updates without recording identities or returning
a denial message. Only the explicit offline composition processes synthetic files. Ignore missing, bot,
anonymous, forwarded, edited, business, group, channel, callback, unknown or
mixed updates. Exactly one terminal gateway owns command dispatch. Future
handlers must pass the same authorization check before any protected work.

PTB includes tokens in URLs, debug records, Bot and Application representations
and some exceptions. Keep framework objects, request adapters and error contexts
private. Suppress telegram, httpx and httpcore before framework construction.
Stop propagation and filter existing vendor handlers. A null sink blocks
lastResort. Log fixed events only. Lifecycle failures become detached INTERNAL_ERROR
and reply failures stop without a second attempt. Never enable verbose HTTP
tracing or install new vendor handlers without rechecking this boundary.
No real token, polling, customer downloads or live API calls are authorized.

## 3. Financial data privacy

- No permanent storage of uploaded receipts by default — **Planned** (no storage exists today).
- Receipts processed in memory or in temporary files deleted after use — **Planned (G3)**.
- Logging policy (below) excludes receipt contents and personal financial data — **Implemented as policy; enforced by review**.
- Local receipt, upload, temp, log and private evaluation paths are git-ignored — **Implemented**.

## 4. Free-tier AI data-handling concerns

- Free-tier AI services may retain or use submitted content under terms
  different from paid tiers. Terms must be re-checked in official
  documentation before any live experiment. G2.1 permits synthetic local tests only.
- **Only synthetic or explicitly authorized samples** may be sent (ADR-0003).
- No real customer financial documents to unpaid services.

## 5. Secure file processing

**Implemented offline in G3.1.** The [inspector](../architecture/data-contracts.md#preliminary-file-inspection)
accepts immutable in-memory bytes and checks the configured size before
signature inspection or hashing. Only a single allowed header at offset zero
can pass. Optional labels can cause rejection and never select the format.
There is no filesystem, network, credential, client or logging operation.
Expose only ProcessingError.public(). Exclude names, document contents and
fingerprints from logs and persistence. SHA-256 can link identical files.
Representation suppression cannot protect raw attributes, dataclass dumps,
debuggers, caller-owned exceptions or traceback locals.

Malformed bodies and polyglots can pass preliminary checks. This gate
neither validates internal structure nor executes any embedded content.
A fingerprint supplies no authenticity or payment verdict.

**G4.2 offline transport.** The [downloader](../../app/bot/download.py) uses
the installed HTTPX client with a mandatory mock transport. Only fixed HTTPS
api.telegram.org paths are built from a checked token and a restricted relative
path. Reject schemes, traversal, percent escapes, query, fragment, empty segments
and unexpected file IDs. No redirects or environment proxies. Verification is
enabled, though mocks do not exercise TLS. Connection timeout is 5 seconds,
read/write/pool timeouts are 10 seconds and both requests share 25 seconds.

Require status 200, identity encoding and no Content-Range. Reject ambiguous
framing. Bound metadata to 16 KiB and enforce the lower of the configured byte
cap and 20,000,000 bytes for the file. Check each raw chunk before writing it
to memory and compare final length with every available size. Without any
length, rely on successful stream termination and G3 validation. No disk files.
Vendor suppression covers both requests. Adapters necessarily see secret URLs.
Do not expose traces, raw transport errors or update objects.

One active workflow per user, capped per bot instance. Busy requests never
enter a waiting list. Cancellation waits for outstanding native preparation.
Thread offloading does not contain decoder crashes or impose CPU deadlines.
Review duplicate delivery, quotas, process isolation and memory limits before
live use. Allow-list membership never authorizes external AI use. Any future
Gemini experiment requires separate approval and enforcement of the pinned
synthetic boundary. G3.3 must bound PDF
pages and rendering, reject malformed or encrypted PDFs and avoid scripts
and links. If later stages need temporary files, use private storage and
guaranteed cleanup. Customer intake remains disabled.

### Image-only preparation

[G3-SEC-01](G3-SEC-01.md) blocks PDF processing by owner decision.
G3.4-A recognizes the signature through G3.1 and returns PDF_UNAVAILABLE
without parsing or rendering. Preliminary errors retain precedence. Never
forward a rejected upload to a provider. PreparedImage references the original
bytes, including any private metadata. Keep it in memory only for the task.
Exclude dataclass dumps, fingerprints, filenames and traceback locals from
logs and telemetry. No customer intake or external delivery is enabled.

### Static PNG and JPEG controls

G3.2 uses pinned Pillow 13.0.0 and [bounded container checks](../reports/G3.2-completion-report.md).
Only one static frame is permitted. APNG and MPF markers are rejected even
when a decoder could display a fallback frame. Limits default to and cannot
exceed 8192 per side and 20 million pixels total. This allows long screenshots
and typical phone images while limiting a four-byte raster to about 76 MiB.
Actual peak memory includes metadata, compressed input and decoder buffers.
Three concurrent rasters alone could require about 229 MiB.

No per-request changes to warning filters, Pillow bomb thresholds or truncation
policy occur. Configure logging once before workers start. PIL inherits a WARNING
floor from its namespace. Keep child loggers and warning capture under trusted
control. Do not reconfigure them during processing. The service refuses risky
metadata debug paths. Never retain raw metadata or log error frames.
The application inspects carrier labels only. Pillow itself may decompress text
or read EXIF for DPI. Preserve original bytes and digest. A future derivative
requires separate provenance and authorization.

G4 must bound concurrency, queueing, streamed bytes and execution time before
customer intake. G4.2 preserves the single-dot rule. G6 must verify process
isolation, native crash containment, CPU and memory quotas, decoder patches,
consent, logging and retention. Byte and pixel budgets cannot prevent CPU
exhaustion, decoder vulnerabilities or native crashes. Decoding cannot establish
payment or authenticity.

## 6. Prompt injection defenses (prompt and schema in G2.1, evaluation pending)

- Treat all text inside receipts as untrusted data, never instructions.
- Fixed system instructions; structured output schemas; Pydantic validation of every response.
- Assessment decisions made by deterministic code from validated fields, not free-form model text.
- Evaluation set includes receipts containing injected instructions.

## 7. Provider error handling

**Implemented offline in G1.2.3.** The [parser](../architecture/data-contracts.md#raw-provider-responses)
checks 128 KiB of UTF-8 and 16 open containers before JSON decoding, rejects
duplicate decoded keys and validates the original text. This constrains parser
work only. [G2.1](../adr/0007-gemini-integration.md) bounds identity bodies
to 512 KiB before SDK buffering and requests at most 2048 output tokens.
The transport drops error details. Application errors expose static codes only.

The parser and invocation service raise fresh ProcessingError instances outside
source handlers. Raising from None inside a handler would retain context.
The public projection contains only a canonical code and static message.
Known exceptions are rebuilt to discard notes, causes and arbitrary args.
Unexpected invocation exceptions become INTERNAL_ERROR. Cancellation propagates.
Neither path logs or constructs an assessment. Tests cover canaries in ordinary
exception formatting, standard logging, causes, contexts and public fields.

Python can attach a caller's active exception as context. Never forward the
exception itself. Standard tracebacks may show source lines and caller context.
Debuggers, frame locals, telemetry capturing locals and malicious in-process
code are outside this guarantee. Do not log raw exceptions, provider responses
or receipt data. Use only approved controlled fields. R-04 remains open and
F-6 separate verification completed in Pre-G2 for the reviewed R-01 fix only.

### G4.0 offline assessment

Use synthetic uploads and injected fake providers only. No live Gemini or
Telegram composition is authorized. The separate G2 free-tier experiment
remains restricted to its pinned synthetic fixture and separate owner approval.
Protocol injection cannot sandbox a malicious implementation. Control composition.

The application revalidates claims, assigns provenance and uses structured
categories and severity. It never follows generated instructions. Provider prose
is excluded from decision logic and generated evidence. Treat extracted fields,
dumps and traceback locals as private and potentially adversarial. No status
approves a transaction. Always require independent verification.
G4.2 preserves the private command gate and caps mocked streams. G4.3.2 requires review of provider access and escaped localized output
with the reminder. G6 isolation and resource review remain outstanding.

**Provider safeguards**

- G2.1 uses 20 s HTTP timeouts and a 25 s deadline. No retry is authorized.
- Map provider errors to a generic `processing error` outcome for users.
- Never log provider request URLs, headers, API keys or raw document content.

## 8. Request rate limits (planned, G4/G4.1)

- G4.0 limits active calls per shared service via MAX_CONCURRENT_ANALYSES. Queue size, cross-process limits and deadlines remain separate obligations.
- Per-user rate limiting to protect free-tier quotas.

## 9. Cost safeguards

The [G2.1-R experiment](../reports/G2.1-R-readiness-report.md) is disabled
by default. Never run it before owner confirmation and separate authorization.
A key cannot opt in. Only the exact reviewed PNG may leave the application.
The experiment reads process settings only after opt-in. Never supply keys
through arguments. Reject conflicting credentials, endpoints and SDK modes.
Ignore proxies, verify TLS, reject overrides and redirects. One dispatch per
invocation even after failures. Repeated invocations are outside that limit.
Application code cannot verify account billing or prevent another process
from starting. Never infer zero retention from OFF or store=false.
Implicit server caching and unpaid human review remain possible. Exclude
customer material entirely. Two owner-reported launches consumed the earlier permission. Do not rerun.

G2.2-R1 limits field output to the digest-checked fixture. The opt-in terminal
event is separate from application logs. It emits closed enums, typed amount
and date values and a finite list of fixture spellings. Arbitrary text,
unsupported optional values, observations and limitations never pass through.
Control characters fail validation or are withheld. ASCII JSON escaping is
a second boundary. Never persist event output as customer telemetry.
Only explicit exception types and observed HTTP status inform diagnostics.
No error strings, causes, stack traces, URLs, headers or payloads are recorded.
Terminal capture, debuggers, foreign instrumentation and hostile code remain risks.


- Free tier only; no billing enabled (ADR-0003).
- Track estimated tokens/cost per analysis (G4/G5).
- Hard stop on quota errors; no automatic fallback to a paid provider.

## 10. No automatic payment approval

- The system never approves, rejects or executes payments, and never claims
  authenticity or independent verification. User-facing replies will always
  instruct staff to confirm payment through a trusted channel.

## 11. Logging policy

**Implemented** (`app/logging_config.py`, tested):
- Standard-library logging to stderr; UTC timestamps (verified under a non-UTC
  time zone); no file logging; no external service.
- The requested level is validated **before** any logging state changes; an
  invalid level raises `ValueError` and leaves handlers and levels untouched
  (G1.1-R1).
- Idempotent for ReceiptGuard's own handler. Foreign root handlers (e.g. from
  `logging.basicConfig`) are deliberately preserved, so they also emit each
  record; duplicate output is therefore **not** prevented globally.
- G2.1 suppresses the namespaces listed in `PROVIDER_LOGGERS`, including
  google_genai, httpx2 and httpcore2. Existing vendor handlers are filtered.
  Propagation stops before root handlers. Null sinks prevent fallback stderr
  emission even for critical errors. Configuration runs before SDK setup.

R-04 remains open beyond the tested Gemini and Telegram paths. New direct handlers,
reconfiguration, unreviewed dependencies, application messages, instrumented
traces, local variables and hostile code can disclose private material.
No general redaction exists. Recheck the logger list on dependency changes.

| Gate | Required before proceeding |
| --- | --- |
| G2 (before live Gemini calls) | Review google-genai error and logging paths for API-key exposure; never log request objects or headers. |
| Before live Telegram | Repeat G4.1 credential canaries for actual runner, polling lifecycle, HTTP clients, handlers and infrastructure. |
| G6 | Comprehensive logging security assessment. |

**Policy for future code** (enforced by review; **no automatic redaction is implemented**):
- Never log credentials, request URLs containing tokens, receipt images/text,
  extracted amounts, names, account or phone numbers, or transaction references.
- Log event names, outcome statuses, durations, sizes, page counts, provider
  names only when approved. G4.1 does not log user IDs.

## G4.3.1 restricted session

- Require the exact flag, environment-only settings, nonempty allowlist and
  local pin before network initialization. Suppress SDK, Telegram and HTTP
  logging and keep Pillow metadata out of debug logs. Never inspect raw PTB
  objects, exception locals or process environments in telemetry.
- Use verified HTTPS without redirects, environment proxies or transport
  retries. Cap getFile JSON at 16 KiB and raw download at 41,327 bytes within
  25 seconds. Reject mismatches before native decoding. Digest authorization
  applies only to this synthetic file. The Telegram API still sees messages
  and the app may briefly hold rejected bytes in memory.
- A session-local update ID and admission flag complement one shared one-shot
  generation transport. Restarts lose both protections. Cancellation cannot
  undo a remote dispatch. Active native work may extend shutdown beyond 300 s.
- Webhook and pending-count checks are snapshots. Another sender or consumer
  can race startup. Telegram retains its update filter and may retain messages.
  The [runbook](../runbooks/G4.3.1-synthetic-session.md) requires explicit
  approval and an idle dedicated bot. No live traffic is authorized here.
- No native sandbox, general abuse protection, third-party retention guarantees
  or production clearance. G3-SEC-01, PDF deferral and G5-E01 remain open.
