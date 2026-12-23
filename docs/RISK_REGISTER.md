# ReceiptGuard AI — Risk and limitation register

Last updated: 2026-12-23 (G5.10). This register adds detail to the summary in
[PROJECT_PROGRESS](PROJECT_PROGRESS.md#known-risks). Status is one of: Open,
Mitigated (reduced but not removed) or Accepted (owner decision).

## Detection and assessment

| ID | Risk or limitation | Evidence | Mitigation | Status |
| --- | --- | --- | --- | --- |
| D-01 | AI misses edited receipts | G5.4-DEV-1 flagged 0 of 5 modified samples. f05-modified was a decisive false negative | G5.6-v3 abstains unless the evidence is complete. Never claim the receipt is genuine. The bank or wallet check stays mandatory | Open |
| D-02 | The absence of AI observations is read as authenticity | f05-modified under G5.4-v2 | G5.6-v3 checks image quality and requires the provider, a date and a checkable amount before "no indicators observed" | Mitigated |
| D-03 | Conservative gates raise the inconclusive rate | Design trade-off | Measured in G5.6-TGT-1. Inconclusive replies tell the user what to do next | Accepted |
| D-04 | Detection readiness unproven | 14-sample development run, no held-out result | Targeted run states NOT ESTABLISHED. Held-out run needs G5-E03 and owner authorization | Open |
| D-05 | Programmatic edits are not representative of real fraud | G5.1 design | Report provenance with every result. Expand the dataset only after review | Open |
| D-06 | Thresholds tuned to the development set | Small samples | Thresholds not lowered in G5.6. LOW edit artifacts stay weak indicators. Held-out kept separate | Mitigated |

## Local image quality screen (G5.6)

| ID | Risk or limitation | Mitigation | Status |
| --- | --- | --- | --- |
| L-01 | **False positives**: shallow depth of field, intentional design blur, upscaled screenshots or textured backgrounds can mark sharp receipts SOFT | The screen can only abstain, never suspect. Its wording says "not evidence of editing". The SOFT threshold needs 20% of text tiles soft, not a single region | Accepted |
| L-02 | **False negatives**: a sharp forgery, or blur under 20% of text tiles, passes as ADEQUATE | ADEQUATE only permits, never asserts, "no indicators". The other gates still apply | Accepted |
| L-03 | Thresholds set from the method and checked on development images only | Held-out images not inspected. Clean images stayed ADEQUATE at JPEG quality 40 and 50% downscaling, but those are synthetic checks only | Open |
| L-04 | Not a forensic tool: no AI-generation, splicing or metadata analysis | Never presented as such. No new dependencies | Accepted |
| L-05 | Very large images | Tile sampling capped at 600 tiles. Pillow decode bounds come from the earlier preparation step | Mitigated |
| L-06 | Images with little text are NOT_ASSESSED, giving inconclusive | Deliberate: no basis to rely on absence | Accepted |

## Provider reliability

| ID | Risk or limitation | Evidence | Mitigation | Status |
| --- | --- | --- | --- | --- |
| P-01 | Free-tier unavailability | 4 PROVIDER_UNAVAILABLE in G5.4-DEV-1, cause unknown | Diagnostics now record HTTP status and transport class. No retries or fallback. Shown as "Service unavailable", never as an assessment | Open |
| P-02 | Timeouts at 20 s | 2 timeouts. Validated latency reached 16.3 s | Optional `extended-40s` policy (allowlisted) for the targeted run only. Bot and default stay `standard-20s` | Open |
| P-03 | Myanmar contract rejections | 2 `<root>:value_error` | Specific codes, extraction-v3 cross-field rules and regression tests. Validation not weakened | Mitigated |
| P-04 | Cost and attribution unknown | Free-tier dashboard only | Budgets are dispatch counts. Report tokens. Obtain new authorization before each run | Open |

## Explanation and user experience

| ID | Risk or limitation | Mitigation | Status |
| --- | --- | --- | --- |
| U-01 | Myanmar wording not reviewed by a native speaker | Offline previews and checklist ([runbook](runbooks/G5.6-telegram-preview.md)) | Open |
| U-02 | Users read "no indicators observed" as approval | Header says "observed". Every reply says the payment is unverified and that the result is not proof | Mitigated |
| U-03 | Previews mistaken for live output | Bilingual banner in previews only. A test checks bot replies never carry it | Mitigated |

## G5.7 findings

| ID | Risk or limitation | Evidence | Mitigation | Status |
| --- | --- | --- | --- | --- |
| D-07 | Myanmar receipts classified as other documents | G5.7: f05-clean and f04-low_quality, causing E1 and E2 to fail | Abstains safely (inconclusive). Needs classification work before any pilot | Open |
| D-08 | Material details missing (provider name, reference) | G5.7: f04-clean, f07-modified | G5.6-v3 abstains. Extraction completeness work needed | Open |

## G5.9 findings

| ID | Risk or limitation | Evidence | Mitigation | Status |
| --- | --- | --- | --- | --- |
| E-01 | AI swaps day and month in numeric dates | G5.9-R3: a DD/MM/YYYY date was read as MM/DD/YYYY | `date-check-v1` withholds ambiguous, conflicting or invalid dates and shows the printed text. Tested offline only | Mitigated |
| E-02 | Provider date conventions not established | One owner-confirmed sample | None configured, so numeric dates with both parts ≤ 12 stay uncertain. Needs independent evidence per provider | Open |
| E-03 | Check depends on the AI transcription of the printed text | The local rule never reads the image | A misread printed date can still agree with a wrong normalized date. Payment check stays mandatory | Open |
| E-04 | Unsupported printed forms, such as Myanmar month names | Parser scope | Date is shown as not confirmed, never as confirmed | Accepted |
| E-05 | An uncertain date did not block "no suspicious indicators observed" | G5.6-v3 accepts printed date text alone | G5.10-v4 abstains (`DATE_UNCERTAIN`) and never suspects on date alone. Used by the general path and G5.10. G5.6-v3 is unchanged for history | Mitigated |
| E-06 | Minus sign read as proof of payment | Printed amount can be negative | Sign kept as text only, with an explicit note. No direction derived | Mitigated |
| E-07 | One genuine receipt is not a representative sample | G5.9-R3 | No accuracy, authenticity or AI-image detection claim | Open |

## G5.10 findings

| ID | Risk or limitation | Evidence | Mitigation | Status |
| --- | --- | --- | --- | --- |
| F-01 | No AI-origin detector exists | Extraction and policy report visible inconsistencies only | Origin is reported as NOT ASSESSED. A suspicious verdict is never described as proof of AI origin | Open |
| F-02 | The model may report the TEST watermark as an editing mark and cause a red verdict | Policy reads structured labels, not prose | Verdict preserved. Offline review shows each observation for an owner check. Not counted as detection | Open |
| F-03 | Origin metadata could reveal the answer to the model | The approved PNG embeds a C2PA block naming its generator | Block removed in memory. Pixels unchanged. Both hashes pinned | Mitigated |
| F-04 | Embedded provenance is not used as product evidence | C2PA is easily stripped, and its absence proves nothing | Possible future local check. Needs an owner decision | Open |
| F-05 | One generated sample cannot measure accuracy | Single fictional image with prominent markings | Descriptive reporting only | Open |
| F-06 | Month names in Myanmar script stay UNCONFIRMED and do not block a green verdict | Parser scope (E-04) | Labelled as not confirmed in the report | Accepted |

## G5.11 findings

F-01 and F-04 have an offline implementation. G5.12 connects provenance (F-04). F-01 stays open.

| ID | Risk or limitation | Evidence | Mitigation | Status |
| --- | --- | --- | --- | --- |
| H-01 | Classifier misses AI-generated receipts | Missed 1 of 1 known AI image at the publisher's threshold | Experimental only. Not connected to the bot or verdict | Open |
| H-02 | Most AI images arrive without a credential | Screenshots and chat apps usually remove it | Absence is always reported as inconclusive | Open |
| H-03 | ONNX Runtime sends telemetry by default | Found during G5.11. Two early runs on synthetic data had it enabled | Off switch, blocked network and a child that refuses to run otherwise. Never import it directly | Mitigated |
| H-04 | Trust list becomes outdated | Pinned to one commit | Manual review and update of the pin | Open |
| H-05 | Isolation depends on the macOS sandbox | `sandbox-exec` | Checks are unavailable elsewhere. Linux needs its own sandbox before deployment | Open |
| H-06 | Rights in the classifier's training images unknown | Publisher states MIT for weights only | Legal review before commercial use | Open |
| H-07 | Pillow 13.0.0 advisory GHSA-rr9w-vmjp-9cg9 | ImageMath, no fixed version | Feature not used. Update when fixed | Accepted |

## G5.12 findings

| ID | Risk or limitation | Evidence | Mitigation | Status |
| --- | --- | --- | --- | --- |
| J-01 | Audience reads the demo as general AI-image detection | One prepared image with an intact credential | Runbook states the limit first and lists phrases to avoid. Second image shows "Unknown" | Open |
| J-02 | "AI-generated" read as "fraud" or "not paid" | The finding leads the report in red | Report says the finding is about the image, not the payment | Mitigated |
| J-03 | Telegram photo mode removes the credential | Photos are re-encoded | Demo accepts documents only. General path reports Unknown | Mitigated |
| J-04 | Provider failure hides verified evidence | Shared pipeline | Separate states. Provenance is saved before the request | Mitigated |
| J-05 | Redacted real receipt is sent to Gemini again | G5.12-DEMO-1, repeated in DEMO-2 | One request, existing approval and privacy hold checked, separate launch authorization | Open |
| J-06 | Signer certificate expires 23 April 2027 | G5.10 PNG credential | Run the readiness check before any demo | Open |

## Restricted demonstration (G5.8)

| ID | Risk or limitation | Mitigation | Status |
| --- | --- | --- | --- |
| M-01 | Audience reads a demonstration as proof of accuracy | Script states there is no accuracy figure, prepares a response for every outcome, and every reply says the payment is unverified | Mitigated |
| M-02 | Presenter substitutes or explains away results | No expected results exist in code. Script forbids re-sending and predicting. Offline previews are labelled fictional | Mitigated |
| M-03 | Customer or personal data sent during the demonstration | Only three pinned hashes are admitted. Refusal demo uses a non-personal photo. A rejected photo still passes through Telegram | Mitigated |
| M-04 | Service unavailable during the demonstration | Honest "Service unavailable" reply, no retry. Script covers it | Accepted |
| M-05 | Repeated sessions spend more free-tier requests | Persistent ledger: each sample at most once. Each session needs new authorization | Mitigated |

## Security and data (unchanged by G5.6 and G5.8)

| ID | Risk or limitation | Status |
| --- | --- | --- |
| S-01 | R-04: token-bearing URLs in logs | Open, recheck before live use |
| S-02 | R-08: frozen settings bypassable by misuse | Open |
| S-03 | G3-SEC-01: PDF processing deferred | Deferred |
| S-04 | G5-E03: held-out date confounding | Open, review before final evaluation |
| S-05 | Free-tier data terms: synthetic or authorized data only | Accepted (ADR-0003) |
