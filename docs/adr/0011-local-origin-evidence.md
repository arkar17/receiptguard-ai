# ADR-0011 — Local origin evidence

Status: Proposed (G5.11) · Date: 2026-12-23

## Decision

1. **Separate evidence.** Extraction, visual review, classifier, provenance and
   payment verification are five separate fields in `IndependentEvidence`. No field
   combines them. The bot and the policies do not import the new checks, and a test
   enforces this. G5.10-v4 and extraction-v4 are unchanged.
2. **Provenance.** The official C2PA library verifies the untouched original bytes
   against a pinned trust list. `VERIFIED_AI_ORIGIN` needs a trusted signer, a valid
   signature, an intact content binding and an AI source type that the signer itself
   attests. Every other state leaves origin open.
3. **Classifier.** Detectra v3 runs on the CPU through ONNX Runtime. Only the raw
   logit and its position against the publisher's threshold are reported, always as
   experimental.
4. **Isolation.** Native code runs in a short-lived child process with a fixed
   argument list, a minimal environment, a time limit and an output limit. The macOS
   sandbox denies network access and file writes. The child tests the network block
   first and refuses to run without it.
5. **Artifacts.** Model and trust list are git-ignored, pinned by revision, size and
   SHA-256, and checked on every run. Only `tools/origin_artifacts.py --fetch`
   downloads them. The packages sit in the `origin` dependency group, outside the
   application's own dependencies.

## Consequences

- Any failure gives an unavailable result, never a guess.
- The checks need macOS. Linux deployment needs an equivalent sandbox first.
- There is no hard memory limit, because macOS does not offer a dependable one. Image
  size, tensor size and model are fixed or bounded. Measured peak is about 260 MB.
- The trust list must be reviewed and updated by hand.
