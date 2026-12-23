# ADR-0010 — Uncertain dates and origin metadata

Status: Proposed (G5.10) · Date: 2026-12-23

## Decision

1. **Policy G5.10-v4.** All G5.6-v3 rules apply first. A "no obvious anomalies"
   result becomes INCONCLUSIVE (`DATE_UNCERTAIN`) if the date check is AMBIGUOUS,
   CONFLICT or INVALID. The gate can only abstain. UNCONFIRMED dates keep the v3
   result. The general offline path uses v4. Earlier policies and runners are unchanged.
2. **Origin metadata.** The approved G5.10 PNG embeds a C2PA block (`caBX`) that
   names its generator. The owner chose to remove that chunk in memory before the
   provider call. The file, compressed pixels and visible markings are unchanged.
   Admission checks the original SHA-256. The provider boundary checks a second
   pinned SHA-256.
3. **Image bound.** The approved file exceeds the 1 MiB request bound, even without
   the chunk. An allowlisted 2 MiB bound is available to this session only. The
   default stays 1 MiB.
4. **Ground truth.** Expected values and origin live only in `tools/g510_review.py`.
   A test checks that `app/` does not contain them.

## Consequences

- Numeric dates with both parts ≤ 12 lead to an inconclusive verdict until a
  provider convention is independently established.
- The model input is not byte-identical to the approved file. Reports must say so.
- Nothing here detects AI origin.
