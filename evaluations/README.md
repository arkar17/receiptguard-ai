# ReceiptGuard AI — Evaluation Plan

> The first two runs yielded no recoverable field details. The owner later
> reported one diagnostic run with 13 of 14 fields matching. G5.3.2 is partial.
> Three dispatches are spent, including the provider failure. See the
> [recovery runbook](../docs/runbooks/G5.3.2-R1-continuation.md).

## G5.1-R1 development correction

The [current manifest](g5.1-r1.json) and [recipes](../tools/dataset.py) describe
24 original, programmatically drawn PNGs. Each is 1040 × 760 RGB with a
test-only warning rendered into both the header and footer. No customer data, credentials or provider responses are inputs. Provider names
and references are fictional. Clean means an unchanged control. No label
asserts payment, authenticity or fraud.

| Category | English | Myanmar | Mixed | Total |
| --- | ---: | ---: | ---: | ---: |
| Clean controls | 3 | 3 | 2 | 8 |
| Controlled edits | 3 | 3 | 2 | 8 |
| Degraded derivatives | 2 | 1 | 1 | 4 |
| Non-receipt documents | 2 | 2 | 0 | 4 |
| **Total** | **10** | **9** | **5** | **24** |

The [v1 manifest](g5.1.json) remains immutable. R1 revises 11 images in
five development families. Owner-reviewed provider names replace the labels
in f04 and f05. The f11 shopping-list text sits clear of the dividers.
The original recipe hard-coded 2032 without a documented date scenario.
A future date could trigger suspicion independent of the controlled edit.
All ten dated development receipts now use 2025, preserving month and day
across each family. f02 intentionally lacks a date. Both f07 rows intentionally
lack a transaction reference, so a correctly extracted absence can lead to
an inconclusive G4.0-v1 assessment. No wording or field was added to f07.

### Rebuild without network access

Use the repository root and the existing cached uv environment. The first
command checks the 14 development samples against the R1 SHA-256 values.
The second optionally materializes the same verified bytes once.

```sh
UV_OFFLINE=1 uv run --locked python -m tools.render_dataset
UV_OFFLINE=1 uv run --locked python -m tools.render_dataset --write
UV_OFFLINE=1 uv run --locked pytest tests/unit/test_dataset.py -q
```

