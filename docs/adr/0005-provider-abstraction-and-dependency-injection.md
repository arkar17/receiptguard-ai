# ADR 0005 · Async provider abstraction and constructor injection

Proposed for engineering review · 2026-12-15

## Context

FR-17 requires interchangeable providers for comparison. ADR 0002 keeps the
core independent of SDKs. Tests need to control output, failure and cancellation
without sending receipts or loading credentials.

## Decision

Define AIProvider as a structural typing.Protocol with one async analyze method
from ReceiptDocument to ProviderAnalysis. A matching adapter satisfies mypy
without inheriting from the protocol. Awaiting the call allows a future network
adapter to yield during I/O and preserves task cancellation. Implementations
must themselves avoid blocking the event loop.

Pass the provider to ProviderInvocationService at construction. One service
holds one provider reference. No global selection, settings lookup, container
or service locator is needed. Tests inject a deterministic fake from tests/fakes
or another independent implementation.

Check the input and output model types and call their model_validate methods
using the shared revalidation policy. A future adapter owns vendor translation
and initial validation. The application rechecks returned instances because
unchecked construction and copying can defeat initial validation. Never treat
raw mappings as a successful invocation.

## Alternatives

- An ABC would require nominal coupling for ordinary subclasses and offers
  little shared behavior here. Direct SDK dependencies would spread vendor
  types and construction into the service.
- A synchronous API would complicate async callers and cancellation. A DI
  framework would add machinery for one dependency.
- A runtime-checkable protocol cannot verify the actual returned claims.
  Static compatibility plus validation of concrete domain records covers the
  two different responsibilities.

## Consequences

The interface gives no assurance of equal model capabilities, factual accuracy
or payment verification. Assessment and evidence assignment stay outside this
service. An adapter is trusted in-process code. Revalidation cannot sandbox it.
The fake exercises wiring only and has no production role.

Provider exceptions, validation failures and cancellation propagate. No retries,
timeouts, logging or user-facing translation occur. Raw exceptions may contain
receipt data or secrets. Keep this service behind a future sanitized boundary
before any Telegram exposure. See [pending obligations](../architecture/data-contracts.md#pending-obligations).
