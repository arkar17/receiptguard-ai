# ADR 0004 · Domain models and trust boundaries

Proposed for engineering review · 2026-12-15

## Context

A receipt and its AI interpretation may both be misleading. Staff need exact
visible values and clear provenance even when evidence is incomplete. There is
no transaction-verification channel in V1.

## Decision

Use the existing Pydantic v2 dependency for immutable, closed nested contracts,
runtime validation and inspectable JSON Schema. Share validation configuration
in one fieldless base. Keep provider observations and extraction separate from
application-assigned evidence and assessment. Require verification by a human
even for a visually ordinary document. No calibrated authenticity data exists,
so scores would invite unjustified confidence.

Use fixed-point strings and Decimal to preserve precision. Keep original text,
date and local time independently optional. Null distinguishes missing payment
information from a visible zero fee. Project an explicit metadata allowlist from
the in-memory document to reduce accidental disclosure.

## Alternatives considered

- A single response record would let provider output set local conclusions.
  Dictionaries or plain dataclasses would need separate validation and schema code.
- Floats lose decimal precision. Integer minor units require a known currency
  and scale. Locale guessing risks changing the meaning of ambiguous values.
- Encoding bytes inline would make routine dumps carry complete receipts.
  Filtering logs after serialization would depend on every caller.

## Consequences and follow-up

Adapters must translate typed values and assign provenance explicitly.
Strict inputs may require rejecting provider responses. Generated schemas
cannot encode every runtime rule. Structural validity cannot detect lies or
authenticate a transfer. Frozen models protect ordinary use only.

See [contracts](../architecture/data-contracts.md) for input forms and limits.
G1.2.3 owns safe errors. G2 must verify provider compatibility. G3/G4 must
enforce early size, content and page checks, validate normalization and control
assessment construction. G5 must evaluate actual multilingual performance.
