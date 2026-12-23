"""G5.4 bilingual explanation of a completed assessment (resolves G5-E02).

Only fixed bilingual phrases selected by validated enums are rendered as prose.
Provider descriptions, excerpts and limitations are never shown. Extracted values
are bounded, stripped of control and bidirectional formatting characters, escaped
for Telegram HTML and wrapped in <code> so Telegram does not turn them into links,
mentions or commands. No numerical confidence is ever shown.
"""

import html
import unicodedata

from app.schemas.analysis import AnalysisResult
from app.schemas.enums import (
    AmountCheck,
    AssessmentStatus,
    DecisionReason,
    EvidenceSource,
    LocalQuality,
    ObservationCategory,
    ObservationIndicator,
    ObservationSeverity,
)

TELEGRAM_LIMIT = 4096
MAX_EVIDENCE_LINES = 6
_FIELD_LIMIT = 64
# Myanmar text needs ZERO WIDTH NON-JOINER and JOINER. Every other format character,
# including bidirectional overrides and isolates, is removed.
_KEEP_FORMAT = {"‌", "‍"}


class Html(str):
    """Marks a reply that must be sent with Telegram's HTML parse mode."""

    __slots__ = ()


_VERDICT = {
    AssessmentStatus.SUSPICIOUS: (
        "⚠️ <b>Suspicious indicators found</b>",
        "⚠️ <b>သံသယဖြစ်ဖွယ် လက္ခဏာများ တွေ့ရှိသည်</b>",
    ),
    AssessmentStatus.NO_OBVIOUS_ANOMALIES: (
        "🔍 <b>No suspicious indicators observed</b>\nThis does not prove the receipt is genuine.",
        "🔍 <b>သံသယဖြစ်ဖွယ် လက္ခဏာ မတွေ့ရှိရပါ</b>\nပြေစာ အစစ်ဖြစ်ကြောင်းကို သက်သေမပြပါ။",
    ),
    AssessmentStatus.INCONCLUSIVE: (
        "❔ <b>Inconclusive</b>",
        "❔ <b>ကောက်ချက် မချနိုင်ပါ</b>",
    ),
}

_REASON = {
    DecisionReason.NOT_A_RECEIPT: (
        "The image was not recognised as a payment receipt.",
        "ဤပုံကို ငွေပေးချေမှု ပြေစာအဖြစ် မသတ်မှတ်နိုင်ပါ။",
    ),
    DecisionReason.NOT_FULLY_READABLE: (
        "Parts of the image could not be read clearly.",
        "ပုံ၏ အစိတ်အပိုင်းအချို့ကို ရှင်းလင်းစွာ မဖတ်နိုင်ပါ။",
    ),
    DecisionReason.REQUIRED_FIELDS_MISSING: (
        "The amount, currency or transaction reference could not be found.",
        "ငွေပမာဏ၊ ငွေကြေးအမျိုးအစား သို့မဟုတ် ငွေလွှဲအမှတ်ကို ရှာမတွေ့ပါ။",
    ),
    DecisionReason.PROVIDER_LIMITATIONS: (
        "The analysis reported limits that prevent a reliable review.",
        "စိတ်ချရသော စစ်ဆေးမှု မပြုလုပ်နိုင်သည့် ကန့်သတ်ချက်များ ရှိသည်။",
    ),
    DecisionReason.OBSERVATIONS_OMITTED: (
        "The analysis response was incomplete.",
        "စစ်ဆေးမှုရလဒ် မပြည့်စုံပါ။",
    ),
    DecisionReason.PAGE_CONFLICT: (
        "The analysis referred to a page that this image does not have.",
        "ဤပုံတွင် မရှိသော စာမျက်နှာကို ရည်ညွှန်းထားသည်။",
    ),
    DecisionReason.UNCLASSIFIED_CONCERN: (
        "A concern was reported that could not be classified.",
        "အမျိုးအစား ခွဲခြား၍မရသော စိုးရိမ်ချက်တစ်ခု ရှိသည်။",
    ),
    DecisionReason.SUSPICIOUS_INDICATOR: (
        "Signs of possible editing or conflicting details were reported.",
        "ပြင်ဆင်ထားနိုင်သည့် လက္ခဏာ သို့မဟုတ် ကွဲလွဲနေသော အချက်များကို တွေ့ရှိသည်။",
    ),
    DecisionReason.WEAK_INDICATOR: (
        "Possible irregularities were noted, but they are too weak to judge.",
        "မူမမှန်မှု ဖြစ်နိုင်ချေကို တွေ့ရသော်လည်း ဆုံးဖြတ်ရန် အားနည်းလွန်းသည်။",
    ),
    DecisionReason.SEVERITY_CONFLICT: (
        "A note was reported with a conflicting strength.",
        "မှတ်ချက်တစ်ခု၏ ပြင်းအား ကွဲလွဲနေသည်။",
    ),
    DecisionReason.EXTRACTION_CONFLICT: (
        "The amount read from the image does not match its printed text.",
        "ပုံမှ ဖတ်ယူထားသော ငွေပမာဏနှင့် ရိုက်နှိပ်ထားသော စာသား မကိုက်ညီပါ။",
    ),
    DecisionReason.NO_OBSERVATIONS: (
        "No irregularities were reported.",
        "မူမမှန်မှု တစ်စုံတစ်ရာ မတွေ့ရှိပါ။",
    ),
    DecisionReason.LOCAL_QUALITY_INSUFFICIENT: (
        "The image is too blurred or too small to rely on the absence of warning signs.",
        "ပုံသည် ဝါးနေခြင်း သို့မဟုတ် သေးငယ်လွန်းခြင်းကြောင့် သတိပေးလက္ခဏာ မတွေ့ခြင်းကို အားကိုး၍ မရပါ။",
    ),
    DecisionReason.MATERIAL_FIELDS_MISSING: (
        "The provider name, date or a checkable amount is missing, so the absence of "
        "warning signs is not reliable.",
        "ဝန်ဆောင်မှုအမည်၊ ရက်စွဲ သို့မဟုတ် စစ်ဆေးနိုင်သော ငွေပမာဏ မပါဝင်သဖြင့် သတိပေးလက္ခဏာ မတွေ့ခြင်းကို အားကိုး၍ မရပါ။",
    ),
    DecisionReason.DATE_UNCERTAIN: (
        "The printed date is unclear or does not match the AI reading, so the absence of "
        "warning signs is not reliable.",
        "ရက်စွဲ မရှင်းလင်းခြင်း သို့မဟုတ် မကိုက်ညီခြင်းကြောင့် သတိပေးလက္ခဏာ မတွေ့ခြင်းကို အားကိုး၍ မရပါ။",
    ),
    DecisionReason.BENIGN_NOTES_ONLY: (
        "Only harmless formatting or completeness notes were reported.",
        "အန္တရာယ်မရှိသော ပုံစံ သို့မဟုတ် ပြည့်စုံမှု မှတ်ချက်များသာ ရှိသည်။",
    ),
}

