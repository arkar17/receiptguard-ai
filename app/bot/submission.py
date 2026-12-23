"""Event-loop-local admission and offline receipt handling."""

import httpx
from telegram import Bot, Document, Message, PhotoSize
from telegram.constants import MessageAttachmentType, ParseMode

from app.bot import messages
from app.bot.combined_report import render_combined
from app.bot.download import TELEGRAM_LIMIT, check_size, download
from app.config import AppSettings
from app.errors import ProcessingError, ProcessingErrorCode
from app.origin.provenance import ProvenanceInspector
from app.providers.base import AIProvider
from app.services.combined import CombinedAssessmentService
from app.services.file_inspection import ReceiptUpload, has_pdf_signature

_ERRORS = {
    ProcessingErrorCode.UNSUPPORTED_FILE: messages.UNSUPPORTED,
    ProcessingErrorCode.PDF_UNAVAILABLE: messages.PDF,
    ProcessingErrorCode.FILE_TOO_LARGE: messages.TOO_LARGE,
    ProcessingErrorCode.INVALID_DOCUMENT: messages.INVALID,
}


async def send_reply(bot: Bot, chat_id: int, text: str) -> None:
    """Use HTML only for explicitly marked replies."""
    if isinstance(text, messages.Html):
        await bot.send_message(chat_id=chat_id, text=text, parse_mode=ParseMode.HTML)
    else:
        await bot.send_message(chat_id=chat_id, text=text)


def _select(message: Message, settings: AppSettings) -> Document | PhotoSize:
    if any(
        getattr(message, key)
        for key in MessageAttachmentType
        if key not in (MessageAttachmentType.PHOTO, MessageAttachmentType.DOCUMENT)
    ):
        raise ProcessingError(ProcessingErrorCode.UNSUPPORTED_FILE)
    doc = message.document
    if doc and not message.photo:
        name, mime = doc.file_name, doc.mime_type
        if (name is not None and type(name) is not str) or (
            mime is not None and type(mime) is not str
        ):
            raise ProcessingError(ProcessingErrorCode.INVALID_DOCUMENT)
        suffix = name.strip().lower() if name else ""
        kind = mime.partition(";")[0].strip().lower() if mime else ""
        if suffix.endswith(".pdf") or kind in ("application/pdf", "application/x-pdf"):
            raise ProcessingError(ProcessingErrorCode.PDF_UNAVAILABLE)
        if (name and not suffix.endswith((".png", ".jpg", ".jpeg"))) or kind not in (
            "",
            "application/octet-stream",
            "image/png",
            "image/jpeg",
        ):
            raise ProcessingError(ProcessingErrorCode.UNSUPPORTED_FILE)
        return doc
    if message.photo and doc is None:
        for item in message.photo:
            if any(type(n) is not int or n <= 0 for n in (item.width, item.height)):
                raise ProcessingError(ProcessingErrorCode.INVALID_DOCUMENT)
        # First in wire order resolves exact ties. Never downgrade on failure.
        best = max(message.photo, key=lambda p: (p.width * p.height, p.width, p.height))
        if (
            best.width > settings.max_image_width
            or best.height > settings.max_image_height
            or best.width * best.height > settings.max_image_pixels
        ):
            raise ProcessingError(ProcessingErrorCode.FILE_TOO_LARGE)
        return best
    raise ProcessingError(ProcessingErrorCode.UNSUPPORTED_FILE)


class OfflineSubmissions:
    """One instance per bot on a single event loop. No waiting list."""

    def __init__(
        self,
        settings: AppSettings,
        provider: AIProvider,
        transport: httpx.MockTransport,
        inspector: ProvenanceInspector | None = None,
    ):
        self._settings = settings
        # G5.12: provenance on the original bytes, then the unchanged G5.10-v4 review.
        self._service = CombinedAssessmentService(provider, settings, inspector)
        self._transport = transport
        self._limit = min(settings.max_file_size_bytes, TELEGRAM_LIMIT)
        self._active: set[int] = set()

    async def handle(self, bot: Bot, message: Message) -> None:
        user = message.chat.id  # Gateway requires the sender and private chat IDs to match.
        if user in self._active or len(self._active) >= self._settings.max_concurrent_analyses:
            await bot.send_message(chat_id=user, text=messages.BUSY)
            return
        self._active.add(user)
        try:
            text = await self._process(bot, message)
            await send_reply(bot, user, text)
        finally:
            self._active.remove(user)

    async def _process(self, bot: Bot, message: Message) -> str:
        try:
            media = _select(message, self._settings)
            check_size(media.file_size, self._limit)
        except ProcessingError as exc:
            return _ERRORS[exc.code]

        await bot.send_message(chat_id=message.chat.id, text=messages.PROCESSING)
        try:
            data = await download(
                self._transport,
                self._settings.require_telegram_bot_token(),
                media.file_id,
                media.file_size,
                self._limit,
            )
        except ProcessingError as exc:
            return _ERRORS.get(exc.code, messages.DOWNLOAD_FAILED)
        if has_pdf_signature(data):
            return messages.PDF
        upload = (
            ReceiptUpload(data, media.file_name, media.mime_type)
            if isinstance(media, Document)
            else ReceiptUpload(data)
        )
        try:
            result = await self._service.assess(upload)
        except ProcessingError as exc:
            return _ERRORS.get(exc.code, messages.PROVIDER_FAILED)
        return render_combined(result)
