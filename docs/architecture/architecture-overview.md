# ReceiptGuard AI — Architecture Overview

| Field | Value |
| --- | --- |
| Status | G2 integration conditionally approved. G3.1 and G3.2 accepted at report review. G3.4-A accepted at report review. G4.0 accepted at report review. G4.1 accepted at report review. G4.2 accepted at engineering report review. G4.3.1 pending review. |
| Style | Modular monolith (see [ADR-0002](../adr/0002-modular-monolith.md)) |

This document separates **what exists** (G4.3.1 foundation and the G5.12 evidence path) from **what is planned for V1**.

## 1. Implemented architecture

The foundation and the provider invocation path are independently testable.
G4.0 connects preparation to an injected fake provider for offline assessment.

```mermaid
flowchart LR
    env[".env (git-ignored)<br/>+ process environment"] --> cfg["app.config<br/>AppSettings / load_settings()"]
    cfg -->|log_level| log["app.logging_config<br/>configure_logging()"]
    log --> stderr[(stderr)]
    tests["tests/ (pytest)<br/>env isolation + network guard"] -.-> cfg
    tests -.-> log
```

| Module | Responsibility | Status |
| --- | --- | --- |
| `app/config.py` | Typed settings, validation, secret masking, credential accessors, secret-safe loading | Implemented |
| `app/logging_config.py` | Idempotent stdlib logging setup; caps HTTP-client loggers at WARNING | Implemented |
| `app/schemas` | [Domain contracts](data-contracts.md) | Implemented |
| `app/providers/gemini*.py` | SDK adapter, generation hints and bounded mock HTTP | Offline |
| `app/providers/base.py` | Async AIProvider protocol | Implemented |
| `app/errors.py` | Controlled processing codes and public messages | Implemented |
| `app/providers/parsing.py` | Bounded UTF-8, JSON safety and strict contract validation | Implemented |
| `app/services/image_inspection.py` and `image_structure.py` | Static PNG/JPEG framing, resource checks, Pillow verification, decoding and carrier flags | Implemented offline |
| `app/services/document_preparation.py` | Route inspected uploads and preserve original images | Offline, PDF deferred |
| `app/services/file_inspection.py` | Preliminary in-memory size, signature, metadata and SHA-256 checks | Implemented offline |
| `app/services/assessment.py` | Image orchestration and versioned evidence policy | Offline |
| `app/services/provider_invocation.py` | Validate, await injected provider, revalidate | Implemented |
| `tests/fakes/ai_provider.py` | Deterministic offline results and event control | Test only |
| `app/bot` | Private commands, offline receipt admission, bounded streams and bilingual templates | Mock HTTP only |
| `app/api`, `app/security` | Docstrings describing future boundaries only | Planned |

### G5.12 combined evidence path

```mermaid
flowchart LR
    F[Original received bytes] --> P["Provenance check<br/>isolated process, no network"]
    P --> R[Existing preparation and quality screen]
    R --> G[Injected provider]
    G --> V[G5.10-v4 review]
    P --> C["G5.12-v5 combined result"]
    V --> C
    G -. failure .-> C
    C --> T[English Telegram report]
```

[The combined service](../../app/services/combined.py) checks provenance before any
preparation. The provider never receives that result. A provider failure still reaches
the combined result, so a verified finding is kept. The experimental classifier is not
part of this path. The restricted demo
[app/telegram_provenance_demo.py](../../app/telegram_provenance_demo.py) is the only live
entry point for G5.12. See [ADR-0012](../adr/0012-combined-evidence-policy.md).

### G4.1 command path

```mermaid
flowchart TD
    C[Explicit construction] --> S[load_settings and credential check]
    S --> B[Suppress vendor diagnostics and build PTB Application]
    M[Two injected mock request adapters] --> B
    B --> I[Explicit initialize · mock getMe]
    I --> U[Synthetic Update via process_update]
    U --> G[Single terminal TypeHandler]
    G -->|Unsupported or unauthorized| X[Ignore silently]
    G -->|Private allow-listed human| T[Exact command lookup]
    T -->|Other text or attachment| X
    T -->|start, help, status| R[Plain bilingual reply · mock sendMessage]
    R -->|Failure| E[Fixed event and stop]
```

