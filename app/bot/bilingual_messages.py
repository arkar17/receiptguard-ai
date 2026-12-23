"""Bilingual plain text, plus controlled HTML projections for assessment results."""

from types import MappingProxyType

from app.bot.bilingual import Html as Html
from app.bot.bilingual import render_assessment

_START = """ReceiptGuard AI helps people review payment receipts.
Restricted development mode. Please do not send receipts.
Use /help for commands and limitations.

ReceiptGuard AI သည် ငွေလွှဲပြေစာများကို လူက ပြန်လည်စစ်ဆေးရာတွင် ကူညီပေးသည်။
လက်ရှိတွင် ခွင့်ပြုထားသူများအတွက် စမ်းသပ်နေဆဲဖြစ်သည်။ ပြေစာများ မပို့ပါနှင့်။
အသုံးပြုပုံနှင့် ကန့်သတ်ချက်များအတွက် /help ကို နှိပ်ပါ။"""

_HELP = """ReceiptGuard AI is intended to highlight receipt details for human review.
/start — Introduction
/help — Commands and limitations
/status — Development progress
Receipt submissions are disabled. PDF processing is unavailable.
Always confirm payment independently through your bank or wallet.

ReceiptGuard AI သည် ပြေစာပါအချက်များကို လူက ပြန်စစ်နိုင်ရန် ကူညီပေးမည့် စနစ်ဖြစ်သည်။
/start — မိတ်ဆက်
/help — အသုံးပြုပုံနှင့် ကန့်သတ်ချက်များ
/status — လက်ရှိလုပ်ဆောင်နိုင်မှု
ပြေစာလက်ခံခြင်းကို ပိတ်ထားသည်။ PDF ကို မစစ်ဆေးနိုင်သေးပါ။
ငွေဝင်ကြောင်းကို မိမိဘဏ် သို့မဟုတ် ငွေပေးချေအက်ပ်မှ အမြဲ သီးခြားစစ်ဆေးပါ။"""

_STATUS = """Restricted development mode
Image preparation is implemented. The assessment workflow was tested offline.
Gemini integration was demonstrated on a controlled synthetic sample.
Receipt submissions are disabled. PDF processing is unavailable.
This bot cannot verify payments. Confirm independently through your bank or wallet.

ကန့်သတ်ထားသော စမ်းသပ်အဆင့်
ပုံပြင်ဆင်မှု ပြီးစီးပြီး အကဲဖြတ်လုပ်ငန်းစဉ်ကို အင်တာနက်မသုံးဘဲ စမ်းသပ်ထားသည်။
Gemini ချိတ်ဆက်မှုကို ဖန်တီးထားသော စမ်းသပ်နမူနာတစ်ခုဖြင့် ပြသခဲ့သည်။
ပြေစာလက်ခံခြင်းကို ပိတ်ထားသည်။ PDF ကို မစစ်ဆေးနိုင်သေးပါ။
ဤဘော့တ်က ငွေဝင်ကြောင်း အတည်မပြုနိုင်ပါ။ မိမိဘဏ် သို့မဟုတ် ငွေပေးချေအက်ပ်မှ သီးခြားစစ်ဆေးပါ။"""

COMMANDS = MappingProxyType({"/start": _START, "/help": _HELP, "/status": _STATUS})


PROCESSING = "Checking the image…\nပုံကို စစ်ဆေးနေသည်။"
BUSY = "Busy. Try again later.\nလက်ရှိ မအားသေးပါ။ နောက်မှ ထပ်စမ်းပါ။"
UNSUPPORTED = "Send a PNG or JPEG image only.\nPNG သို့မဟုတ် JPEG ပုံသာ ပို့ပါ။"
PDF = "PDF processing is unavailable.\nPDF ကို မစစ်ဆေးနိုင်သေးပါ။"
TOO_LARGE = "Image exceeds the size limit.\nပုံအရွယ်အစားသည် ကန့်သတ်ချက်ထက် ကျော်နေသည်။"
INVALID = "Invalid image or file details.\nပုံ သို့မဟုတ် ဖိုင်အချက်အလက် မမှန်ပါ။"
DOWNLOAD_FAILED = "Could not download the image.\nပုံကို ရယူ၍ မရပါ။"
PROVIDER_FAILED = (
    "❗ Service unavailable. No assessment was made.\n"
    "This is not a judgment about your receipt. Try again later and check the payment "
    "directly in your bank or wallet app. Payment remains unverified.\n"
    "❗ ဝန်ဆောင်မှု မရရှိနိုင်သဖြင့် စစ်ဆေးမှု မပြုလုပ်နိုင်ပါ။\n"
    "ဤသည်မှာ သင့်ပြေစာအပေါ် ဆုံးဖြတ်ချက် မဟုတ်ပါ။ နောက်မှ ထပ်စမ်းပြီး "
    "ငွေလွှဲမှုကို မိမိဘဏ် သို့မဟုတ် ငွေပေးချေအက်ပ်တွင် တိုက်ရိုက်စစ်ဆေးပါ။ "
    "ငွေပေးချေမှုကို အတည်မပြုရသေးပါ။"
)
# G5.4: assessment replies are HTML with escaped, bounded fields (see app.bot.explain).
assessment_text = render_assessment


