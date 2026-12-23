"""Offline prototype of an English report with separate evidence sections. Not used by the bot."""

import html

from app.bot.bilingual import TELEGRAM_LIMIT, Html, clean, utf16_length
from app.bot.explain import _DATE_NOTE, _VERDICT
from app.schemas.origin import (
    AIScope,
    ClassifierEvidence,
    ExperimentalSignal,
    IndependentEvidence,
    ProvenanceEvidence,
    ProvenanceState,
)

_SCOPE = {
    AIScope.FULLY_GENERATED: "🤖 <b>AI-generated</b>, stated in a verified signed credential.",
    AIScope.AI_EDITED: "🤖 <b>AI-edited</b>, stated in a verified signed credential.",
}
_PROVENANCE = {
    ProvenanceState.VERIFIED_AI_ORIGIN: "Signature, file binding and signer verified.",
    ProvenanceState.VERIFIED_PROVENANCE_OTHER: "Valid credential. It does not state AI origin.",
    ProvenanceState.UNTRUSTED_PROVENANCE: "Credential found, but its signer is not trusted.",
    ProvenanceState.INVALID_PROVENANCE: "Credential found, but it does not match this file.",
    ProvenanceState.NO_PROVENANCE: "No credential found. This is common and proves nothing.",
    ProvenanceState.CHECK_UNAVAILABLE: "Check unavailable.",
}
_SIGNAL = {
    ExperimentalSignal.AT_OR_ABOVE_PUBLISHER_THRESHOLD: "Above the model publisher's threshold.",
    ExperimentalSignal.BELOW_PUBLISHER_THRESHOLD: "Below the model publisher's threshold.",
    ExperimentalSignal.NOT_ASSESSED: "Model unavailable.",
}


def _code(value: str) -> str:
    return f"<code>{html.escape(clean(value), quote=False)}</code>"


def _receipt(evidence: IndependentEvidence) -> str:
    lines = ["<b>Receipt details</b>"]
    tx = evidence.extraction.transaction
    if tx:
        if tx.provider_name:
            lines.append("Provider: " + _code(tx.provider_name))
        if tx.amount is not None:
            lines.append("Amount: " + _code(f"{tx.amount:f} {tx.currency or ''}"))
        if tx.transaction_reference:
            lines.append("Reference: " + _code(tx.transaction_reference))
        check = evidence.extraction.date_check
        note = _DATE_NOTE.get(check) if check else None
        when = tx.transaction_date.isoformat() if tx.transaction_date else tx.original_datetime_text
        if when:
            lines.append("Date: " + _code(when) + (f" ({note})" if note else ""))
    if len(lines) == 1:
        lines.append("Not available.")
    lines.append("Visual review: " + _VERDICT[evidence.visual.status])
    return "\n".join(lines)


def _provenance(evidence: ProvenanceEvidence) -> str:
    lines = ["<b>Provenance evidence</b>", _PROVENANCE[evidence.state]]
    if evidence.signer:
        lines.append("Signed by: " + _code(evidence.signer))
    return "\n".join(lines)


def _model(evidence: ClassifierEvidence) -> str:
    lines = ["<b>Experimental model</b>", _SIGNAL[evidence.signal]]
    if evidence.raw_score is not None:
        lines.append(
            f"Raw score {evidence.raw_score:+.2f}, threshold {evidence.publisher_threshold:+.2f}. "
            "This is not a probability."
        )
    lines.append("Not validated for payment receipts. It did not affect any result above.")
    return "\n".join(lines)


def render_origin_report(evidence: IndependentEvidence) -> Html:
    scope = evidence.provenance.scope
    origin = _SCOPE[scope] if scope else "❔ <b>Not established.</b> AI use cannot be ruled out."
    text = "\n\n".join(
        (
            _receipt(evidence),
            "<b>AI-origin assessment</b>\n" + origin,
            _provenance(evidence.provenance),
            _model(evidence.classifier),
            "<b>Limitations</b>\n"
            "• Missing provenance does not mean a real photo or a real payment.\n"
            "• AI origin is not proof of fraud. A real image is not proof of payment.",
            "<b>Payment remains unverified.</b> "
            "Confirm the amount and reference in your bank or wallet app.",
        )
    )
    if utf16_length(text) > TELEGRAM_LIMIT:
        raise ValueError("Telegram message exceeds limit")
    return Html(text)
