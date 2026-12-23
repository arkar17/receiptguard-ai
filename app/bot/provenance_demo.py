"""G5.12 demo Telegram admission. Two approved documents, one check each, no retries."""

import asyncio
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager

import httpx
from telegram import Bot, Document, Message

from app.bot import messages
from app.bot.combined_report import render_combined
from app.bot.demo import _INDEPENDENT
from app.bot.download import _transfer
from app.bot.submission import _select, send_reply
from app.config import AppSettings
from app.errors import ProcessingError, ProcessingErrorCode
from app.origin.provenance import ProvenanceInspector
from app.provenance_demo_records import DemoRecords, Sample
from app.providers.base import AIProvider
from app.schemas.document import ReceiptDocument
from app.schemas.provider import ProviderAnalysis
from app.services.combined import CombinedAssessmentService
from app.services.file_inspection import ReceiptUpload

# Do not spend a check that the session deadline would probably cut off.
MIN_SECONDS = 60
HELP = messages.Html(
    "<b>ReceiptGuard AI · Restricted demo</b>\n\n"
    "Send one of the two approved images as a file, without a caption. "
    "Each image can be checked once.\n\n"
    "Photos and other files are refused. Always verify payment in your bank or wallet app."
)
REJECTED = (
    "Only the two approved images are accepted, sent as a file without a caption. "
    "Nothing was analysed."
)
DUPLICATE = "This image has already used its check. It will not be sent again."
LATE = "The session is about to end. Nothing was analysed and no check was used."

type ProviderFactory = Callable[[Sample], AbstractAsyncContextManager[AIProvider]]


class ApprovedOnce:
    """Recheck bytes, reservation and time, then make one request for one sample."""

    def __init__(self, factory: ProviderFactory, records: DemoRecords, deadline: float) -> None:
        self._factory = factory
        self._records = records
        self._deadline = deadline
        self._used: set[str] = set()
        self.claims: ProviderAnalysis | None = None

    async def analyze(self, document: ReceiptDocument) -> ProviderAnalysis:
        self.claims = None
        sample = next((s for s in self._records.samples() if s.pin.matches(document.content)), None)
        if (
            sample is None
            or sample.key in self._used
            or document.format is not sample.format
            or asyncio.get_running_loop().time() >= self._deadline
        ):
            raise ProcessingError(ProcessingErrorCode.INVALID_DOCUMENT)
        self._records.require_sample(sample)
        self._used.add(sample.key)
        prepared = ReceiptDocument(
            document_id=document.document_id,
            format=document.format,
            content=sample.outgoing(document.content),
        )
        async with self._factory(sample) as provider:
            self.claims = ProviderAnalysis.model_validate(await provider.analyze(prepared))
        return self.claims


class ProvenanceDemo:
    def __init__(
        self,
        settings: AppSettings,
        factory: ProviderFactory,
        files: Callable[[], httpx.AsyncBaseTransport],
        records: DemoRecords,
        deadline: float,
        inspector: ProvenanceInspector | None = None,
    ) -> None:
        self.settings = settings
        self._records = records
        self._samples = records.samples()
        self._deadline = deadline
        self._files = files
        self._provider = ApprovedOnce(factory, records, deadline)
        self._service = CombinedAssessmentService(self._provider, settings, inspector)
        self._active = False
        self._last_id = -1
        self.failed = False

    @property
    def done(self) -> bool:
        return len(self._records.spent()) == len(self._samples) and not self._active

    async def handle(self, bot: Bot, update_id: int, message: Message) -> None:
        if self.failed or self._active or self.done or update_id <= self._last_id:
            return
        self._last_id = update_id
        if message.effective_attachment is None:
            if message.text in messages.COMMANDS:
                await send_reply(bot, message.chat.id, HELP)
            return
        self._active = True
        try:
            await send_reply(bot, message.chat.id, await self._submit(bot, message))
        finally:
            self._active = False

    def _admit(self, message: Message) -> tuple[Sample, Document] | None:
        try:
            doc = _select(message, self.settings)
        except ProcessingError:
            return None
        if (
            not isinstance(doc, Document)
            or message.caption is not None
            or message.text is not None
            or message.media_group_id is not None
        ):
            return None
        for sample in self._samples:
            if (doc.file_name, doc.mime_type) == (sample.name, sample.mime) and (
                type(doc.file_size) is int and doc.file_size == sample.pin.size
            ):
                return sample, doc
        return None

    async def _submit(self, bot: Bot, message: Message) -> str:
        admitted = self._admit(message)
        if admitted is None:
            return REJECTED
        sample, doc = admitted
        if sample.key in self._records.spent():
            return DUPLICATE
        if self._deadline - asyncio.get_running_loop().time() < MIN_SECONDS:
            return LATE
        try:
            data = await _transfer(
                self._files,
                self.settings.require_telegram_bot_token(),
                doc.file_id,
                doc.file_size,
                sample.pin.size,
            )
        except ProcessingError:
            self.failed = True
            return messages.DOWNLOAD_FAILED
        if not sample.pin.matches(data):
            return REJECTED
        # Spend before the first acknowledgement. Even a lost reply cannot permit replay.
        try:
            self._records.reserve_sample(sample)
        except FileExistsError:
            return DUPLICATE
        try:
            await bot.send_message(chat_id=message.chat.id, text=messages.PROCESSING)
            upload = ReceiptUpload(data, sample.neutral_name, sample.mime)
            origin = await self._service.inspect_origin(upload)
            self._records.save_origin(sample, origin.sha256, origin.evidence)
            combined = await self._service.complete(upload, origin)
        except BaseException:
            self.failed = True
            self._records.save_review(sample, None, None)
            raise
        described = None
        if combined.receipt is not None:
            if self._provider.claims is None:
                raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)
            described = sample.describe(self._provider.claims, combined.receipt)
        self._records.save_review(sample, combined, described)
        if combined.receipt_failure and combined.receipt_failure not in _INDEPENDENT:
            self.failed = True  # Reply first, then stop. A local fault needs review.
        used = len(self._records.spent())
        footer = f"\n\nRestricted demo · {used}/{len(self._samples)} checks used · No retries"
        return messages.Html(render_combined(combined) + footer)
