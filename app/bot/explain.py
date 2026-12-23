"""English-only interface with bounded, escaped receipt values in their original script."""

import html

from app.bot import bilingual as phrases
from app.bot.bilingual import TELEGRAM_LIMIT as TELEGRAM_LIMIT
from app.bot.bilingual import Html as Html
from app.bot.bilingual import clean as clean
from app.bot.bilingual import utf16_length as utf16_length
from app.schemas.analysis import AnalysisResult
from app.schemas.enums import (
    AmountCheck,
    AssessmentStatus,
    DateCheck,
    DecisionReason,
    EvidenceSource,
    LocalQuality,
    ObservationSeverity,
    ReceiptLanguage,
)

_VERDICT = {
    AssessmentStatus.NO_OBVIOUS_ANOMALIES: "🟢 No suspicious indicators observed",
    AssessmentStatus.SUSPICIOUS: "🔴 Suspicious receipt",
    AssessmentStatus.INCONCLUSIVE: "🟡 Inconclusive",
}
_LANGUAGE = {ReceiptLanguage.ENGLISH: "English", ReceiptLanguage.BURMESE: "Myanmar"}
_ACTION = {
    AssessmentStatus.NO_OBVIOUS_ANOMALIES: (
        "Confirm the amount and reference in your bank or wallet app."
    ),
    AssessmentStatus.SUSPICIOUS: "Hold the order. Check your bank or wallet app directly.",
    AssessmentStatus.INCONCLUSIVE: "Ask for a clearer image or check your bank or wallet app.",
}
_UNVERIFIED = (
    "<b>Payment remains unverified.</b> Image checks can miss edits or AI-generated images."
)
_DATE_NOTE = {
    DateCheck.UNCONFIRMED: "not confirmed against the printed text",
    DateCheck.AMBIGUOUS: "date uncertain, day and month order unclear",
    DateCheck.CONFLICT: "date uncertain, the AI reading did not match this text",
    DateCheck.INVALID: "date uncertain, not a valid calendar date as read",
}
# Leave room for the synthetic label and usage line in restricted sessions.
_FOOTER_RESERVE = 160
MAX_EVIDENCE_LINES = 3
_MINUS = ("-", "\u2212")
_SIGNED = "The number matches. The printed minus sign does not confirm a payment."


def _details(result: AnalysisResult) -> list[str]:
    lines: list[str] = []

    def field(label: str, value: str | None, note: str | None = None) -> None:
        if value and (text := clean(value)):
            suffix = f" ({note})" if note else ""
            lines.append(f"{label}: <code>{html.escape(text, quote=False)}</code>{suffix}")

    tx = result.transaction
    if tx:
        field("Provider", tx.provider_name)
        amount = None
        if tx.amount is not None:
            amount = format(tx.amount, "f") + (f" {tx.currency}" if tx.currency else "")
            field("Amount", amount)
        elif tx.currency:
            field("Currency", tx.currency)
        printed = tx.original_amount_line or tx.original_amount_text
        if printed and printed != amount and (tx.amount is None or printed != str(tx.amount)):
            field("As printed", printed)
        field("Reference", tx.transaction_reference)
        note = _DATE_NOTE.get(result.date_check) if result.date_check else None
        if tx.transaction_date:
            when = tx.transaction_date.isoformat()
            if tx.transaction_time:
                when += " " + tx.transaction_time.isoformat()
            field("Date", when, note)
            if note:
                field("Date as printed", tx.original_datetime_text)
        else:
            field("Date as printed", tx.original_datetime_text, note)
            if tx.transaction_time:
                field("Time", tx.transaction_time.isoformat())
        if tx.fee is not None:
            field("Fee", format(tx.fee, "f"))
    languages = [name for key, name in _LANGUAGE.items() if key in result.languages]
    if languages and result.reason != DecisionReason.NOT_A_RECEIPT:
        lines.append("Language: " + " and ".join(languages))
    return lines


