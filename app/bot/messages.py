"""Current English Telegram interface. Historical translations live in bilingual_messages."""

from types import MappingProxyType

from app.bot.explain import Html as Html
from app.bot.explain import render_assessment

assessment_text = render_assessment

_START = Html(
    "<b>Welcome to ReceiptGuard AI</b>\n\n"
    "Review receipt details and look for warning signs. "
    "Always confirm payment in your bank or wallet app.\n\n"
    "Restricted development mode. Please do not send receipts. Use /help for commands."
)
_HELP = Html(
    "<b>ReceiptGuard AI help</b>\n\n"
    "/start — Introduction\n/help — Commands and limits\n/status — Availability\n\n"
    "Receipt submissions are disabled. PDF processing is unavailable.\n"
    "Confirm payment independently in your bank or wallet app."
)
_STATUS = Html(
    "<b>Restricted development mode</b>\n\n"
    "Receipt submissions are disabled. PDF processing is unavailable.\n"
    "ReceiptGuard cannot verify payments. Check your bank or wallet app independently."
)
COMMANDS = MappingProxyType({"/start": _START, "/help": _HELP, "/status": _STATUS})

PROCESSING = "🔎 Reviewing the receipt…"
BUSY = "A review is in progress. Please wait."
UNSUPPORTED = "Unsupported file. Only PNG and JPEG images are supported."
PDF = "PDF processing is unavailable. No assessment was performed."
TOO_LARGE = "The image exceeds the size limit. No assessment was performed."
INVALID = "The image or file details are invalid. No assessment was performed."


def _unavailable(reason: str) -> Html:
    return Html(
        "<b>⚪ Analysis unavailable</b>\n\n"
        f"{reason} No assessment was performed.\n\n"
        "<b>Recommended action</b>\nCheck the transaction directly in your bank or wallet app.\n\n"
        "<b>Payment remains unverified.</b>"
    )


DOWNLOAD_FAILED = _unavailable("The image could not be downloaded.")
PROVIDER_FAILED = _unavailable("The service could not complete the review.")

TRIAL_HELP = Html(
    "<b>ReceiptGuard AI · Synthetic test</b>\n\n"
    "Send the approved PNG as a document. Photos, PDFs and customer receipts are excluded.\n"
    "One check only. Verify payment independently in your bank or wallet app."
)
TRIAL_REJECTED = "Only the approved synthetic PNG document is accepted. No analysis was run."
TRIAL_SPENT = "Synthetic test complete. No checks remaining."

DEMO_HELP = Html(
    "<b>ReceiptGuard AI · Synthetic demo</b>\n\n"
    "Send one approved PNG as a file without a caption. "
    "Each of the three test receipts can be checked once.\n\n"
    "No photos, PDFs or customer receipts. Always verify payment in your bank or wallet app."
)
DEMO_REJECTED = "Only approved synthetic PNG files are accepted. Nothing was sent for analysis."
DEMO_DUPLICATE = "This demo receipt has already used its check. It will not be sent again."
DEMO_NOT_RETRIED = "No retry for this receipt."
DEMO_SPENT = "Demo complete. No checks remaining."
DEMO_FOOTER = "🧪 Demo · Synthetic receipt"


def demo_usage(used: int, limit: int, left: int) -> str:
    return f"Session checks used: {used}/{limit} · Receipts left: {left}"
