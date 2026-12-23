# ADR-0008 — Versioned extraction and decision policies

**Status:** Proposed (G5.4) · **Date:** 2026-12-22

## Context

The partial G5.3.2 development baseline used `extraction-v1` and decision policy
`G4.0-v1`. It showed three problems: a Myanmar response rejected as
`INVALID_PROVIDER_OUTPUT` with no usable diagnosis, an ambiguous amount text
boundary (G5-E01), and abstentions on clean controls caused by informational
observations that the policy could not tell apart from weak suspicion. Changing
the prompt, schema or rules in place would make the baseline irreproducible.

## Decision

1. **Every material change gets a new version.** `extraction-v1` and `G4.0-v1`
   stay byte-identical and remain the defaults of existing compositions. Tests
   pin the SHA-256 of the v1 prompt and of the v1 projected schema, key order
   included. `extraction-v2` and `G5.4-v2` are selected explicitly.
2. **Additive, optional contract fields.** `original_amount_line` (full printed
   amount span) and `AIObservation.indicator` are optional. The v1 projection
   removes them, so v1 requests and v1 parsing are unchanged. Strict validation
   is not weakened: amounts must still be ASCII fixed-point strings, currency
   codes three ASCII letters, dates ISO.
3. **Decisions use structured fields only.** `G5.4-v2` reads the document type,
   quality, required fields, limitations, page, category, severity, indicator
   and a deterministic amount check. It never reads provider prose, file names,
   dataset labels or provider names.
4. **Suspicion, missing information and formatting are separated.** Clear edit
   or contradiction evidence (MEDIUM/HIGH, `EDIT_ARTIFACT` or `CONTENT_CONFLICT`,
   or untyped inconsistency as in v1) is reviewable even if details are missing,
   but never on an unreadable image. Weak or untyped evidence still abstains.
   Benign, typed notes (formatting, missing optional field, other note,
   informational image quality) no longer force abstention.
5. **The amount check cannot create suspicion.** A currency-boundary or scale
   difference is recorded as harmless. A value conflict between printed and
   normalized amount blocks a decisive outcome (`EXTRACTION_CONFLICT`) but is
   labelled "not evidence of editing".
6. **Diagnostics are value-free.** Rejected output is described only by a fixed
   envelope reason, an allowlisted finish reason, a stage and at most eight
   (declared field path, error kind) pairs.
7. **Telegram shows controlled text only.** Verdict, reasons, evidence labels,
   next steps and limits come from fixed bilingual tables keyed by enums.
   Extracted values are bounded, stripped of control and bidirectional
   characters, HTML-escaped and wrapped in `<code>`.

## Consequences

- Baseline results remain reproducible, and v1/v2 can be compared on the same
  development images under separate authorization.
- `G5.4-v2` can turn abstentions into decisive outcomes, including false
  negatives, if the provider types a real edit as harmless. Only the
  post-improvement evaluation can measure this. No accuracy claim is made.
- The general offline Telegram path uses `G5.4-v2`. The pinned G4.3.2 trial,
  the G5.3.x runners and existing experiments keep `G4.0-v1` and `extraction-v1`.

## ဆုံးဖြတ်ချက် အကျဉ်း (မြန်မာ)

- ပြောင်းလဲမှုတိုင်းကို ဗားရှင်းအသစ်ဖြင့်သာ ထည့်သည်။ `extraction-v1` နှင့်
  `G4.0-v1` ကို မပြောင်းဘဲ ဖိုင်လက်ဗွေဖြင့် စမ်းသပ်မှုများတွင် တိုက်စစ်ထားသည်။
- အကွက်အသစ်များသည် ရွေးချယ်နိုင်သော အကွက်များသာ ဖြစ်ပြီး စစ်ဆေးမှု စည်းမျဉ်းကို
  မလျှော့ချပါ။
- ဆုံးဖြတ်ချက်သည် စနစ်ကျသော အချက်အလက်များကိုသာ အသုံးပြုသည်။ AI ရေးသော စာသား၊
  ဖိုင်အမည်၊ ဒေတာတံဆိပ် သို့မဟုတ် ဝန်ဆောင်မှုအမည်ကို မသုံးပါ။
- ပြင်ဆင်မှု လက္ခဏာ၊ အချက်အလက် မပြည့်စုံမှုနှင့် ပုံစံကွဲပြားမှုကို ခွဲခြားသည်။
  အားနည်းသော အထောက်အထားဖြင့် ဆုံးဖြတ်ချက် မချပါ။
- ငွေပမာဏ စစ်ဆေးချက်သည် သံသယကို ဖန်တီး၍ မရပါ။ ပြဿနာရှာဖွေမှု မှတ်တမ်းတွင်
  တန်ဖိုးများ မပါဝင်ပါ။
- Telegram တွင် သတ်မှတ်ထားသော နှစ်ဘာသာစာသားများသာ ပြသပြီး ဖတ်ယူထားသော
  တန်ဖိုးများကို ဘေးကင်းစွာ ပြောင်းလဲပြသသည်။
- ဗားရှင်းအသစ်သည် မှားယွင်းသော အနုတ်လက္ခဏာ ရလဒ်များ ဖြစ်စေနိုင်သဖြင့်
  သီးခြားခွင့်ပြုထားသော အကဲဖြတ်မှုဖြင့်သာ တိုင်းတာနိုင်သည်။