The command adapter holds the framework privately and exposes initialization,
single-update dispatch and shutdown. The default path ignores attachments.

### G4.3.1 restricted composition

[The entry point](../../app/telegram_experiment.py) checks a single CLI flag,
then validates environment-only settings and the local fixture before building
one SDK client and two PTB request adapters. Imports are inert. Initialization
calls getMe and checks getWebhookInfo. One event loop drives getUpdates and
Application.process_update directly. No updater queue or webhook server runs.

After the existing private gateway, [SyntheticTrial](../../app/bot/trial.py)
records the highest accepted update ID before awaiting anything. A single
active submission uses the shared bounded transfer. The exact PNG digest
opens admission to ReceiptAssessmentService once. Its preparation service
validates the image and the provider wrapper rechecks the bytes before the
one-shot transport. G4.0-v1 determines the bilingual result. The same
transport lives until shutdown, including failures and cancellation.

A 300-second deadline covers startup and processing. Completion, interruption
or failure unwinds the Telegram and Gemini clients. No persistent queue or
restart exists. See the [operator procedure](../runbooks/G4.3.1-synthetic-session.md)
for Telegram side effects and authorization.

### G4.2 offline submission workflow

```mermaid
flowchart TD
    U[Synthetic private update] --> G[G4.1 authorization]
    G -->|denied| I[Ignore]
    G -->|authorized attachment| A[Per-user and overall admission]
    A -->|full| B[Bilingual busy response]
    A -->|admitted| P[Choose one variant or image document]
    P -->|invalid, PDF or oversized| E[Controlled response]
    P -->|eligible| K[Acknowledge]
    K --> M[Mock getFile · bounded metadata]
    M --> F[Mock file stream · enforce byte cap]
    F --> S[ReceiptAssessmentService]
    S --> D[Worker thread · G3.4-A via G3.1 and G3.2]
    D --> V[Injected fake via ProviderInvocationService]
    V --> R[G4.0-v1 and bilingual result]
    M -->|failure| E
    F -->|failure| E
    S -->|failure| E
```

Only the optional paired offline_provider and file_transport dependencies enable
this path. The latter must be HTTPX MockTransport. The bot never constructs a
Gemini adapter. On one event loop the active user set is checked and updated
without an intervening await. A finally block releases admission after reply,
error or cancellation. Threaded preparation is shielded and drained before
cancellation propagates. The provider remains on the event loop. This bounds
admitted work within one instance and leaves native process isolation open.

### G4.0 assessment workflow

```mermaid
flowchart TD
    U[Synthetic ReceiptUpload] --> S[ReceiptAssessmentService · capacity slot]
    S --> P[prepare_document]
    P -->|invalid or PDF| E[ProcessingError · no assessment]
    P -->|original PNG or JPEG| D[ReceiptDocument · new UUID]
    D --> I[ProviderInvocationService]
    I --> F[Injected fake AIProvider]
    F --> V[Revalidate nested ProviderAnalysis]
    I -->|failure| E
    V -->|invalid| E
    V --> R[Policy G4.0-v1]
    P -->|local measurements| R
    R --> A[AnalysisResult · independent verification required]
```