_INDICATOR = {
    ObservationIndicator.EDIT_ARTIFACT: ("Possible editing marks", "ပြင်ဆင်ထားနိုင်သည့် လက္ခဏာ"),
    ObservationIndicator.CONTENT_CONFLICT: (
        "Printed details contradict each other",
        "ရိုက်နှိပ်ထားသော အချက်များ အချင်းချင်း ကွဲလွဲသည်",
    ),
    ObservationIndicator.FORMATTING_VARIATION: (
        "Harmless formatting difference",
        "အန္တရာယ်မရှိသော ပုံစံကွဲပြားမှု",
    ),
    ObservationIndicator.MISSING_FIELD: ("A detail is missing", "အချက်အလက်တစ်ခု မပါဝင်ပါ"),
    ObservationIndicator.IMAGE_QUALITY: ("Image quality note", "ပုံအရည်အသွေး မှတ်ချက်"),
    ObservationIndicator.OTHER_NOTE: ("Other note", "အခြားမှတ်ချက်"),
}

_CATEGORY = {
    ObservationCategory.VISUAL_INCONSISTENCY: ("Visual inconsistency", "မြင်ကွင်းဆိုင်ရာ ကွဲလွဲမှု"),
    ObservationCategory.TEXT_INCONSISTENCY: ("Text inconsistency", "စာသားဆိုင်ရာ ကွဲလွဲမှု"),
    ObservationCategory.MISSING_INFORMATION: ("Missing information", "အချက်အလက် မပြည့်စုံမှု"),
    ObservationCategory.UNREADABLE_INFORMATION: (
        "Unreadable information",
        "ဖတ်မရသော အချက်အလက်",
    ),
    ObservationCategory.DOCUMENT_QUALITY: ("Document quality", "စာရွက်စာတမ်း အရည်အသွေး"),
    ObservationCategory.OTHER: ("Other observation", "အခြားတွေ့ရှိချက်"),
}

_SEVERITY = {
    ObservationSeverity.INFORMATIONAL: ("note only", "မှတ်ချက်သာ"),
    ObservationSeverity.LOW: ("low", "နည်း"),
    ObservationSeverity.MEDIUM: ("medium", "အလယ်အလတ်"),
    ObservationSeverity.HIGH: ("high", "မြင့်"),
}

