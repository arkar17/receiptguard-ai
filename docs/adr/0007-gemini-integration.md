# ADR 0007 — Offline Gemini integration

2026-12-15 · Proposed for engineering review · G2.2 remains blocked

## Context

The [service contract](0005-provider-abstraction-and-dependency-injection.md)
requires one asynchronous extraction. The [validation boundary](0006-safe-provider-response-boundaries.md)
needs original JSON, including any repeated keys. A token limit cannot bound HTTP
memory. A vendor exception or a single warning can expose private input.

## Decision

Use google-genai 3.9.0 and directly declare HTTPX2 2.x. Compose through
`offline_gemini` in [gemini.py](../../app/providers/gemini.py). Require an
explicit synthetic SecretStr and a trusted local MockTransport. The context owns
the accepted transport, both HTTP clients and the SDK sync and async facades.
The injected adapter borrows the async client for multiple analyses inside that
scope. Close streams on every exit, then facades and clients on scope exit.
Do not construct unguarded clients or use this adapter as an upload endpoint.

Pin Developer API, v1, HTTPS host and exact model path. Reject ambient backend,
transport, TLS key logging and SDK replay switches. Explicit options override
ambient key, version and endpoint selection. Both clients ignore environment
proxies. Sync dispatch fails closed. The async transport checks method, URL and
Host, rejects ambient authorization and cookies, and strips upstream headers.
Redirects, SDK continuation, function calling and retries are disabled.
The mock has no retry layer. Any future network transport must use zero retries
and undergo independent verification of TLS, proxy and streaming behavior.

Use one inline PNG or JPEG up to 1 MiB with a signature check. Send
ReceiptGuard extraction v1, one candidate, 2048 output tokens, JSON MIME and a
fresh schema projection. Choose gemini-3.5-flash-lite by default or explicitly
select gemini-3.8-flash for comparison. No model switching, tools, grounding,
Files API, explicit cache resource or assessment. Send store=false and
cacheControl.mode=OFF. The installed SDK describes OFF as preventing writes while
allowing cache reads. Neither flag establishes zero retention. Verify support
and data terms before live use. Apply 20 s HTTP phase limits and a cooperative
25 s invocation deadline. Local cancellation cannot establish remote termination.

## Consequences

[Transport](../../app/providers/gemini_transport.py) accepts identity only.
It caps the accumulated body at 512 KiB before SDK buffering, even for errors.
It cannot limit upstream chunk allocation, headers, TLS buffers or total Python
heap. A bounded body can still allocate several copies during decoding. For
errors the SDK receives a local status-only envelope. Raw success mode bypasses
automatic parsing. Require one STOP candidate with one text part, reject
ambiguous or blocked output and send the unchanged text through the existing
128 KiB parser. This may discard otherwise usable multipart replies. Never
repair or concatenate. Status and typed failures become controlled codes.

Suppress vendor logging through namespace propagation boundaries, null sinks
and filters on existing handlers. This sacrifices upstream diagnostic detail.
Use only controlled application events. The [report](../reports/G2.1-completion-report.md)
records test evidence, residual risks and conditions for a separate live decision.

## G2.1-R clarification · 2026-12-15

The mock path remains the default. A [separate entry point](../../app/gemini_experiment.py)
prepares one fixed sample with zero HTTP retries and verified TLS settings.
It requires explicit authorization. The shared guard permits only timeout
extensions and consumes the experiment budget before dispatch. No connection
has been tested. The [readiness review](../reports/G2.1-R-readiness-report.md)
supersedes any inference that OFF prevents Gemini 3.5 cache writes. Treat
both implicit reads and retention as possible. G2.2 remains unauthorized.