One shared service per event loop limits active analyses with a semaphore.
Each call acquires capacity before preparation and releases it on return,
failure or cancellation. A rejected upload never reaches the provider.
Cancellation propagates. There is no retry, fallback or live client factory.
The [decision table](data-contracts.md#assessment-policy) governs completed claims.

### Internal invocation path

```mermaid
sequenceDiagram
    participant T as Offline test
    participant S as ProviderInvocationService
    participant P as Injected AIProvider
    T->>S: Construct with fake or alternative provider
    T->>S: await analyze(document)
    S->>S: Validate ReceiptDocument instance
    S->>P: await analyze(document)
    opt Adapter receives raw JSON
        P->>P: Bound bytes and depth, check keys, validate JSON
    end
    P-->>S: ProviderAnalysis
    S->>S: Check type and revalidate nested claims
    S-->>T: Validated ProviderAnalysis
```

[ADR 0005](../adr/0005-provider-abstraction-and-dependency-injection.md)
explains structural typing and constructor injection. The provider is the
service's only stored state. [ADR 0006](../adr/0006-safe-provider-response-boundaries.md)
supersedes raw exception propagation. The diagram shows success. Input, provider
and result failures leave the service as ProcessingError. Future presentation
code may use only its public projection. Cancellation propagates through await.
No assessment occurs on failure. The parser cannot reconstruct discarded keys.
Future adapters must use it or an equivalently verified boundary on original
responses. The gated Gemini experiment is separate from document intake.

## 2. System context (planned V1)

```mermaid
flowchart LR
    staff["Authorized staff<br/>(Telegram user)"] <--> tg["Telegram Bot API"]
    tg <--> rg["ReceiptGuard AI<br/>(single Python process)"]
    rg <--> ai["Multimodal AI provider<br/>(Gemini first)"]
    staff -. "confirms payment via<br/>trusted channel" .-> bank["Own banking app"]
```

ReceiptGuard has **no connection** to banks or payment providers. The dashed
line is a human action outside the system.

## 3. Planned component boundaries

```mermaid
flowchart TB
    subgraph edge["Edge adapters"]
        bot["app.bot<br/>Telegram adapter"]
        api["app.api<br/>HTTP (health / webhook)"]
    end
    subgraph core["Channel-independent core"]
        svc["app.services<br/>Application service"]
        doc["Document processing<br/>(G3)"]
        val["Output validation<br/>app.schemas"]
        assess["Assessment engine"]
        fmt["Response formatter<br/>(Burmese / English)"]
    end
    subgraph infra["Infrastructure adapters"]
        prov["app.providers<br/>AI provider adapters"]
    end
    sec["app.security"]
    cfg["app.config + app.logging_config"]

    bot --> svc
    api --> bot
    svc --> doc --> prov --> val --> assess --> fmt
    svc --> sec
    bot -.uses.-> cfg
    svc -.uses.-> cfg
```

Dependency rule: edge adapters depend on the core; the core never imports
Telegram or HTTP frameworks; provider SDK types do not leave `app.providers`.

### Telegram adapter roadmap (`app.bot`)
- Receive updates from private chats only.
- Enforce `ALLOWED_TELEGRAM_USER_IDS`; **an empty list denies everyone**.
- G4.2 bounds advertised and streamed bytes in offline tests.
  PDF processing remains deferred under G3-SEC-01.
- G4.3.2 requires separate owner approval for live integration and review of safe,
  localized results with an independent-verification reminder. Keep both
  languages together until native review and language selection are approved.

### Core application service (`app.services`, G4.0)
- Orchestrate processing for one document; bound concurrency (`MAX_CONCURRENT_ANALYSES`).
- Map failures to explicit non-assessment outcomes (unsupported, limit exceeded, provider error).
- Latency and cost evaluation remain pending.

### Document processing (G3)

[G3.1](../reports/G3.1-completion-report.md) is a synchronous in-memory
service. G4.2 caps streamed bytes in the mocked adapter. Preparation
passes immutable bytes and optional untrusted labels to
`inspect_upload` with trusted settings. The service returns measurements only.
The caller owns the original bytes and must keep the result paired with those
same bytes. See the [contract](data-contracts.md#preliminary-file-inspection).

[G3.2](../reports/G3.2-completion-report.md) accepts the upload directly.
It calls G3.1 internally, rejects PDF, checks container framing and counts
metadata carriers. Pillow opens only the detected codec. The service checks
dimensions and frame policy, verifies, closes, reopens, rechecks and loads
pixels. It checks the decoded properties again and closes both images and
streams even on failure. The caller retains the original.

G3.4-A exposes prepare_document. It performs G3.1 once and routes PNG and
JPEG to the same internal G3.2 checks as inspect_image. Neither public entry
point accepts an inspection supplied by the caller. The PDF branch immediately
raises PDF_UNAVAILABLE under [G3-SEC-01](../security/G3-SEC-01.md).
A future authorized G3.3 integration can replace that branch and extend the
result type with a distinct PDF result carrying ordered derivatives. G4.0 forwards
only a prepared image to the injected provider in offline tests. An extraction
remains an untrusted claim. The policy surfaces concerns for human review.
Only a trusted independent payment channel can confirm the transaction.

### AI provider adapters

[ADR 0007](../adr/0007-gemini-integration.md) defines the G2.1 path.
The offline context lends GeminiProvider to ProviderInvocationService.
The SDK serializes inline image bytes for a guarded local HTTP transport.
The adapter checks raw candidate text through the shared parser before
service revalidation.

[G2.1-R](../reports/G2.1-R-readiness-report.md) adds a separate disabled
entry point in app/gemini_experiment.py. Only the exact authorization
argument permits fixture verification, process-only settings and transport
setup. Both paths share the SDK and BoundedTransport. The experiment permits
one dispatch on a single verified HTTPS connection configuration. Tests
substitute dispatch before any connection. The default output remains one status line.
There is no upload path.

[G2.2-R1](../reports/G2.2-R1-evaluation-diagnostics-report.md) optionally
emits one fixed-schema JSON line before the status. A per-invocation
Diagnostics instance travels through the Gemini factory, adapter and transport.
It carries no credentials, receipt data or exceptions. The runner measures
service invocation and performs the pinned comparison after shutdown. The
provider-independent protocol, service and error contract stay unchanged.
Only the existing authorization argument followed by `--diagnostics` selects
detailed output. No further live invocation is authorized.

### Validation and assessment (`app.schemas` + assessment engine, G1.2/G4)
- Pydantic models validate every AI response; invalid output never reaches users.
- Independent Myanmar numeral and currency normalization remains pending.
- Assessment combines AI observations and metadata evidence into
  `NO_OBVIOUS_ANOMALIES` / `SUSPICIOUS` / `INCONCLUSIVE` with listed evidence —
  never a genuineness claim or uncalibrated percentage.

## 4. Configuration and security boundaries

- The command adapter constructs settings once via
  `load_settings()` (the only supported loading path) and passed explicitly; no
  import-time global settings. `load_settings()` raises a sanitised
  `ConfigurationError` that does not retain the underlying exception (G1.1-R1).
- The settings object is frozen, but this is not a security boundary
  (`model_copy(update=...)` / `object.__setattr__` bypass it); the Telegram
  adapter must authorize against the instance returned by `load_settings()`.
- Credentials are `SecretStr`; integrations call `require_telegram_bot_token()`
  / `require_gemini_api_key()` and unwrap the value only at the SDK boundary.
- Logging excludes credentials, receipt content and personal financial data.

## 5. Planned data flow

```mermaid
sequenceDiagram
    participant B as Telegram adapter
    participant S as Application service
    participant D as Document processing
    participant P as Provider adapter
    participant V as Validation
    participant A as Assessment
    participant F as Formatter
    B->>B: authorize user, check type/size
    B->>S: document bytes + metadata (no Telegram types)
    S->>D: validate & prepare
    D-->>S: pages + metadata evidence
    S->>P: analyse
    P-->>S: ProviderAnalysis
    S->>V: revalidate returned instance
    V-->>S: typed extraction or validation failure
    S->>A: assess
    A-->>S: status + evidence
    S->>F: format (language)
    F-->>B: message text
```

## 6. Local development architecture

- Single process, run with `uv run` from a uv-managed Python 3.13 virtual environment.
- Configuration from local `.env` (git-ignored) or shell environment.
- Tests run offline: a pytest fixture blocks Python socket connections and
  removes every case variant of settings variables from the environment.
- No containers, databases, queues or cloud services.

## 7. Future deployment considerations (G7, requires approval)

- Telegram long polling vs webhook (webhook would require `app.api` + HTTPS).
- Single small container on a free-tier-compatible host; secrets from the platform's secret store.
- No persistent receipt storage; ephemeral temp files only.
- Any cloud resource or billing change requires explicit project-owner approval (ADR-0003).