_AMOUNT = {
    AmountCheck.CONSISTENT: (
        "The printed amount matches the extracted amount.",
        "ရိုက်နှိပ်ထားသော ငွေပမာဏနှင့် ဖတ်ယူထားသော ပမာဏ ကိုက်ညီသည်။",
    ),
    AmountCheck.CURRENCY_BOUNDARY: (
        "The amount matches. Currency text was read with the number, which is harmless.",
        "ငွေပမာဏ ကိုက်ညီသည်။ ငွေကြေးစာသား တွဲပါလာခြင်းသာဖြစ်ပြီး အန္တရာယ်မရှိပါ။",
    ),
    AmountCheck.SCALE_DIFFERENCE: (
        "The amount matches, but decimal places differ. This is formatting only.",
        "ငွေပမာဏ တူညီသော်လည်း ဒသမနေရာ ကွဲပြားသည်။ ပုံစံကွဲပြားမှုသာ ဖြစ်သည်။",
    ),
    AmountCheck.AMBIGUOUS: (
        "The printed amount could not be compared automatically.",
        "ရိုက်နှိပ်ထားသော ငွေပမာဏကို အလိုအလျောက် နှိုင်းယှဉ်၍ မရပါ။",
    ),
    AmountCheck.VALUE_CONFLICT: (
        "The printed amount text and the extracted amount disagree.",
        "ရိုက်နှိပ်ထားသော ငွေပမာဏစာသားနှင့် ဖတ်ယူထားသော ပမာဏ မကိုက်ညီပါ။",
    ),
    AmountCheck.LINE_CONFLICT: (
        "The printed amount text and the extracted amount disagree.",
        "ရိုက်နှိပ်ထားသော ငွေပမာဏစာသားနှင့် ဖတ်ယူထားသော ပမာဏ မကိုက်ညီပါ။",
    ),
}

_LOCAL = {
    LocalQuality.ADEQUATE: (
        "Image sharpness and size are adequate for review.",
        "ပုံ၏ ပြတ်သားမှုနှင့် အရွယ်အစားသည် စစ်ဆေးရန် လုံလောက်သည်။",
    ),
    LocalQuality.SOFT: (
        "Parts of the image look blurred or low-resolution. This is not evidence of editing.",
        "ပုံ၏ အစိတ်အပိုင်းအချို့ ဝါးနေသည် သို့မဟုတ် ပြတ်သားမှု နည်းသည်။ ပြင်ဆင်ထားခြင်း၏ အထောက်အထား မဟုတ်ပါ။",
    ),
    LocalQuality.LOW_RESOLUTION: (
        "The image is too small to review details.",
        "အသေးစိတ်စစ်ဆေးရန် ပုံသေးငယ်လွန်းသည်။",
    ),
    LocalQuality.NOT_ASSESSED: (
        "Image quality could not be checked automatically.",
        "ပုံအရည်အသွေးကို အလိုအလျောက် စစ်ဆေး၍ မရပါ။",
    ),
}

_NEXT = {
    AssessmentStatus.SUSPICIOUS: (
        "Do not hand over goods or money based on this image. Check the transaction "
        "directly in your bank or wallet app.",
        "ဤပုံကို အခြေခံ၍ ပစ္စည်း သို့မဟုတ် ငွေ မပေးပါနှင့်။ ငွေလွှဲမှုကို မိမိဘဏ် သို့မဟုတ် ငွေပေးချေအက်ပ်တွင် တိုက်ရိုက်စစ်ဆေးပါ။",
    ),
    AssessmentStatus.NO_OBVIOUS_ANOMALIES: (
        "Before handing over goods, confirm the amount and reference in your bank or wallet app.",
        "ပစ္စည်းမပေးမီ ငွေပမာဏနှင့် ငွေလွှဲအမှတ်ကို မိမိဘဏ် သို့မဟုတ် ငွေပေးချေအက်ပ်တွင် အတည်ပြုပါ။",
    ),
    AssessmentStatus.INCONCLUSIVE: (
        "Send a clearer, complete screenshot, or check the payment directly in your bank or "
        "wallet app.",
        "ပိုမိုရှင်းလင်းပြီး ပြည့်စုံသော ပုံကို ပို့ပါ၊ သို့မဟုတ် ငွေလွှဲမှုကို မိမိဘဏ် သို့မဟုတ် ငွေပေးချေအက်ပ်တွင် တိုက်ရိုက်စစ်ဆေးပါ။",
    ),
}

_UNVERIFIED = (
    "<b>Payment remains unverified.</b> ReceiptGuard cannot confirm that money was received. "
    "Image checks cannot detect every edited or AI-generated image.\n"
    "<b>ငွေပေးချေမှုကို အတည်မပြုရသေးပါ။</b> ReceiptGuard က ငွေရရှိကြောင်း အတည်မပြုနိုင်ပါ။ "
    "ပုံစစ်ဆေးမှုဖြင့် ပြင်ဆင်ထားသော သို့မဟုတ် AI ဖြင့် ဖန်တီးထားသော ပုံအားလုံးကို "
    "မဖော်ထုတ်နိုင်ပါ။"
)
_NOT_FOUND = "Not found / မတွေ့ပါ"


