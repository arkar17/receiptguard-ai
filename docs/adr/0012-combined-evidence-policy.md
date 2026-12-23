# ADR-0012 — Combined evidence policy

Status: Proposed (G5.12) · Date: 2026-12-23

## Decision

1. **G5.12-v5 sits on top of G5.10-v4.** The receipt review runs unchanged. The new
   policy adds the provenance result and picks one headline. Earlier policies and
   runners are not modified. `G5.12-v5` is not an option of the older service.
2. **Order of rules.** Verified full AI generation, then suspicious receipt, then
   verified AI involvement, then review unavailable, inconclusive, or no visible
   irregularities. Provenance can add a finding. It can never reassure.
3. **Original bytes first.** Provenance runs on the exact received bytes before any
   preparation. Its result is bound to their SHA-256. The provider never receives it.
4. **Independent failures.** A provider failure keeps a verified finding. A provenance
   failure is shown as unavailable, not as "no evidence".
5. **No classifier.** The combined contract has a fixed `DISABLED` marker and no score
   field. Product code does not import the classifier, and a test enforces this.
6. **No green result.** "No visible irregularities found" is neutral (⚪), because image
   origin is not established. No authenticity or verified-payment value exists.
7. **Dependency.** `c2pa-python` moves to the application dependencies. ONNX Runtime and
   NumPy stay in the research group described in ADR-0011.

## Consequences

- Verified editing never says which part of the receipt changed.
- An AI-made image without a valid credential still gets "Image origin: Unknown".
- Without the trust list or the macOS sandbox, provenance is shown as unavailable.
