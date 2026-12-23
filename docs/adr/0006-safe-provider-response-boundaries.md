# ADR 0006 · Safe provider response boundaries

Proposed for engineering review · 2026-12-15

## Context

FR-13 requires validated output and FR-15 separates failures from assessments.
A JSON decoder can discard duplicate fields before validation. Raw exceptions
can retain receipts, unknown keys and credentials. G1.2.2 deliberately exposed
internal failures while the error contract was pending. This decision replaces
the raw propagation policy in [ADR 0005](0005-provider-abstraction-and-dependency-injection.md).

## Decision

Future adapters must pass original text or bytes through parse_provider_response
or an equivalently verified boundary before returning ProviderAnalysis. Limit
input to 128 KiB of UTF-8 and 16 open objects or arrays. These provisional
resource limits exceed ordinary structural depth and constrain work before
recursion. Verbose escaped output may exceed the cap even if field lengths
would otherwise fit. No Gemini measurements informed the limits.

Scan delimiters outside strings, then use the standard JSON decoder's object
pairs hook for decoded key uniqueness at every object and parse_constant to
reject non-standard numbers. Validate the original text with Pydantic JSON
mode. Two bounded passes preserve strict enum, tuple, date and money forms.
There is no repair, coercion of mappings or schema relaxation.

Translate failures to a fresh ProcessingError after leaving the source handler.
Only a known code and fixed message are public. Unexpected exceptions at the
invocation boundary surface as INTERNAL_ERROR, a distinct defect signal for
future controlled monitoring. There is no silent fallback, automatic retry,
raw logging or assessment. Known vendor errors require explicit adapter
classification. Cancellation propagates through await.

## Alternatives

- Direct schema parsing alone accepts some repeated keys. Checking a decoded
  mapping is too late. Re-encoding that mapping also changes the wire input.
- Python model_validate on standard decoded JSON conflicts with strict Python
  collection, enum and date types. A new parsing dependency is unnecessary.
- Raising from None inside the handler suppresses display but retains source
  context. Forwarding even a known exception could carry notes or a cause.
- Treating every TimeoutError as a vendor timeout would misclassify local bugs.

## Consequences

The service still checks type and revalidates domain models. It cannot prove
what a prior decoder discarded or whether a claim is true. The parser guards
already received input. G2 must independently bound SDK buffering, transport
bytes and output tokens, verify schema compatibility and prevent credential
exposure. The public projection excludes tracebacks. In-process frame inspection,
caller exception context and malicious adapters remain outside the guarantee.

See [contracts](../architecture/data-contracts.md#processing-errors) and
[security baseline](../security/initial-security-baseline.md).