def _reason(result: AnalysisResult) -> str:
    """Explain the selected decision code without making a new decision."""
    reason = result.reason
    tx = result.transaction
    if reason == DecisionReason.REQUIRED_FIELDS_MISSING:
        missing = []
        if not tx or tx.amount is None:
            missing.append("amount")
        if not tx or tx.currency is None:
            missing.append("currency")
        if not tx or tx.transaction_reference is None:
            missing.append("transaction reference")
        if len(missing) == 3:
            return "Could not read the amount, currency or transaction reference."
        if missing:
            return "Could not read the " + " and ".join(missing) + "."
    if reason == DecisionReason.MATERIAL_FIELDS_MISSING:
        missing = []
        if not tx or tx.provider_name is None:
            missing.append("provider name")
        if not tx or (tx.transaction_date is None and tx.original_datetime_text is None):
            missing.append("date")
        if missing:
            return "Could not read the " + " and ".join(missing) + "."
        return "The printed amount could not be checked reliably."
    if reason == DecisionReason.LOCAL_QUALITY_INSUFFICIENT and result.local_quality:
        return phrases._LOCAL[result.local_quality][0]
    if reason == DecisionReason.NO_OBSERVATIONS:
        return "The review found no visible irregularities. This does not prove authenticity."
    if reason == DecisionReason.SUSPICIOUS_INDICATOR:
        return "The reported irregularities need manual review."
    return phrases._REASON[reason][0] if reason else ""


def _findings(result: AnalysisResult) -> list[str]:
    findings: list[str] = []
    # Keep decisive observations visible when many low-strength notes come first.
    strong = (ObservationSeverity.HIGH, ObservationSeverity.MEDIUM)
    for item in sorted(result.evidence, key=lambda entry: entry.severity not in strong):
        if item.severity is None or item.source not in (
            EvidenceSource.AI_VISUAL_OBSERVATION,
            EvidenceSource.AI_EXTRACTED_CONTENT,
        ):
            continue
        label = (
            phrases._INDICATOR[item.indicator]
            if item.indicator
            else phrases._CATEGORY[item.category]
        )[0]
        line = f"AI observation: {label} ({phrases._SEVERITY[item.severity][0]})"
        if line not in findings:
            findings.append(line)
    if (
        result.amount_check in phrases._AMOUNT
        and result.reason != DecisionReason.EXTRACTION_CONFLICT
    ):
        tx = result.transaction
        printed = (tx.original_amount_text or "").strip() if tx else ""
        if result.amount_check is AmountCheck.CURRENCY_BOUNDARY and printed[:1] in _MINUS:
            findings.append("Amount check: " + _SIGNED)
        else:
            findings.append("Amount check: " + phrases._AMOUNT[result.amount_check][0])
    if result.local_quality in (LocalQuality.SOFT, LocalQuality.LOW_RESOLUTION) and (
        result.reason != DecisionReason.LOCAL_QUALITY_INSUFFICIENT
    ):
        findings.append("Image check: " + phrases._LOCAL[result.local_quality][0])
    return findings


def render_assessment(result: AnalysisResult) -> Html:
    sections = [f"<b>{_VERDICT[result.status]}</b>"]
    details = _details(result)
    if details:
        sections.append("<b>Receipt details</b>\n" + "\n".join(details))
    reason = _reason(result)
    findings = _findings(result)
    shown = findings[:MAX_EVIDENCE_LINES]
    while True:
        analysis = [reason] if reason else []
        analysis.extend("• " + line for line in shown)
        if len(shown) < len(findings):
            hidden = len(findings) - len(shown)
            analysis.append(f"• {hidden} more finding" + ("s" if hidden != 1 else ""))
        parts = sections.copy()
        if analysis:
            parts.append("<b>Analysis</b>\n" + "\n".join(analysis))
        parts.extend(("<b>Recommended action</b>\n" + _ACTION[result.status], _UNVERIFIED))
        text = "\n\n".join(parts)
        if utf16_length(text) <= TELEGRAM_LIMIT - _FOOTER_RESERVE:
            return Html(text)
        if not shown:
            raise ValueError("Telegram message exceeds limit")
        shown.pop()
