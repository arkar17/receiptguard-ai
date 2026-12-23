"""Single-session synthetic gate. Never shared with the general offline adapter."""

import hashlib
from collections.abc import Callable

import httpx
from telegram import Bot, Document, Message

from app.bot import messages
from app.bot.download import _transfer
from app.bot.submission import _select, send_reply
from app.config import AppSettings
from app.errors import ProcessingError, ProcessingErrorCode
from app.gemini_experiment import _DIGEST
from app.providers.base import AIProvider
from app.schemas.document import ReceiptDocument
from app.schemas.enums import DocumentFormat
from app.schemas.provider import ProviderAnalysis
from app.services.assessment import ReceiptAssessmentService
from app.services.file_inspection import ReceiptUpload, has_pdf_signature

SIZE = 41_327


def matches(data: bytes) -> bool:
    return len(data) == SIZE and hashlib.sha256(data).hexdigest() == _DIGEST


class _PinnedProvider:
    """Recheck immediately before handing any bytes to the SDK."""

    def __init__(self, provider: AIProvider) -> None:
        self._provider = provider

    async def analyze(self, document: ReceiptDocument) -> ProviderAnalysis:
        if document.format is not DocumentFormat.PNG or not matches(document.content):
            raise ProcessingError(ProcessingErrorCode.INVALID_DOCUMENT)
        return await self._provider.analyze(document)


class SyntheticTrial:
    """One event loop, monotonic update IDs and one admitted assessment."""

    def __init__(
        self,
        settings: AppSettings,
        provider: AIProvider,
        file_transport: Callable[[], httpx.AsyncBaseTransport],
    ) -> None:
        self.settings = settings
        self._service = ReceiptAssessmentService(_PinnedProvider(provider), settings)
        self._file_transport = file_transport
        self._last_id = -1
        self._active = False
        self.claimed = False
        self.failed = False

    async def handle(self, bot: Bot, update_id: int, message: Message) -> None:
        if self.failed or update_id <= self._last_id:
            return
        self._last_id = update_id
        chat = message.chat.id
        if self.claimed:
            await bot.send_message(chat_id=chat, text=messages.TRIAL_SPENT)
        elif message.effective_attachment is None:
            if message.text in messages.COMMANDS:
                await send_reply(bot, chat, messages.TRIAL_HELP)
        elif self._active:
            await bot.send_message(chat_id=chat, text=messages.BUSY)
        else:
            self._active = True
            try:
                reply = await self._submit(bot, message)
                await send_reply(bot, chat, reply)
            finally:
                self._active = False

    async def _submit(self, bot: Bot, message: Message) -> str:
        try:
            doc = _select(message, self.settings)
        except ProcessingError as exc:
            if exc.code is ProcessingErrorCode.PDF_UNAVAILABLE:
                return messages.PDF
            return messages.TRIAL_REJECTED
        if (
            not isinstance(doc, Document)
            or message.text is not None
            or not doc.file_name
            or not doc.file_name.lower().endswith(".png")
            or (doc.mime_type or "").lower() not in ("", "image/png", "application/octet-stream")
            or doc.file_size not in (None, SIZE)
        ):
            return messages.TRIAL_REJECTED
        try:
            data = await _transfer(
                self._file_transport,
                self.settings.require_telegram_bot_token(),
                doc.file_id,
                doc.file_size,
                min(SIZE, self.settings.max_file_size_bytes),
            )
        except ProcessingError as exc:
            if exc.code is ProcessingErrorCode.FILE_TOO_LARGE:
                return messages.TRIAL_REJECTED
            self.failed = True
            return messages.DOWNLOAD_FAILED
        if has_pdf_signature(data):
            return messages.PDF
        if not matches(data):
            return messages.TRIAL_REJECTED

        # Admission closes before any await. Only BoundedTransport spends the HTTP budget.
        self.claimed = True
        await bot.send_message(chat_id=message.chat.id, text=messages.PROCESSING)
        try:
            result = await self._service.assess(ReceiptUpload(data, doc.file_name, doc.mime_type))
        except ProcessingError as exc:
            self.failed = True
            if exc.code is ProcessingErrorCode.INVALID_DOCUMENT:
                return messages.TRIAL_REJECTED
            return messages.Html(messages.PROVIDER_FAILED + "\n\n" + messages.TRIAL_SPENT)
        # The pinned G4.3.2 trial keeps the G4.0-v1 policy.
        return messages.Html(messages.assessment_text(result) + "\n" + messages.TRIAL_SPENT)
