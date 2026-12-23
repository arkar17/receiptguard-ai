# ReceiptGuard AI — Business partner demonstration script / စီးပွားရေးလုပ်ဖော်ကိုင်ဖက်များအတွက် ပြသမှု ဇာတ်ညွှန်း

> **Historical procedure.** The [session is closed](../reports/G5.8-live-demonstration-report.md).
> All three checks were used. Do not rerun or reset the ledger.
> See the [current English previews](../previews/G5.8.1-english-telegram-previews.md).

Length: about 15 minutes. Audience: prospective business partners.
Presenter: the owner. The live part needs separate owner authorization
([runbook](../runbooks/G5.8-telegram-demo.md)).

> **Golden rule.** Show what the system actually returns. Never promise,
> predict or "correct" a result. The AI may give a different answer from an
> earlier run, or fail to answer at all. Every outcome is a valid part of the
> demonstration.
>
> **အဓိကစည်းမျဉ်း။** စနစ်က အမှန်တကယ် ပြန်ပေးသည့် ရလဒ်ကိုသာ ပြပါ။ ရလဒ်ကို
> ကြိုတင်ကတိပေးခြင်း၊ ခန့်မှန်းခြင်း၊ ပြင်ဆင်ခြင်း မပြုပါနှင့်။

## 1. Opening (2 min) / နိဒါန်း

**English.** "Fake payment screenshots are a daily problem for shops that
take mobile-wallet payments. ReceiptGuard AI is an early prototype of a
Telegram assistant. It reads a payment screenshot, points out what looks
suspicious or incomplete, and explains why, in Myanmar and English. It does
**not** verify payments. Only your bank or wallet app can confirm that money
arrived."

**မြန်မာ။** "ငွေလွှဲပြေစာ အတုများသည် မိုဘိုင်းငွေပေးချေမှု လက်ခံသော
ဆိုင်များအတွက် နေ့စဉ်ပြဿနာ ဖြစ်သည်။ ReceiptGuard AI သည် Telegram မှတစ်ဆင့်
ငွေလွှဲပြေစာကို ဖတ်ပြီး သံသယဖြစ်ဖွယ် သို့မဟုတ် မပြည့်စုံသော အချက်များကို
မြန်မာ/အင်္ဂလိပ် နှစ်ဘာသာဖြင့် ရှင်းပြပေးသည့် စမ်းသပ်ဆဲ စနစ်ဖြစ်သည်။
ငွေဝင်ကြောင်းကို **အတည်မပြုနိုင်ပါ**။ မိမိဘဏ် သို့မဟုတ် ငွေပေးချေအက်ပ်ကသာ
အတည်ပြုနိုင်သည်။"

## 2. Safety framing (1 min) / ဘေးကင်းရေး

Say plainly:

- "Today we use three **synthetic test receipts** we created ourselves. No
  real customer or payment data is used."
- "The bot accepts only these three files, once each. Anything else is
  refused without analysis."
- "This is a development prototype, tested on a small synthetic dataset.
  It is not a finished product, and we make no accuracy claims."

မြန်မာ:

- "ယနေ့ ကျွန်ုပ်တို့ ကိုယ်တိုင်ဖန်တီးထားသော **စမ်းသပ်ပြေစာ** သုံးခုကိုသာ
  အသုံးပြုမည်။ ဖောက်သည်၏ အချက်အလက် အစစ် မပါဝင်ပါ။"
- "ဤဘော့တ်သည် ဤဖိုင်သုံးခုကိုသာ တစ်ကြိမ်စီ လက်ခံသည်။ အခြားဖိုင်များကို
  မစစ်ဆေးဘဲ ငြင်းပယ်သည်။"
- "ဤသည်မှာ ဖွံ့ဖြိုးဆဲ စမ်းသပ်စနစ်ဖြစ်ပြီး တိကျမှုကို မကြေညာပါ။"

## 3. Reading a reply (2 min) / ဖြေကြားချက် ဖတ်ပုံ

Use the [offline preview](../previews/G5.8-telegram-demo-previews.md) to
point out each part of a reply. Point out that the preview is labelled
**fictional**.

| Part | English | မြန်မာ |
| --- | --- | --- |
| Verdict | One of four: suspicious · inconclusive · no suspicious indicators observed · service unavailable | သံသယဖြစ်ဖွယ် · ကောက်ချက် မချနိုင် · သံသယလက္ခဏာ မတွေ့ရှိရ · ဝန်ဆောင်မှု မရရှိနိုင် |
| Why | The rule that decided the verdict | ဆုံးဖြတ်ချက်၏ အကြောင်းရင်း |
| Evidence | AI observations kept separate from fixed rule checks | AI တွေ့ရှိချက်နှင့် စည်းမျဉ်းစစ်ဆေးချက် ခွဲခြားထားသည် |
| Extracted details | What the AI read. Unverified | AI ဖတ်ယူထားသော အချက်များ၊ အတည်မပြုရသေး |
| Next step | What the shop owner should do | ဆိုင်ရှင် လုပ်ဆောင်သင့်သည့်အရာ |
| Footer | Payment remains unverified | ငွေပေးချေမှုကို အတည်မပြုရသေးပါ |

## 4. Live demonstration (6 min) / တိုက်ရိုက်ပြသမှု

Send the three files one at a time, in any order, waiting for each reply.
Read the verdict aloud in both languages. Then respond to what actually
appears, using the guide below.

