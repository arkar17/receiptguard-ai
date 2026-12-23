# ADR-0003: Local development, free-tier AI experimentation and secrets handling

- **Status:** Accepted (G1.1) — subject to engineering review
- **Date:** 2026-12-14

## Context

The development budget is zero. A Gemini API project on the free tier and a
Telegram bot have been created by the owner. Receipts contain personal
financial data. Free-tier AI services may use submitted content differently
from paid tiers (e.g. for product improvement or human review), according to
the provider's terms at the time of use.

## Decision

1. Develop and test **locally**. No cloud resources, deployment or billing
   changes without explicit project-owner approval.
2. Use **free-tier** AI access for experimentation only, starting in G2.
3. **Do not send real customer financial documents to unpaid AI services.**
   Use synthetic receipts or samples whose owners have explicitly authorized
   this use, with personal data removed where possible.
4. Store secrets **outside version control**: local `.env` (git-ignored) or
   shell environment only. `.env.example` contains placeholders only.
5. Represent secrets as `SecretStr`; never log them; load configuration via
   `load_settings()` so validation failures never echo values.
6. Tests use synthetic credentials only, are isolated from the real
   environment and `.env`, and block network access.
7. Before relying on a provider's terms (data use, rate limits, pricing),
   re-check the official documentation at that time; do not rely on memory.

## Alternatives considered

| Alternative | Why not chosen |
| --- | --- |
| Paid AI tier from the start | Violates the zero-budget constraint. |
| Cloud secret manager now | Requires cloud resources/billing; unnecessary for local development. Revisit in G7. |
| Commit encrypted secrets (e.g. sops) | Extra tooling and key management for a single developer; not needed yet. |
| Use real customer receipts for realism | Privacy and data-handling risk with free-tier providers; not authorized. |

## Rationale

Keeps cost at zero and keeps sensitive data away from services whose data-use
terms are less protective, while preserving a realistic engineering setup.

## Consequences

- Evaluation data must be synthetic or explicitly authorized, which limits
  realism and must be stated alongside any results.
- Free-tier rate limits may constrain evaluation throughput (G5).
- Credentials must be rotated via BotFather / Google AI Studio if ever exposed.

## Known limitations

- `.gitignore` and review prevent accidental commits but cannot prevent
  secrets being pasted elsewhere; no pre-commit secret scanner is installed yet.
- Free-tier terms can change; this ADR must be revisited before G2 and G7.