def clean(value: str, limit: int = _FIELD_LIMIT) -> str:
    """Bound one extracted value and drop invisible or direction-changing characters."""
    kept = "".join(
        c
        for c in value
        if c in _KEEP_FORMAT or unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co", "Cn")
    )
    text = " ".join(kept.split())
    if len(text) > limit:
        text = text[: limit - 1] + "…"
    return text


def _code(value: object | None) -> str:
    if value is None:
        return _NOT_FOUND
    text = clean(str(value))
    return f"<code>{html.escape(text, quote=False)}</code>" if text else _NOT_FOUND


def utf16_length(text: str) -> int:
    """Telegram counts message length in UTF-16 code units."""
    return len(text.encode("utf-16-le")) // 2


def _details(result: AnalysisResult) -> list[str]:
    tx = result.transaction
    lines = ["<b>Extracted details (read by AI, unverified)</b>"]
    lines.append("<b>ဖတ်ယူထားသော အချက်အလက်များ (AI ဖတ်ယူချက်၊ အတည်မပြုရသေး)</b>")
    if tx is None:
        lines.append(_NOT_FOUND)
        return lines
    amount = None
    if tx.amount is not None:
        amount = format(tx.amount, "f") + (f" {tx.currency}" if tx.currency else "")
    printed = tx.original_amount_line or tx.original_amount_text
    lines += [
        f"Provider / ဝန်ဆောင်မှု: {_code(tx.provider_name)}",
        f"Amount / ငွေပမာဏ: {_code(amount)}",
        f"As printed / ရိုက်နှိပ်ထားသည့်အတိုင်း: {_code(printed)}",
        f"Reference / ငွေလွှဲအမှတ်: {_code(tx.transaction_reference)}",
    ]
    when = " ".join(
        v.isoformat() for v in (tx.transaction_date, tx.transaction_time) if v is not None
    )
    lines.append(f"Date / ရက်စွဲ: {_code(when or None)}")
    if tx.fee is not None:
        lines.append(f"Fee / ဝန်ဆောင်ခ: {_code(format(tx.fee, 'f'))}")
    return lines


def _evidence(result: AnalysisResult) -> list[str]:
    items: list[str] = []
    for e in result.evidence:
        # Provider observations carry a severity. Classification and metadata do not.
        if e.severity is None or e.source not in (
            EvidenceSource.AI_VISUAL_OBSERVATION,
            EvidenceSource.AI_EXTRACTED_CONTENT,
        ):
            continue
        en, my = _INDICATOR[e.indicator] if e.indicator else _CATEGORY[e.category]
        if e.severity is not None:
            sev_en, sev_my = _SEVERITY[e.severity]
            en, my = f"{en} (strength: {sev_en})", f"{my} (ပြင်းအား: {sev_my})"
        items.append(f"• AI observation: {en}\n  AI တွေ့ရှိချက်: {my}")
    for table, key in ((_AMOUNT, result.amount_check), (_LOCAL, result.local_quality)):
        if key in table:
            en, my = table[key]  # type: ignore[index]
            items.append(f"• Rule check: {en}\n  စည်းမျဉ်းစစ်ဆေးချက်: {my}")
    return items


def _compose(result: AnalysisResult, evidence: list[str], hidden: int) -> str:
    verdict_en, verdict_my = _VERDICT[result.status]
    parts = [verdict_en, verdict_my, ""]
    if result.reason is not None:
        en, my = _REASON[result.reason]
        parts += ["<b>Why / အကြောင်းရင်း</b>", en, my, ""]
    if evidence or hidden:
        parts.append("<b>Evidence / တွေ့ရှိချက်များ</b>")
        parts += evidence
        if hidden:
            parts.append(f"• +{hidden} more / နောက်ထပ် {hidden} ခု")
        parts.append("")
    parts += _details(result)
    next_en, next_my = _NEXT[result.status]
    parts += ["", "<b>Next step / နောက်တစ်ဆင့်</b>", next_en, next_my, "", _UNVERIFIED]
    return "\n".join(parts)


def render_assessment(result: AnalysisResult) -> Html:
    """Render one validated assessment within Telegram's message limit."""
    evidence = _evidence(result)
    shown = evidence[:MAX_EVIDENCE_LINES]
    text = _compose(result, shown, len(evidence) - len(shown))
    while utf16_length(text) > TELEGRAM_LIMIT and shown:
        shown = shown[:-1]
        text = _compose(result, shown, len(evidence) - len(shown))
    return Html(text)