| If the reply is… | Say (English) | Say (မြန်မာ) |
| --- | --- | --- |
| ⚠️ Suspicious | "The AI reported signs of possible editing. A shop owner should not hand over goods and should check the bank app." | "ပြင်ဆင်ထားနိုင်သည့် လက္ခဏာကို AI က တွေ့ရှိသည်။ ပစ္စည်းမပေးမီ ဘဏ်အက်ပ်တွင် စစ်ဆေးသင့်သည်။" |
| ❔ Inconclusive | "The system refuses to reassure when evidence is weak, blurred or incomplete. This is deliberate: false reassurance is the costlier mistake." | "အထောက်အထား မလုံလောက်လျှင် စိတ်ချစေမည့် အဖြေမပေးရန် ရည်ရွယ်ချက်ရှိရှိ ဒီဇိုင်းထုတ်ထားသည်။" |
| 🔍 No indicators observed | "Nothing suspicious was observed, but that is **not** proof the receipt is genuine. The payment still has to be checked." | "သံသယလက္ခဏာ မတွေ့ရှိရသော်လည်း ပြေစာ အစစ်ဖြစ်ကြောင်း **သက်သေမဟုတ်ပါ**။ ငွေလွှဲမှုကို စစ်ဆေးရန် လိုသေးသည်။" |
| ❗ Service unavailable | "The AI service didn't answer. The bot says so honestly instead of guessing. In production we would handle this with capacity planning, not by inventing results." | "AI ဝန်ဆောင်မှု မတုံ့ပြန်ပါ။ ခန့်မှန်းမည့်အစား ရိုးသားစွာ အသိပေးသည်။" |

Also demonstrate a refusal. Send a prepared **non-personal** photo, such as a
picture of a plain object, never a real receipt or anything with personal
data. Show that it is rejected with nothing sent for analysis. Even a
rejected photo still passes through Telegram.

ကိုယ်ရေးအချက်အလက် မပါသော ဓာတ်ပုံတစ်ပုံ (ဥပမာ ရိုးရိုးပစ္စည်းပုံ) ကို ပို့ပြပြီး
စစ်ဆေးရန် မပို့ဘဲ ငြင်းပယ်ကြောင်း ပြပါ။ ပြေစာအစစ် လုံးဝ မပို့ပါနှင့်။

**Do not:**

- re-send a file to "get a better answer";
- explain away a result;
- say which result each file "should" give;
- show any file other than the three pinned PNGs.

## 5. Honest status (2 min) / လက်ရှိအခြေအနေ

**English.**

- "In our latest small targeted test, on six synthetic samples, Myanmar
  receipts were processed without the earlier validation errors. One edited
  test receipt was flagged as suspicious. The system abstained on weak
  evidence instead of falsely reassuring."
- "The test also failed some of our own criteria. The AI sometimes
  misclassifies Myanmar receipts as other documents, it sometimes misses
  details, and it does not yet reliably catch edited receipts. The service
  was unavailable for one of six requests."
- "Next steps: improve classification and extraction, then run a larger
  independent evaluation before any pilot."

**မြန်မာ။**

- "နောက်ဆုံး စမ်းသပ်မှု (နမူနာ ၆ ခု) တွင် မြန်မာပြေစာများကို ယခင်ကကဲ့သို့
  အမှားမရှိဘဲ လုပ်ဆောင်နိုင်ခဲ့သည်။ ပြင်ဆင်ထားသော ပြေစာ တစ်ခုကို သံသယဟု
  ဖော်ပြနိုင်ခဲ့ပြီး အထောက်အထား မလုံလောက်သည့်အခါ စိတ်ချစေမည့် အဖြေမပေးခဲ့ပါ။"
- "သို့သော် စံနှုန်းအချို့ မအောင်မြင်ခဲ့ပါ။ မြန်မာပြေစာကို အခြားစာရွက်အဖြစ်
  မှားခွဲခြားခြင်း၊ အချက်အလက် လွတ်ကျန်ခြင်း၊ ပြင်ဆင်ထားသော ပြေစာကို
  အမြဲမဖော်ထုတ်နိုင်ခြင်းတို့ ရှိနေသေးသည်။"
- "နောက်တစ်ဆင့်မှာ ခွဲခြားမှုနှင့် ဖတ်ယူမှုကို တိုးတက်စေပြီး ပိုကြီးသော
  သီးခြားအကဲဖြတ်မှုကို လုပ်ဆောင်ရန် ဖြစ်သည်။"

## 6. Questions and close (2 min) / မေးခွန်းများ

Prepared answers:

- **"How accurate is it?"** — "We don't have a validated accuracy figure
  yet. The tests so far are small, synthetic development tests."
  (တိကျမှု ကိန်းဂဏန်း မရှိသေးပါ။)
- **"Can it confirm a payment?"** — "No. Only the bank or wallet can confirm a payment."
  (မရပါ။ ဘဏ် သို့မဟုတ် ငွေပေးချေအက်ပ်ကသာ အတည်ပြုနိုင်သည်။)
- **"Can it detect AI-generated receipts?"** — "Not reliably. We say so in every reply."
  (ယုံကြည်စိတ်ချစွာ မဖော်ထုတ်နိုင်သေးပါ။)
- **"Is my data used?"** — "Today, no. Only synthetic test files are used.
  Customer data handling will be designed and reviewed before any pilot."
  (ယနေ့ စမ်းသပ်ဖိုင်များသာ အသုံးပြုသည်။)

Close: "Thank you. We'd value your feedback on the replies and the wording,
especially the Myanmar text."
