# ADR-0009 — Conservative assessment, local quality screen and timeout policies

Status: Proposed (G5.6) · Date: 2026-12-22

## Context

G5.4-DEV-1 reported a modified receipt as "no obvious anomalies". The model
had made no observations and had left the provider name out. Two Myanmar
responses failed the contract with a generic root error. Six requests failed
at the service level, and the rows lacked HTTP status.

## Decision

1. **Decision policy G5.6-v3.** The rules of G5.4-v2 apply first. A
   "no obvious anomalies" result is then kept only if both conditions hold:
   - the local quality screen returned ADEQUATE; and
   - the provider name, a date or printed date text, and a checkable amount
     are all present.

   Otherwise the result is INCONCLUSIVE, with `LOCAL_QUALITY_INSUFFICIENT` or
   `MATERIAL_FIELDS_MISSING`. No gate can produce SUSPICIOUS, and no threshold
   is lowered. G4.0-v1 stays the default and G5.4-v2 is unchanged. The
   offline bot path uses G5.6-v3.
2. **Local quality screen.** The screen uses Pillow only. It computes the
   Laplacian re-blur loss on 64 px tiles that contain text-like contrast,
   using at most 600 tiles. It returns ADEQUATE, SOFT, LOW_RESOLUTION or
   NOT_ASSESSED. It runs in the executor before the provider call and is
   presented only as quality evidence, never as evidence of editing or AI
   generation.
3. **extraction-v3.** extraction-v3 is the v2 prompt and schema verbatim, plus
   the explicit cross-field consistency rules that the contract already
   enforced. extraction-v1 and extraction-v2 stay pinned by digest.
4. **Specific validation codes.** Each custom constraint raises
   `PydanticCustomError` with a stable, value-free code. Messages never include
   values.
5. **Timeout policies.** Timeouts come from an allowlist: `standard-20s` (the
   default, used by the bot) and `extended-40s` (offered for separately
   authorized evaluations). Unlisted timeouts are refused before any transport
   is built. There are still no retries and no fallback model.

## Consequences

- There will be more inconclusive replies. This is acceptable, because false
  reassurance is the costlier error for merchants.
- The local screen has documented false-positive and false-negative modes
  (RISK_REGISTER L-01 to L-06). Its thresholds have been checked only on
  development images.
- Historical runs remain reproducible: every policy version is recorded in
  each result and report.
