# G3-SEC-01 — PDF rendering dependency security blocker

**Open · G3.3 deferred by owner · 2026-12-21**

PDF receipts remain a requirement under FR-02, FR-03, FR-04 and FR-11.
The project has no authorized PDF parser or renderer. Preparation rejects
recognized PDF uploads with PDF_UNAVAILABLE after preliminary validation.

## Evidence from the G3.3 dependency review

- The reviewed [pypdfium2 5.15.2 release](https://pypi.org/project/pypdfium2/5.15.2/)
  included a macOS arm64 wheel. The earlier review checked its SHA-256 against
  PyPI and read the archive's version metadata in memory. It reported PDFium
  **159.0.8149.0**. The [release history](https://pypdfium2.readthedocs.io/en/stable/changelog.html)
  also documents the move to build 8149. The wheel was never installed or executed.
- [CVE-2026-153142](https://www.cve.org/CVERecord?id=2026-153142), published
  December 15, 2026, identifies a high-severity PDFium buffer overflow in
  Google Chrome before 159.0.8154.107. See the [Chrome release notice](https://chromereleases.googleblog.com/2026/12/stable-channel-update-for-desktop_0515809033.html).
- The [upstream M159 fix](https://pdfium.googlesource.com/pdfium/+/0e1e2a6f7b72d979f6771d922c61c3c52323632a)
  references issue 591529584. The earlier review found that reference in
  branch 8154 and no matching reference in the 500 entries reviewed at
  [branch 8149](https://pdfium.googlesource.com/pdfium/+log/6688c576fd851f4159c6fae39396da50939de110).
  The reviewed wheel predates the fix. No evidence of an equivalent backport
  was established. A clean Python advisory listing cannot resolve native exposure.

**Unverified** — The advisory concerns Chrome. Standalone wheel exploitability,
reachability in a receipt workflow and binary equivalence to upstream source
were not demonstrated. No exploit was attempted.

## Alternatives and owner decision

[pypdf](https://pypdf.readthedocs.io/en/stable/) lacks page rasterization.
[pdf2image](https://pdf2image.readthedocs.io/en/latest/installation.html)
requires external Poppler tools and a separate native dependency review.
[PyMuPDF](https://pypi.org/project/pymupdf/#licensing) offers AGPL or commercial
terms. The owner authorized neither licensing route.

The owner declined the risk, the reviewed distribution, custom builds,
unofficial binaries and verification bypasses. No PDF dependency may be
installed or run under this decision. No change to the PDF requirement.

## Reconsideration

1. Identify an official maintained release. Verify artifact hashes, exact native
   builds and fix inclusion or an equivalent documented backport for intended
   macOS arm64 and Linux targets. Recheck current wrapper and native advisories.
2. Review licensing, bundled notices, redistribution, Python compatibility,
   concurrency restrictions and resource controls. Record the evidence and
   obtain owner authorization before resuming G3.3.
3. Before enabling PDF preparation, separately verify encryption rejection,
   page count, geometry, cumulative rendering budgets, no active actions,
   cleanup, derivative provenance and offline tests. Customer ingestion still
   requires isolation, deadlines, resource enforcement and privacy review.
