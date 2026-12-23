"""Private G5.9 Telegram admission for one owner-reviewed JPEG."""

import asyncio
from collections.abc import Callable

import httpx
from telegram import Bot, Document, Message

from app.bot import messages
from app.bot.download import _transfer
from app.bot.submission import _select, send_reply
from app.config import AppSettings
from app.errors import ProcessingError, ProcessingErrorCode
from app.kbzpay_records import MIME, NAME, Pin, Records, evaluate
from app.providers.base import AIProvider
from app.schemas.analysis import AnalysisResult
from app.schemas.document import ReceiptDocument
from app.schemas.enums import DocumentFormat
from app.schemas.provider import ProviderAnalysis
from app.services.assessment import POLICY_V3, ReceiptAssessmentService
from app.services.file_inspection import ReceiptUpload

_HELP = messages.Html(
    "<b>Restricted receipt evaluation</b>\n\n"
    "Send only the approved redacted JPEG as a file without a caption. "
    "One check in five minutes. Verify payment independently in your bank or wallet app."
)
_REJECT = "Only the approved redacted JPEG document is accepted. No assessment was performed."
_FOOTER = "\n\nRestricted evaluation · 1/1 check used · No retries."


class OneJPEG:
    format = DocumentFormat.JPEG

    def __init__(self, provider: AIProvider, pin: Pin, deadline: float, records: Records):
        self.provider = provider
        self.pin = pin
        self.records = records
        self.deadline = deadline
        self.used = False
        self.claims: ProviderAnalysis | None = None

    async def analyze(self, document: ReceiptDocument) -> ProviderAnalysis:
        if (
            self.used
            or asyncio.get_running_loop().time() >= self.deadline
            or document.format is not self.format
            or not self.pin.matches(document.content)
        ):
            raise ProcessingError(ProcessingErrorCode.INVALID_DOCUMENT)
        self.records.require_reservation(self.pin)
        self.used = True
        self.claims = ProviderAnalysis.model_validate(
            await self.provider.analyze(self.outgoing(document))
        )
        return self.claims

    def outgoing(self, document: ReceiptDocument) -> ReceiptDocument:
        """The document handed to the provider. Approved bytes, unchanged by default."""
        return document


class KBZPayTrial:
    """One approved file, one check. Subclasses replace only the fixed session labels."""

    name = NAME
    mime = MIME
    neutral_name = "receipt.jpeg"
    policy = POLICY_V3
    help = _HELP
    reject = _REJECT

    def __init__(
        self,
        settings: AppSettings,
        provider: OneJPEG,
        files: Callable[[], httpx.AsyncBaseTransport],
    ):
        self.settings = settings
        self.provider = provider
        self.service = ReceiptAssessmentService(provider, settings, self.policy)
        self.files = files
        self.records = provider.records
        self.failed = self.done = self.active = False
        self.last_id = -1

    def evaluate(self, claims: ProviderAnalysis, result: AnalysisResult) -> dict[str, object]:
        return evaluate(claims, result)

    async def handle(self, bot: Bot, update_id: int, message: Message) -> None:
        if self.failed or self.done or self.active or update_id <= self.last_id:
            return
        self.last_id = update_id
        if message.effective_attachment is None:
            if message.text in messages.COMMANDS:
                await send_reply(bot, message.chat.id, self.help)
            return
        self.active = True
        try:
            reply = await self._submit(bot, message)
            await send_reply(bot, message.chat.id, reply)
        finally:
            self.active = False

    async def _submit(self, bot: Bot, message: Message) -> str:
        try:
            doc = _select(message, self.settings)
        except ProcessingError:
            return self.reject
        pin = self.provider.pin
        if (
            not isinstance(doc, Document)
            or message.caption is not None
            or message.text is not None
            or message.media_group_id is not None
            or doc.file_name != self.name
            or doc.mime_type != self.mime
            or type(doc.file_size) is not int
            or doc.file_size != pin.size
        ):
            return self.reject
        try:
            data = await _transfer(
                self.files,
                self.settings.require_telegram_bot_token(),
                doc.file_id,
                doc.file_size,
                pin.size,
            )
        except ProcessingError:
            self.failed = True
            return messages.DOWNLOAD_FAILED
        if not pin.matches(data):
            return self.reject

        # Spend before the first acknowledgement. Even a lost reply cannot permit replay.
        self.records.reserve(pin)
        self.done = True
        await bot.send_message(chat_id=message.chat.id, text=messages.PROCESSING)
        try:
            result = await self.service.assess(ReceiptUpload(data, self.neutral_name, self.mime))
        except ProcessingError as exc:
            self.records.outcome({"error": exc.code.value, "assessment": None})
            self.failed = True
            return messages.Html(messages.PROVIDER_FAILED + _FOOTER)
        if self.provider.claims is None:
            raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)
        self.records.outcome(self.evaluate(self.provider.claims, result))
        return messages.Html(messages.assessment_text(result) + _FOOTER)
