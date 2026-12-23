"""English G5.12 report. The image finding, the receipt review and payment stay separate."""

import html

from app.bot.bilingual import TELEGRAM_LIMIT, Html, clean, utf16_length
from app.bot.explain import _FOOTER_RESERVE, MAX_EVIDENCE_LINES, _details, _findings, _reason
from app.schemas.combined import CombinedAssessment, Finding, ImageOrigin
from app.schemas.enums import AssessmentStatus
from app.schemas.origin import ProvenanceState

_TITLE = {
    Finding.AI_GENERATED_IMAGE: "🔴 AI-generated image detected",
    Finding.SUSPICIOUS_RECEIPT: "🔴 Suspicious receipt",
    Finding.AI_INVOLVEMENT: "🟠 AI involvement confirmed, review needed",
    Finding.INCONCLUSIVE: "🟡 Inconclusive",
    Finding.NO_VISIBLE_IRREGULARITIES: "⚪ No visible irregularities found",
    Finding.ANALYSIS_UNAVAILABLE: "⚪ Receipt analysis unavailable",
}
_ORIGIN = {
    ImageOrigin.AI_GENERATED: "Verified content provenance",
    ImageOrigin.AI_EDITED: "Image origin: AI editing or involvement, verified",
    ImageOrigin.CREDENTIAL_WITHOUT_AI_STATEMENT: (
        "Image origin: Credential verified, AI use not stated"
    ),
    ImageOrigin.UNKNOWN: "Image origin: Unknown",
    ImageOrigin.CHECK_UNAVAILABLE: "Image origin: Provenance check unavailable",
}
_PROVENANCE = {
    ProvenanceState.VERIFIED_PROVENANCE_OTHER: (
        "The image has a valid credential that does not mention AI. AI use is not ruled out."
    ),
    ProvenanceState.UNTRUSTED_PROVENANCE: (
        "The image has a credential, but its signer is not trusted. It was not used."
    ),
    ProvenanceState.INVALID_PROVENANCE: (
        "The image has a credential, but it could not be validated for this file. It was not used."
    ),
    ProvenanceState.NO_PROVENANCE: (
        "The image has no content credential. This is common and proves nothing."
    ),
    ProvenanceState.CHECK_UNAVAILABLE: (
        "The provenance check did not complete, so the image origin was not checked."
    ),
}
_WALLET = "Confirm the amount and reference in your bank or wallet app."
_ACTION = {
    Finding.AI_GENERATED_IMAGE: "Do not rely on this image as proof of payment. " + _WALLET,
    Finding.SUSPICIOUS_RECEIPT: "Hold the order. Check your bank or wallet app directly.",
    Finding.AI_INVOLVEMENT: "Ask how the image was edited. " + _WALLET,
    Finding.INCONCLUSIVE: "Ask for a clearer image or check your bank or wallet app.",
    Finding.NO_VISIBLE_IRREGULARITIES: _WALLET,
    Finding.ANALYSIS_UNAVAILABLE: "Check the transaction directly in your bank or wallet app.",
}
_NOT_READ = "Not available. The receipt could not be read this time."


def _origin_lines(result: CombinedAssessment) -> list[str]:
    evidence = result.provenance
    if result.origin is ImageOrigin.AI_GENERATED:
        lines = ["Verified AI-generation provenance."]
    elif result.origin is ImageOrigin.AI_EDITED:
        lines = [
            "Verified provenance shows AI editing or involvement. "
            "It does not show which details changed."
        ]
    else:
        lines = [_PROVENANCE[evidence.state]]
    if evidence.signer and (signer := clean(evidence.signer)):
        lines.append(f"Credential signer: <code>{html.escape(signer, quote=False)}</code>")
    return lines


def _review_lines(result: CombinedAssessment) -> list[str]:
    receipt = result.receipt
    if receipt is None:
        return ["The receipt review did not complete. The provenance check is separate."]
    if receipt.status is AssessmentStatus.NO_OBVIOUS_ANOMALIES:
        return [
            "Limited visual check: no visible irregularities. This is not proof of authenticity."
        ]
    reason = _reason(receipt)
    return [f"Receipt review: {reason}"] if reason else []


def render_combined(result: CombinedAssessment) -> Html:
    receipt = result.receipt
    details = _details(receipt) if receipt else [_NOT_READ]
    findings = _findings(receipt) if receipt else []
    findings = [line.replace("AI observation: ", "Visual observation: ", 1) for line in findings]
    shown = findings[:MAX_EVIDENCE_LINES]
    closing = "<b>Payment remains unverified.</b>"
    if result.origin in (ImageOrigin.AI_GENERATED, ImageOrigin.AI_EDITED):
        closing += " This finding is about the image, not about whether a payment was made."
    else:
        closing += " Image checks can miss edits or AI-generated images."
    while True:
        analysis = _origin_lines(result) + _review_lines(result) + shown
        if len(shown) < len(findings):
            hidden = len(findings) - len(shown)
            analysis.append(f"{hidden} more finding" + ("s" if hidden != 1 else ""))
        sections = [f"<b>{_TITLE[result.finding]}</b>\n{_ORIGIN[result.origin]}"]
        if details:
            sections.append("<b>Receipt details</b>\n" + "\n".join(details))
        sections += [
            "<b>Analysis</b>\n" + "\n".join("• " + line for line in analysis),
            "<b>Recommended action</b>\n" + _ACTION[result.finding],
            closing,
        ]
        text = "\n\n".join(sections)
        if utf16_length(text) <= TELEGRAM_LIMIT - _FOOTER_RESERVE:
            return Html(text)
        if not shown:
            raise ValueError("Telegram message exceeds limit")
        shown.pop()
