"""G5.10 Telegram admission for the one pinned fictional PNG. Reuses the G5.9 trial."""

from app.bot import messages
from app.bot.kbzpay import KBZPayTrial, OneJPEG
from app.errors import ProcessingError, ProcessingErrorCode
from app.generated_records import MIME, NAME, PNGPin, observed, outgoing
from app.schemas.analysis import AnalysisResult
from app.schemas.document import ReceiptDocument
from app.schemas.enums import DocumentFormat
from app.schemas.provider import ProviderAnalysis
from app.services.assessment import POLICY_V4


class OnePNG(OneJPEG):
    format = DocumentFormat.PNG

    def outgoing(self, document: ReceiptDocument) -> ReceiptDocument:
        if not isinstance(self.pin, PNGPin):
            raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)
        return ReceiptDocument(
            document_id=document.document_id,
            format=document.format,
            content=outgoing(self.pin, document.content),
        )


class GeneratedTrial(KBZPayTrial):
    name = NAME
    mime = MIME
    neutral_name = "receipt.png"
    policy = POLICY_V4
    help = messages.Html(
        "<b>Restricted receipt evaluation</b>\n\n"
        "Send only the approved test PNG as a file without a caption. "
        "One check in five minutes. Verify payment independently in your bank or wallet app."
    )
    reject = "Only the approved test PNG document is accepted. No assessment was performed."

    def evaluate(self, claims: ProviderAnalysis, result: AnalysisResult) -> dict[str, object]:
        return observed(claims, result)