TRIAL_HELP = (
    "ReceiptGuard AI · Synthetic test only. Send the approved PNG as a document, "
    "not a photo. No customer files. PDF unavailable. Verify payment independently.\n"
    "စမ်းသပ်ရန်သာ ဖြစ်သည်။ ခွင့်ပြုထားသော PNG ကို ဖိုင်အဖြစ်သာ ပို့ပါ။ "
    "ဖောက်သည်ဖိုင် မပို့ပါနှင့်။ PDF မရပါ။ ငွေဝင်ကြောင်း သီးခြားစစ်ပါ။"
)
TRIAL_REJECTED = (
    "Only the approved synthetic PNG document is accepted.\nခွင့်ပြုထားသော စမ်းသပ် PNG ဖိုင်ကိုသာ လက်ခံသည်။"
)
TRIAL_SPENT = "Test request allowance exhausted.\nစမ်းသပ်ခွင့် ကုန်ဆုံးပါပြီ။"


# G5.8 restricted demonstration. Plain text without HTML metacharacters, so it can
# follow an escaped assessment inside one HTML reply.
DEMO_HELP = (
    "ReceiptGuard AI · Restricted demonstration with three approved synthetic test receipts.\n"
    "Send one approved PNG as a file (document), not a photo, without a caption. "
    "Each test receipt can be checked once. No customer receipts. PDF unavailable.\n"
    "ReceiptGuard AI · ခွင့်ပြုထားသော စမ်းသပ်ပြေစာ သုံးခုဖြင့်သာ ကန့်သတ်ပြသခြင်း ဖြစ်သည်။\n"
    "ခွင့်ပြုထားသော PNG တစ်ခုကို ဓာတ်ပုံအဖြစ် မဟုတ်ဘဲ ဖိုင်အဖြစ် စာသားမပါဘဲ ပို့ပါ။ "
    "စမ်းသပ်ပြေစာတစ်ခုစီကို တစ်ကြိမ်သာ စစ်ဆေးနိုင်သည်။ ဖောက်သည်ပြေစာ မပို့ပါနှင့်။ PDF မရပါ။"
)
DEMO_REJECTED = (
    "Only the three approved synthetic test PNGs are accepted. Nothing was sent for analysis.\n"
    "ခွင့်ပြုထားသော စမ်းသပ် PNG သုံးခုကိုသာ လက်ခံသည်။ စစ်ဆေးရန် မည်သည့်ဖိုင်မျှ မပို့ရသေးပါ။"
)
DEMO_DUPLICATE = (
    "This test receipt was already checked. It is not sent again.\n"
    "ဤစမ်းသပ်ပြေစာကို စစ်ဆေးပြီးဖြစ်သည်။ ထပ်မံ မပို့ပါ။"
)
DEMO_NOT_RETRIED = (
    "Demonstration: this test receipt is not sent again, and there is no automatic retry.\n"
    "ပြသမှု: ဤစမ်းသပ်ပြေစာကို ထပ်မံမပို့ပါ၊ အလိုအလျောက် ထပ်ကြိုးစားခြင်း မရှိပါ။"
)
DEMO_SPENT = (
    "Demonstration allowance used. No further checks in this session.\n"
    "ပြသခွင့် ကုန်ဆုံးပါပြီ။ ဤအကြိမ်တွင် ထပ်မံစစ်ဆေး၍ မရပါ။"
)
DEMO_FOOTER = (
    "🧪 Demonstration on a synthetic test receipt, not a customer receipt.\n"
    "🧪 ဖောက်သည်ပြေစာ မဟုတ်ဘဲ စမ်းသပ်ရန် ဖန်တီးထားသော ပြေစာဖြင့် ပြသခြင်း ဖြစ်သည်။"
)


def demo_usage(used: int, limit: int, left: int) -> str:
    """Session usage line. Integers only."""
    return (
        f"Checks used this session: {used} of {limit}. Test receipts left: {left}.\n"
        f"ဤအကြိမ် စစ်ဆေးပြီး: {limit} ခုအနက် {used} ခု။ ကျန်ရှိသော စမ်းသပ်ပြေစာ: {left} ခု။"
    )
