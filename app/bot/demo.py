"""G5.8 restricted Telegram demonstration. Three pinned synthetic PNGs, never customer data.

Admission is by exact size and SHA-256 only, checked twice: after download and
again immediately before any bytes reach the provider. Each pinned sample may
be dispatched at most once, ever: a durable reservation is written before the
dispatch, so a crash, cancellation or restart can never repeat it. Every reply
shows the real G5.6-v3 assessment of the real provider response. No result is
predicted, substituted or hard-coded, and the sample identity never reaches
the assessment (the provider and policy see a neutral file name).
"""

import fcntl
import hashlib
import json
import os
import stat
from collections.abc import Callable, Iterator
from contextlib import AbstractAsyncContextManager, contextmanager
from dataclasses import dataclass
from pathlib import Path

import httpx
from telegram import Bot, Document, Message

from app.bot import messages
from app.bot.download import _transfer
from app.bot.submission import _select, send_reply
from app.config import AppSettings
from app.errors import ProcessingError
from app.errors import ProcessingErrorCode as Code
from app.providers.base import AIProvider
from app.schemas.document import ReceiptDocument
from app.schemas.enums import DocumentFormat
from app.schemas.provider import ProviderAnalysis
from app.services.assessment import POLICY_V3, ReceiptAssessmentService
from app.services.file_inspection import ReceiptUpload, has_pdf_signature

RUN = "G5.8-DEMO"
MAX_PER_SESSION = 3
MANIFEST_SHA = "21ebcb8d40af4b4c1eec4c7a04e1edcb7ecddf8aeb070fe136df4e27450c5397"


@dataclass(frozen=True, slots=True)
class Pin:
    sample_id: str
    file_name: str
    size: int
    sha256: str


# Resolved from the G5.1-R1 manifest (evaluations/g5.1-r1.json, digest above).
PINS = (
    Pin(
        "f02-modified",
        "f02-modified.png",
        38_545,
        "84e622be3a11927d9092c51350ee5cfcd4cda08b2368f02006daf4a0dd37dae3",
    ),
    Pin(
        "f04-clean",
        "f04-clean.png",
        71_158,
        "00d69d05365897d72c8c50eccef6ccf207031b0511f9d401a482f5393e92ab44",
    ),
    Pin(
        "f04-low_quality",
        "f04-low_quality.png",
        116_788,
        "6dc7bb13c5fd4415c01b2732a22c7ecd72a92b2e3f2c187024395614a4e47100",
    ),
)
LARGEST = max(p.size for p in PINS)
# Provider outcomes that leave the session usable. Anything else ends it.
_INDEPENDENT = frozenset(
    {
        Code.PROVIDER_TIMEOUT,
        Code.PROVIDER_UNAVAILABLE,
        Code.PROVIDER_RATE_LIMITED,
        Code.PROVIDER_RESPONSE_TOO_LARGE,
        Code.INVALID_PROVIDER_OUTPUT,
    }
)


def identify(data: bytes) -> Pin | None:
    """Return the pin whose exact bytes these are. Size first, then SHA-256."""
    sizes = [p for p in PINS if p.size == len(data)]
    if not sizes:
        return None
    digest = hashlib.sha256(data).hexdigest()
    return next((p for p in sizes if p.sha256 == digest), None)


class AttemptLedger:
    """Durable, exclusive per-sample reservations. Entries are never removed or rewritten."""

    def __init__(self, folder: Path) -> None:
        folder.mkdir(mode=0o700, exist_ok=True)
        info = folder.lstat()
        if not stat.S_ISDIR(info.st_mode) or stat.S_IMODE(info.st_mode) & 0o077:
            raise ProcessingError(Code.INTERNAL_ERROR)
        self._folder = folder
        names = {f"{p.sample_id}.json" for p in PINS} | {
            f"{p.sample_id}.outcome.json" for p in PINS
        }
        for path in folder.iterdir():
            if path.name not in names | {"run.lock"}:
                raise ProcessingError(Code.INTERNAL_ERROR)

    @staticmethod
    def peek(folder: Path) -> frozenset[str]:
        """Read-only view for offline checks. Creates nothing."""
        if not folder.is_dir():
            return frozenset()
        return frozenset(p.sample_id for p in PINS if (folder / f"{p.sample_id}.json").exists())

    @contextmanager
    def locked(self) -> Iterator[None]:
        """One process per ledger. The kernel releases the lock on any exit."""
        descriptor = os.open(
            self._folder / "run.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600
        )
        try:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ProcessingError(Code.INTERNAL_ERROR) from None
            yield
        finally:
            os.close(descriptor)

    def spent(self) -> frozenset[str]:
        return frozenset(
            p.sample_id for p in PINS if (self._folder / f"{p.sample_id}.json").exists()
        )

    def _create(self, name: str, record: dict[str, object]) -> None:
        path = self._folder / name
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            file.write(json.dumps(record, sort_keys=True) + "\n")
            file.flush()
            os.fsync(file.fileno())
        directory = os.open(self._folder, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)

    def reserve(self, pin: Pin) -> None:
        """Raise FileExistsError if this sample was ever reserved."""
        self._create(
            f"{pin.sample_id}.json",
            {
                "run": RUN,
                "sample_id": pin.sample_id,
                "sha256": pin.sha256,
                "extraction": "extraction-v3",
                "policy": POLICY_V3,
            },
        )

    def record(self, pin: Pin, outcome: str, reason: str | None) -> None:
        """Value-free outcome label only. Never provider text or extracted values."""
        self._create(
            f"{pin.sample_id}.outcome.json",
            {"run": RUN, "sample_id": pin.sample_id, "outcome": outcome, "reason": reason},
        )


