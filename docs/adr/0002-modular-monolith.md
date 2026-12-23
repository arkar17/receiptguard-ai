# ADR-0002: Modular monolith with a Telegram-independent core

- **Status:** Accepted (G1.1) — subject to engineering review
- **Date:** 2026-12-14

## Context

V1 has one user interface (Telegram), one initial AI provider (Gemini), a
single developer, a zero budget and a low expected load (3 concurrent
analyses). The project must still demonstrate clean boundaries, testability
and the ability to swap AI providers for evaluation.

## Decision

- Build a **single deployable Python application** organised into packages
  with explicit responsibilities: `bot` (Telegram adapter), `api` (HTTP edge),
  `services` (orchestration), `providers` (AI adapters), `schemas` (data
  contracts), `security` (safeguards), plus `config` and `logging_config`.
- **Dependency direction:** edge adapters → core services → provider adapters.
  The core never imports Telegram or web-framework types; provider SDK types
  stay inside `app.providers`.
- Introduce interfaces only where a second implementation is real (AI
  providers for comparison), not speculatively.
- In G1.1, packages contain documentation only — no empty classes or stub APIs.

## Alternatives considered

| Alternative | Why not chosen |
| --- | --- |
| Microservices | Network hops, deployment and observability overhead, distributed failure modes and cost with no scaling need. |
| Single-file bot script | Fast to start but mixes Telegram, AI and business rules, making testing, provider comparison and evaluation hard. |
| Framework-centric design (logic in Telegram handlers) | Couples assessment to one channel; prevents offline evaluation harness reuse. |
| LangChain / LangGraph orchestration | Excluded from V1 scope; a single multimodal call does not need an agent framework. |

## Rationale

A modular monolith keeps operations trivial while preserving the seams that
matter: the evaluation harness (G5) can call the core directly without
Telegram, and providers can be compared behind one interface.

## Consequences

- One process to run, test and deploy.
- Boundaries are enforced by convention and review, not by process isolation.
- Future extraction of a component into a service remains possible because
  dependencies point one way.

## Known limitations

- No automated import-boundary enforcement yet (a tool such as import-linter
  could be considered later if violations appear).
- Horizontal scaling is not a V1 goal.