The [renderer](../tools/render_dataset.py) creates
`evaluations/generated-g5.1-r1/<sample_id>.png` with exclusive creation.
An existing directory makes `--write` fail to prevent overwrites. The renderer
reuses the three unchanged f02 and f09 PNGs from `generated-g5.1/` when
that directory exists. A fresh checkout can reconstruct them from source.
No held-out images are rendered. The default check verifies the build in
memory. Use the [operator preflight](../docs/runbooks/G5.3.1-development-evaluation.md#offline-preparation)
for files already on disk. Keep PNGs local. Only this README and the two
specific synthetic manifests are allowlisted here.
Never force-add images, private labels or run artifacts. Do not replace the
pinned G2/G4 fixture or update hashes to bypass a mismatch.

### Rendering environment and licensing

Reference build on Apple silicon used macOS 26.7.3, Swift 6.4.4, Python
3.13.18 and Pillow 13.0.0. Pillow lacks RAQM here. A local
[Swift helper](../tools/shape.swift) uses Core Text to shape entire words.
Pillow places the grayscale masks, applies edits and encodes PNGs. The helper
checks visual reordering of ကေ (U+1000 followed by U+1031), checks every run's
PostScript name and rejects missing glyphs. Python pins both font files by
SHA-256 and rejects blank or clipped masks. No font downloads or substitutions.

- Myanmar uses the system Noto Sans Myanmar Regular face, indexed 6 in
  NotoSansMyanmar.ttc, version 17.0d1e2. Its embedded name records credit
  Google Inc. (2015) and specify SIL Open Font License 1.1.
- Latin, punctuation and ASCII numbers use the system ArialMT face in
  Supplemental/Arial.ttf, version 5.01.2x, Monotype (2006). Its embedded
  license permits display and printing subject to the supplying product's
  terms. Use a licensed system. Neither font is bundled or embedded.

Other OS, font, rasterizer or encoder versions may change pixels or bytes.
Unsupported hosts can inspect and validate the JSON. The generator refuses
unsupported platforms and the Core Text integration test skips outside macOS.
Review visual output with a fluent Myanmar reader before scoring. A technical
shaping check cannot establish wording, legibility or language accuracy.

### Annotation and split contract

`Dataset` validates an ordered versioned list against fixed design values
using the existing strict `ExtractedTransaction` and `DocumentType` schemas.
`sha256` binds the exact sample PNG. `original_sha256` binds its unedited
source, self for roots. `parent` names the clean sample for derivatives.
`missing_fields` enumerates absent transaction properties. Non-receipts have
a null transaction and all properties absent. Dates use ISO text and references
remain strings. One family omits the date, another omits the reference.
No sender, recipient, fee or time is supplied.

`original_amount_text` records the visible number, `original_currency_text`
the unit and `amount_line` the ordered full span. Preserve both candidate
boundaries for [G5-E01](#g5-e01). Decimal strings preserve scale independently
of MMK normalization. Myanmar examples include Myanmar and Arabic digits,
ကျပ် and Unicode field labels. Mixed examples use both languages.

Each edited image starts with its control. Four amount patches add 400 and
four reference patches replace the last digit. A visible tinted patch and
type change mark the edit. Ground truth follows the displayed edit. Compare
with the parent to recover the previous value. Degraded images reduce the
body to 312 × 180, enlarge and blur it, retaining source labels and legible
warnings. Human readability is ungraded. Non-receipts are lists and lesson
notes. All provenance values are `programmatic`.

| Split | Families | Images | Layout |
| --- | --- | ---: | --- |
| Development | f01, f02, f04, f05, f07, f09, f11 | 14 | Horizontal rows |
| Held-out | f03, f06, f08, f10, f12 | 10 | Stacked cards |

Splits precede model testing. A root, its transaction and every derivative
remain together. The earlier pinned PNG is outside both partitions. The
manifest is visible to developers, so withholding requires process discipline.
Never tune prompts, examples or rules on held-out inputs or outcomes. Shared
warnings, obvious patches and the layout difference between splits may bias
results. These small, correlated examples cannot establish field performance.

### Future categories and measurement plan

Reserve **ai_generated_synthetic** for images genuinely generated by a model
(zero here). Require documented provenance and separate authorization.
Detecting a known local edit tests manipulation indicators. Identifying
generative origin requires independent positive and negative provenance labels.
An AI-assisted assessment does not change an input's provenance.

For any separately approved evaluation, freeze versions and report counts and
denominators by split, language, layout, quality and source family. Report
English, Myanmar and mixed results separately. Use no fake-provider scores.

- Compare receipt versus other-document classification with a confusion
  matrix. Count unknown labels and wrong classifications separately.
- For present fields compare exact Unicode strings, leading zeros and dates.
  Report both monetary span conventions, Decimal equality, decimal scale and
  normalized currency separately. Report all-critical-fields-correct per
  document. Count omissions and unexpected values on expected absences
  separately, including fabricated transactions on non-receipts.
- For controlled edits, count suspicious edited cases as TP, suspicious
  clean controls as FP, missed decisive edits as FN and unflagged decisive
  controls as TN. Report precision TP/(TP+FP), recall TP/(TP+FN), false
  positive rate FP/(FP+TN) and false negative rate FN/(TP+FN). Mark zero
  denominators undefined. Review indicator relevance to the changed field.
  Track degraded and unrelated documents separately.
- Report failures and coverage over all attempted samples. Separate invalid
  or failed processing from valid inconclusive results. Report abstentions
  by class, decisive coverage and flagged edits over **all** edits alongside
  decisive-only rates. Keep unreadability distinct from absent ground truth.

## Longer-term proposal (~100 samples, outside G5.1)

| Partition | Approx. size | Purpose |
| --- | --- | --- |
| Development | ~60 | Iterate on prompts, schemas, normalisation and assessment rules. |
| Held-out | ~40 | Final measurement only. Not inspected or used for tuning. |

Both partitions should cover: English, Burmese and mixed-language receipts;
several original fictional provider layouts,
images and PDFs; varying quality; unmodified receipts; deliberately manipulated
or fabricated receipts; non-receipt images; and receipts containing
prompt-injection text.

## Data policy

- **Only synthetic samples or samples whose owners have explicitly authorized
  this use.** No real customer financial documents.
- Remove or replace personal data (names, phone/account numbers) where possible.
- Manipulated examples are created only to test detection, kept locally, and
  never distributed or used to deceive anyone.
- No partnership with any payment provider is implied by using their layouts.
- Samples are not sent to free-tier AI services unless they comply with ADR-0003.

## Ground truth

For each sample, recorded **before** running any model:
- Document class (receipt / non-receipt / unsupported).
- Expected assessment: whether it was manipulated/fabricated and how.
- Critical fields (to be defined in G1.2), with original Burmese text and
  normalised values; fields unreadable to a human are labelled as such.
- Language, provider layout, format, quality notes, and partition.

Labels are produced independently of model output and reviewed by a second
pass where possible.

## Dataset separation and leakage risks

- Partition assignment is fixed before experimentation and stored with the labels.
- Near-duplicates (same template/same transaction) are kept in the same partition.
- Held-out samples must not appear in prompts, few-shot examples or debugging sessions.
- Prompt or rule changes made after viewing held-out results invalidate that run.
- Provider-side retention could in principle expose samples; another reason to use synthetic data.

## Planned metrics

See the provisional targets in
[requirements-baseline.md §12](../docs/requirements/requirements-baseline.md#12-provisional-acceptance-targets):
classification accuracy, amount extraction accuracy, Burmese/English
critical-field accuracy, manipulation flagging recall, schema validity rate,
false positive rate on genuine receipts, inconclusive rate on readable
receipts, latency percentiles and estimated cost per receipt — reported
separately per partition, language and provider.

## G2.2-R1 pinned development sample

The [fixture](../tests/fixtures/gemini_test_only.png) and G2.1-R ground truth
are unchanged. The owner reported PROVIDER_UNAVAILABLE first and
SAMPLE_FIELDS_DIFFER second. No field-level result can be reconstructed.

[Comparison code](../app/synthetic_comparison.py) keeps the original exact
decision separate. The diagnostic checklist counts 14 fields, including five
expected absences. Absent transaction objects supply six missing expected
transaction fields. The original datetime transcription, observations and
limitations have no ground-truth checks. Unsupported populated fields flag
possible inventions for review. Exact references preserve leading zeros.
Diagnostic language order is irrelevant. Amount equality uses Decimal.
Scale and the two visible text transcriptions are separate. A 14-field
match can still fail the strict amount string test. A strict pass can still
contain invented optional fields.

Proposed only, pending owner approval: score layout separately from the TEST
disclaimer, evaluate readability independently and track semantic money,
transcription and unsupported values separately. This could avoid penalizing
equivalent amounts but must preserve reference and unsupported-field scrutiny.
Per-field agreement differs from satisfying all requirements for a document.
Neither establishes dataset accuracy or broader model performance. This
development fixture must stay outside held-out evaluation.

## G5-E01

**Amount transcription boundaries · OPEN · Deferred to G5**

[Owner-reported G2.2-R2 evidence](../docs/reports/G2.2-R2-live-experiment-report.md)
shows `1,250.00 MMK` in `original_amount_text` where G2.1-R requires
`1,250.00`. The normalized amount, currency and decimal scale were correct.
The original strict failure stands. The scope of the visible text span
remains a separate evaluation question.

**Decision needed.** Should the field capture the numeric span alone,
preserving separators and decimal places, or the complete amount and
currency span? Numeric-only labels keep the currency field distinct.
Full-span labels preserve layout but may duplicate the currency text.

**G5 work and closure evidence**

- Define both labeling conventions before evaluation. Include currency
  prefixes, suffixes, spacing, symbols and different grouping formats.
- Compare the unchanged baseline with a versioned prompt clarification
  across English, Burmese, Myanmar numerals, mixed-language receipts,
  screenshots and PDFs. Keep this development fixture outside the holdout.
- Report exact transcription separately from Decimal value, scale and
  normalized currency. Measure missing and unsupported or hallucinated
  values. Retain strict financial validation and leading zeros in references.
- Record representative results by language and format, review errors,
  obtain a decision on the field boundary and version any prompt or
  ground-truth changes. Preserve earlier outcomes and baseline labels.

ငွေကြေးအမည်ကို ငွေပမာဏစာသားထဲ ထည့်သင့်မသင့် G5 တွင် နမူနာမျိုးစုံဖြင့်
စစ်ဆေးမည်။ မူလသတ်မှတ်ချက်နှင့် ယခင်ရလဒ်များကို မပြောင်းလဲပါ။

**G5.4 update (still OPEN).** `extraction-v2` separates the number-only
`original_amount_text` from the new full-span `original_amount_line`.
G5.4 scoring grades them separately and classifies currency-boundary
transcriptions. A boundary difference is never treated as editing evidence.
Closure still needs an owner decision on the boundary and the separately
authorized [post-improvement run](../docs/runbooks/G5.4-post-improvement-evaluation.md).
G5.1-R1 labels and baseline results are unchanged.

## G4.0-v1 review plan

The [assessment policy](../docs/architecture/data-contracts.md#assessment-policy)
has deterministic tests and one owner-reported completed synthetic live workflow. Before using it with customers, evaluate
the minimum transaction fields, severity threshold, conflicts and omitted lists
on authorized labeled examples. Separate provider errors from abstentions.
Report coverage, abstention rates, false alerts and missed concerns by language,
layout and readability. Review whether provider severity labels are consistent.
Record latency and cost separately. No decision establishes settlement.
G5-E01 remains open and PDF evaluation awaits G3-SEC-01 clearance.

## G4.2 transport evaluation boundary

Offline tests establish admission, byte preservation from the mock stream and
safe response projection. They cannot measure Telegram transformations, real
network latency, extraction accuracy or settlement. Future approved evaluation
should compare paired photo and document submissions for quality, metadata,
Burmese fields and reference preservation. Check duplicate handling, busy rates
and misleading replies separately. G5-E01 and G3-SEC-01 remain open.

## G5.2 scoring contract

[Metrics](../tools/metrics.py) score structured validated outcomes using
the [G5.1-R1 manifest](g5.1-r1.json). The [restricted runner](../tools/development_eval.py)
prepares G5.3.2 only. See the [owner checklist and operator runbook](../docs/runbooks/G5.3.1-development-evaluation.md).
The initial live start is disabled. The [continuation](../tools/continue_eval.py)
recomputes summaries from disjoint rows. Cancelled rows are separate failures
with an attempt only if dispatch began. No automatic restart is permitted.

### Fields and uncertainty

- Document type requires exact classification. Language requires set equality.
  Mixed means ENGLISH and BURMESE together. Clear images provisionally target
  READABLE. Degraded readability is ungraded pending human review. All reported
  quality categories remain countable, including UNKNOWN and UNREADABLE.
- Decimal equality measures normalized money independently of scale.
  Original Unicode transaction strings compare exactly. Compare the provider's
  original amount against both the numeric string and the ordered full span.
  Neither diagnostic changes [G5-E01](#g5-e01). Currency code, currency text,
  date, reference and leading-zero count have separate comparisons.
- For validated rows the field denominator is match + mismatch + missing.
  Absent on both sides has no accuracy credit. Missing rate uses expected
  populated transaction slots. Unexpected rate uses expected absent slots,
  including all transaction properties on non-receipts. Derived diagnostics
  never inflate these slot totals. No field credit is inferred from failures.
- Coverage is validated assessments / processed samples. Abstention rate
  is INCONCLUSIVE / validated assessments. Decisive coverage is decisive
  eligible results / all processed eligible samples. Report the planned 14
  and processed count together. Unprocessed rows are outside these fractions.
  Keep input, provider, invalid response and internal failures separate.
  UNREADABLE is a provider quality claim and can overlap an abstention.

### G4.0-v1 mapping

| Eligible category | SUSPICIOUS | NO_OBVIOUS_ANOMALIES | INCONCLUSIVE |
| --- | --- | --- | --- |
| Controlled modification | TP | FN | Abstention |
| Clean control | FP | TN | Abstention |

Only decisive eligible rows enter the confusion matrix. Low-quality images
and non-receipts still contribute to extraction, quality and outcome reporting.
An omitted reference can cause a policy abstention even with correct extraction.
The controlled-edit label describes a known programmatic change. There is no
ground truth for actual fraud, settlement or generative origin.

| Rate | Numerator | Denominator |
| --- | --- | --- |
| Precision | TP | TP + FP |
| Recall | TP | TP + FN |
| Specificity | TN | TN + FP |
| F1 | 2 × TP | 2 × TP + FP + FN |
| Accuracy | TP + TN | TP + TN + FP + FN |
| False positive rate | FP | FP + TN |
| False negative rate | FN | FN + TP |
| All edits flagged | TP | All processed modified samples including failures and abstentions |

### Output interpretation

JSON and Markdown include versions, elapsed milliseconds, per-row comparisons,
category counts, totals and language groups. Each rate has the observed
numerator and denominator. A zero denominator yields JSON null and Markdown
undefined. On a partial run a group can be empty. Mock output is labeled
`MOCK - NOT AI PERFORMANCE`. No mock scores are published as model results.

Counts of local dispatch attempts do not prove successful remote processing.
Optional, bounded integer prompt, candidate and total token counters are
summed independently on successful rows. Each has a reporting count.
An unavailable sum is null. Total tokens may include other usage. Cost is
unknown. Reports retain evidence source and category, plus observation
severity when provided. G4.0-v1 supplies source assignments for metadata,
AI extraction, AI visual observations and the deterministic decision rule.
Provider prose, excerpts, raw transaction values and confidence estimates
are excluded. These fields support review without scoring explanation quality.

## G5-E02

**Explainable Receipt Assessment — OPEN · planned for G5.4**

The final Telegram response must explain the assessment in English and Myanmar.
State suspicious, no suspicious indicators detected, or inconclusive. Show
the relevant available evidence and extracted transaction information with
clear attribution. Distinguish AI observations from application rules. Where
evidence is missing, explain the limitation without inventing a reason.
Explain limits on identifying AI generation or manipulation and recommend
independent bank or wallet confirmation. Never imply settlement or authenticity,
or present unsupported numerical confidence.

Close only after bilingual review and tests of all three outcomes, missing
fields, uncertain evidence and safe user-facing language. This gate registers
the issue only. Telegram behavior and G4.0-v1 are unchanged.

**G5.4 update (implemented, pending bilingual human review).** Assessment
replies now show a bilingual verdict, reason, AI observations separated from
rule checks, extracted details, a next step and the unverified-payment notice.
See the [G5.4 report](../docs/reports/G5.4-completion-report.md), section 5.

## G5-E03

**Future-date confounding — OPEN · independent review before final evaluation**

The v1 date recipe may introduce an unrelated reason for suspicion in held-out
receipts. R1 preserves all ten held-out annotations and image hashes. After
prompts and rules are frozen, an independent reviewer must determine whether
dates introduce an unintended signal, document any intentional scenarios
and record a disposition before final scoring. Version and approve any
required correction separately. Keep findings out of development tuning.

## G5.5 and G5.6 notes

**G5.4-DEV-1 (G5.5): execution PASS, detection readiness FAIL.** See the
[review](../docs/reports/G5.5-evaluation-review.md). The reports and ledger
are preserved unchanged and pinned in `tools/preserved_artifacts.py`.

**G5.6-TGT-1 (prepared, not authorized).** Six development samples, with
extraction-v3, decision policy G5.6-v3 and the `extended-40s` timeout. The
ledger goes in `evaluations/g5.6-targeted-dev/`. Acceptance criteria are
fixed in `tools/metrics_v3.py`. See the
[runbook](../docs/runbooks/G5.6-targeted-evaluation.md). Held-out samples
remain reserved, and G5-E03 still applies.

**G5.6-TGT-1 (G5.7): execution PASS, targeted FAIL. The run is closed.** See
the [review](../docs/reports/G5.7-targeted-evaluation-review.md). Its 14
artifacts are pinned in `tools/preserved_artifacts.py` (`G56_TGT_1`), and
the runner refuses live mode while they exist.

**G5.8 demonstration ledger.** Only the restricted Telegram demonstration
writes to `evaluations/g5.8-telegram-demo/`. It records one reservation and
one value-free outcome label per pinned sample. This is not an evaluation
and is never scored.