type ProviderFactory = Callable[[], AbstractAsyncContextManager[AIProvider]]


class _PinnedOneShot:
    """Recheck the exact bytes, then open one single-request provider for one call."""

    def __init__(self, factory: ProviderFactory) -> None:
        self._factory = factory
        self.opened = 0

    async def analyze(self, document: ReceiptDocument) -> ProviderAnalysis:
        if document.format is not DocumentFormat.PNG or identify(document.content) is None:
            raise ProcessingError(Code.INVALID_DOCUMENT)
        if self.opened >= MAX_PER_SESSION:
            raise ProcessingError(Code.INTERNAL_ERROR)
        self.opened += 1
        async with self._factory() as provider:
            return await provider.analyze(document)


class PinnedDemo:
    """One event loop, monotonic update IDs, at most three admitted assessments."""

    def __init__(
        self,
        settings: AppSettings,
        provider_factory: ProviderFactory,
        file_transport: Callable[[], httpx.AsyncBaseTransport],
        ledger: AttemptLedger,
    ) -> None:
        self.settings = settings
        self._provider = _PinnedOneShot(provider_factory)
        self._service = ReceiptAssessmentService(self._provider, settings, POLICY_V3)
        self._file_transport = file_transport
        self._ledger = ledger
        self._last_id = -1
        self._active = False
        self.attempts = 0
        self.failed = False

    @property
    def dispatches(self) -> int:
        return self._provider.opened

    @property
    def done(self) -> bool:
        return self.attempts >= MAX_PER_SESSION or len(self._ledger.spent()) == len(PINS)

    async def handle(self, bot: Bot, update_id: int, message: Message) -> None:
        if self.failed or update_id <= self._last_id:
            return
        self._last_id = update_id
        chat = message.chat.id
        if self.done:
            await bot.send_message(chat_id=chat, text=messages.DEMO_SPENT)
        elif message.effective_attachment is None:
            if message.text in messages.COMMANDS:
                await send_reply(bot, chat, messages.DEMO_HELP)
        elif self._active:
            await bot.send_message(chat_id=chat, text=messages.BUSY)
        else:
            self._active = True
            try:
                reply = await self._submit(bot, message)
                await send_reply(bot, chat, reply)
            finally:
                self._active = False

    def _usage(self) -> str:
        left = len(PINS) - len(self._ledger.spent())
        return messages.demo_usage(self.attempts, MAX_PER_SESSION, left)

    async def _submit(self, bot: Bot, message: Message) -> str:
        try:
            doc = _select(message, self.settings)
        except ProcessingError as exc:
            return messages.PDF if exc.code is Code.PDF_UNAVAILABLE else messages.DEMO_REJECTED
        if (
            not isinstance(doc, Document)
            or message.text is not None
            or message.caption is not None
            or doc.file_name not in {p.file_name for p in PINS}
            or (doc.mime_type or "").lower() not in ("", "image/png", "application/octet-stream")
            or doc.file_size not in (None, *(p.size for p in PINS))
        ):
            return messages.DEMO_REJECTED
        try:
            data = await _transfer(
                self._file_transport,
                self.settings.require_telegram_bot_token(),
                doc.file_id,
                doc.file_size,
                min(LARGEST, self.settings.max_file_size_bytes),
            )
        except ProcessingError as exc:
            if exc.code is Code.FILE_TOO_LARGE:
                return messages.DEMO_REJECTED
            self.failed = True
            return messages.DOWNLOAD_FAILED
        if has_pdf_signature(data):
            return messages.PDF
        pin = identify(data)
        if pin is None or pin.file_name != doc.file_name:
            return messages.DEMO_REJECTED
        if pin.sample_id in self._ledger.spent():
            return messages.DEMO_DUPLICATE

        # Admission closes before any await: durable reservation, then one dispatch.
        try:
            self._ledger.reserve(pin)
        except FileExistsError:
            return messages.DEMO_DUPLICATE
        self.attempts += 1
        await bot.send_message(chat_id=message.chat.id, text=messages.PROCESSING)
        try:
            # Neutral name: the sample identity never reaches the provider or the policy.
            result = await self._service.assess(ReceiptUpload(data, "receipt.png", "image/png"))
        except ProcessingError as exc:
            self._ledger.record(pin, exc.code.value, None)
            if exc.code not in _INDEPENDENT:
                self.failed = True
            return messages.Html(
                messages.PROVIDER_FAILED
                + "\n\n"
                + messages.DEMO_FOOTER
                + " · "
                + messages.DEMO_NOT_RETRIED
                + "\n"
                + self._usage()
            )
        reason = result.reason.value if result.reason else None
        self._ledger.record(pin, result.status.value, reason)
        return messages.Html(
            messages.assessment_text(result) + "\n\n" + messages.DEMO_FOOTER + "\n" + self._usage()
        )
