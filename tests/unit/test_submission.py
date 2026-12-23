"""In-memory Telegram, file streams and provider. No sockets or customer fixtures."""

import asyncio
import json
import logging
import threading
import traceback
from collections.abc import AsyncIterator
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from app.bot import messages
from app.bot.application import TelegramCommands
from app.bot.download import TELEGRAM_LIMIT, download
from app.config import AppSettings
from app.errors import ProcessingError, ProcessingErrorCode
from app.schemas.enums import DocumentFormat
from app.schemas.origin import ProvenanceEvidence, ProvenanceState
from app.services.document_preparation import PreparedImage, prepare_document
from app.services.file_inspection import ReceiptUpload
from telegram import Update

from tests.unit.test_assessment import FLAG, TX, Recorder, claims, upload
from tests.unit.test_telegram import PRIVATE, TOKEN, Transport, assert_masked, message, update


class Stream(httpx.AsyncByteStream):
    def __init__(self, *chunks: bytes):
        self.chunks = chunks
        self.closed = False
        self.read = 0
        self.block = False
        self.started = asyncio.Event()

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self.chunks:
            self.read += 1
            self.started.set()
            if self.block:
                await asyncio.Event().wait()
            yield chunk

    async def aclose(self) -> None:
        self.closed = True


class Files(httpx.MockTransport):
    def __init__(self, *chunks: bytes):
        super().__init__(self.respond)
        self.info: dict[str, object] = {"file_path": "photos/file_1.jpg", "file_id": "best"}
        self.methods: list[str] = []
        self.headers: dict[str, str] = {}
        self.status = 200
        self.payload = Stream(*chunks)
        self.meta = Stream()
        self.error = ""

    async def respond(self, request: httpx.Request) -> httpx.Response:
        self.methods.append(request.method)
        if request.url.host != "api.telegram.org" or request.url.scheme != "https":
            pytest.fail("Unexpected destination")
        if request.headers["accept-encoding"] != "identity":
            pytest.fail("Unexpected encoding")
        if self.error == request.method:
            raise httpx.ConnectError(str(request.url) + PRIVATE) from ValueError(PRIVATE)
        if request.method == "POST":
            if request.content != b"file_id=best" or not request.url.path.endswith("/getFile"):
                pytest.fail("Wrong file selected")
            self.meta = Stream(json.dumps({"ok": True, "result": self.info}).encode())
            return httpx.Response(200, stream=self.meta)
        return httpx.Response(self.status, headers=self.headers, stream=self.payload)


@pytest.fixture(autouse=True)
def offline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN.get_secret_value())
    monkeypatch.setenv("ALLOWED_TELEGRAM_USER_IDS", "[1,2]")
    monkeypatch.setenv("MAX_CONCURRENT_ANALYSES", "1")


class Harness:
    def __init__(self, *chunks: bytes, provider: Recorder | None = None):
        self.api = Transport()
        self.updates = Transport()
        self.files = Files(*chunks)
        self.ai = provider or Recorder(claims())
        self.bot = TelegramCommands(
            request=self.api.adapter(),
            updates_request=self.updates.adapter(),
            offline_provider=self.ai,
            file_transport=self.files,
        )

    @property
    def texts(self) -> list[str]:
        return [fields["text"][0] for fields in self.api.replies]

    async def run(self, *items: Update) -> None:
        await self.bot.initialize()
        try:
            for item in items:
                await self.bot.process_update(item)
        finally:
            await self.bot.shutdown()


def attachment(user: int = 1, kind: str = "private", **media: object) -> dict[str, object]:
    item = message(chat={"type": kind, "id": user})
    item.update(media)
    item["from"] = {"id": user, "first_name": PRIVATE, "is_bot": False}
    del item["text"]
    return item


FILE = {"file_id": "best", "file_unique_id": "unique"}


def document(user: int = 1, /, **fields: object) -> Update:
    return update(message=attachment(user, document={**FILE, **fields}))


@pytest.mark.parametrize("fmt", ["PNG", "JPEG"])
def test_original(fmt: str, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    data = upload(fmt).content
    h = Harness(data[:7], data[7:])
    h.files.headers = {"Content-Length": str(len(data))}
    h.files.info["file_size"] = len(data)
    with caplog.at_level(logging.DEBUG):
        asyncio.run(
            h.run(
                document(
                    file_name=PRIVATE + "." + fmt,
                    mime_type="image/" + fmt.lower(),
                    file_size=len(data),
                )
            )
        )
    assert h.files.methods == ["POST", "GET"]
    assert h.files.meta.closed
    assert h.files.payload.closed
    assert h.ai.received.content == data
    assert h.ai.received.format is DocumentFormat(fmt)
    assert len(h.ai.document_ids) == 1
    assert h.texts[0] == messages.PROCESSING
    result = h.texts[1]
    for part in (
        "1200.00",
        "MMK",
        "0012",
        # G5.6-v3: a 6 x 3 image without provider or date cannot support "no indicators".
        "Inconclusive",
        "too small to review details",
        "unverified",
        "Recommended action",
    ):
        assert part in result
    assert_masked(caplog.text + result)
    assert sha256(data).hexdigest() not in result
    # Only the escaped assessment uses HTML. Acknowledgements stay plain text.
    assert "parse_mode" not in h.api.replies[0]
    assert h.api.replies[1]["parse_mode"] == ["HTML"]
    assert not h.updates.calls
    assert not list(tmp_path.iterdir())


def test_photo_selection() -> None:
    h = Harness(upload("JPEG").content)
    best = {**FILE, "width": 6, "height": 3}
    photos = [{**best, "file_id": "small", "width": 2}, best, {**best, "file_id": "tie"}]
    asyncio.run(h.run(update(message=attachment(photo=photos))))
    assert h.files.methods == ["POST", "GET"]
    assert len(h.ai.document_ids) == 1


def test_no_downgrade() -> None:
    h = Harness()
    small = {**FILE, "width": 2, "height": 2}
    photos = [small, {**small, "width": 9000}]
    asyncio.run(h.run(update(message=attachment(photo=photos))))
    assert h.texts == [messages.TOO_LARGE]
    assert not h.files.methods


def test_authorize_first() -> None:
    h = Harness()
    anonymous = attachment(document=FILE)
    del anonymous["from"]
    asyncio.run(
        h.run(
            document(3),
            update(message=attachment(kind="group", document=FILE)),
            update(channel_post=attachment(document=FILE)),
            update(message=anonymous),
            update(edited_message=attachment(document=FILE)),
        )
    )
    assert not h.texts
    assert not h.files.methods
    assert not h.ai.started.is_set()


@pytest.mark.parametrize(
    ("fields", "reply"),
    [
        ({"mime_type": "APPLICATION/PDF; x=y"}, messages.PDF),
        ({"file_name": "x.PDF"}, messages.PDF),
        ({"file_name": "x.gif"}, messages.UNSUPPORTED),
        ({"file_size": 10485761}, messages.TOO_LARGE),
        ({"file_size": -1}, messages.INVALID),
        ({"file_size": 0}, messages.INVALID),
        ({"file_size": True}, messages.INVALID),
        ({"file_size": "123"}, messages.INVALID),
    ],
)
def test_preflight(fields: dict[str, object], reply: str) -> None:
    h = Harness()
    asyncio.run(h.run(document(**fields)))
    assert h.texts == [reply]
    assert not h.files.methods
    assert not h.ai.document_ids


def test_unexpected_media() -> None:
    h = Harness()
    asyncio.run(h.run(update(message=attachment(audio={**FILE, "duration": 2}))))
    assert h.texts == [messages.UNSUPPORTED]
    assert not h.files.methods


@pytest.mark.parametrize(
    ("data", "reply"),
    [
        (b"%PDF-1.7", messages.PDF),
        (b"GIF89a", messages.UNSUPPORTED),
        (b"\xff\xd8\xffbad", messages.INVALID),
        (b"\x89PNG\r\n\x1a\nbad", messages.INVALID),
    ],
)
def test_content_authoritative(data: bytes, reply: str) -> None:
    h = Harness(data)
    asyncio.run(h.run(document(file_name="x.png")))
    assert h.texts == [messages.PROCESSING, reply]
    assert not h.ai.document_ids


@pytest.mark.parametrize(
    "path",
    [
        None,
        "",
        "/abs.jpg",
        "../escape",
        "photos/../x",
        "photos/%2e%2e/x",
        "https://other.invalid/a",
        "//other.invalid/a",
        "x/a?query",
        "x/a#fragment",
        "x/a\\b",
        "x/a\n",
        "x//a",
        "x/" + ("a" * 260),
    ],
)
def test_path(path: object) -> None:
    h = Harness()
    h.files.info["file_path"] = path
    asyncio.run(h.run(document()))
    assert h.texts[-1] == messages.DOWNLOAD_FAILED
    assert h.files.methods == ["POST"]
    assert h.files.meta.closed
    assert not h.ai.document_ids


@pytest.mark.parametrize(
    ("status", "headers"),
    [
        (302, {"Location": "https://other.invalid/"}),
        (404, {}),
        (206, {}),
        (200, {"content-length": "-1"}),
        (200, {"content-length": "1, 1"}),
        (200, {"content-length": "wrong"}),
        (200, {"content-length": "9"}),
        (200, {"content-length": "2"}),
        (200, {"content-encoding": "gzip"}),
        (200, {"content-range": "bytes 0-1/4"}),
        (200, {"transfer-encoding": "chunked", "content-length": "3"}),
    ],
)
def test_bad_responses(status: int, headers: dict[str, str]) -> None:
    h = Harness(b"abc")
    h.files.status = status
    h.files.headers = headers
    asyncio.run(h.run(document()))
    assert h.texts[-1] == messages.DOWNLOAD_FAILED
    assert h.files.methods == ["POST", "GET"]
    assert h.files.payload.closed
    assert not h.ai.document_ids


@pytest.mark.parametrize("configured", [1, 20])
def test_limits(configured: int) -> None:
    limit = AppSettings(max_file_size_mb=configured).max_file_size_bytes
    effective = min(limit, TELEGRAM_LIMIT)
    chunk = bytes(100000)
    count, tail = divmod(effective, len(chunk))
    data = [chunk] * count + [bytes(tail)]
    exact = Files(*data)
    assert len(asyncio.run(download(exact, TOKEN, "best", None, limit))) == effective
    over = Files(*data, b"x", b"never")
    with pytest.raises(ProcessingError) as caught:
        asyncio.run(download(over, TOKEN, "best", None, limit))
    assert caught.value.code is ProcessingErrorCode.FILE_TOO_LARGE
    assert over.payload.closed
    assert over.payload.read == len(data) + 1


def test_oversize_metadata_and_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAX_FILE_SIZE_MB", "20")
    h = Harness()
    h.files.info["file_size"] = TELEGRAM_LIMIT + 1
    asyncio.run(h.run(document()))
    assert h.files.methods == ["POST"]
    assert h.texts[-1] == messages.TOO_LARGE
    h = Harness(b"ignored")
    h.files.headers["content-length"] = str(TELEGRAM_LIMIT + 1)
    asyncio.run(h.run(document()))
    assert not h.files.payload.read
    assert h.files.payload.closed
    assert h.texts[-1] == messages.TOO_LARGE


@pytest.mark.parametrize("stage", ["POST", "GET"])
def test_sanitized_failure(stage: str, caplog: pytest.LogCaptureFixture) -> None:
    h = Harness()
    h.files.error = stage
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(ProcessingError) as caught:
            asyncio.run(download(h.files, TOKEN, "best", None, 100))
        asyncio.run(h.run(document()))
    error = caught.value
    assert error.__context__ is error.__cause__ is None
    assert h.texts[-1] == messages.DOWNLOAD_FAILED
    assert_masked(caplog.text + str(h.texts) + "".join(traceback.format_exception(error)))
    assert not h.ai.document_ids


def test_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.bot.download._DEADLINE", 0.05)
    h = Harness(b"chunk")
    h.files.payload.block = True
    asyncio.run(h.run(document()))
    assert h.files.payload.closed
    assert h.texts[-1] == messages.DOWNLOAD_FAILED
    assert not h.ai.document_ids


def test_busy_cancel_and_recovery() -> None:
    async def scenario() -> None:
        h = Harness(upload().content)
        h.files.payload.block = True
        await h.bot.initialize()
        try:
            task = asyncio.create_task(h.bot.process_update(document()))
            await h.files.payload.started.wait()
            await h.bot.process_update(document())
            await h.bot.process_update(document(2))
            assert h.texts[-2:] == [messages.BUSY] * 2
            assert h.files.methods == ["POST", "GET"]
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert h.files.payload.closed
            assert not h.ai.document_ids
            h.files.payload = Stream(upload().content)
            await h.bot.process_update(document())
            assert len(h.ai.document_ids) == 1
        finally:
            await h.bot.shutdown()

    asyncio.run(asyncio.wait_for(scenario(), 3))


def test_cancel_during_preparation() -> None:
    started = threading.Event()
    release = threading.Event()

    def slow(receipt: ReceiptUpload, settings: AppSettings) -> PreparedImage:
        started.set()
        release.wait(3)
        return prepare_document(receipt, settings)

    async def scenario() -> None:
        h = Harness(upload().content)
        await h.bot.initialize()
        try:
            task = asyncio.create_task(h.bot.process_update(document()))
            while not started.is_set():
                await asyncio.sleep(0.001)
            task.cancel()
            await asyncio.sleep(0)
            task.cancel()
            await h.bot.process_update(document(2))
            assert h.texts[-1] == messages.BUSY
            assert not task.done()
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert not h.ai.document_ids
            h.files.payload = Stream(upload().content)
            await h.bot.process_update(document(2))
            assert len(h.ai.document_ids) == 1
        finally:
            release.set()
            await h.bot.shutdown()

    with patch("app.services.document_preparation.prepare_document", side_effect=slow):
        asyncio.run(asyncio.wait_for(scenario(), 5))


class NoCredential:
    """Provenance result fixed here, so the test needs no downloaded trust list."""

    def inspect(self, image: bytes, fmt: DocumentFormat) -> ProvenanceEvidence:
        return ProvenanceEvidence(
            state=ProvenanceState.NO_PROVENANCE,
            verifier="simulated",
            duration_ms=0.0,
            limitations=("Simulated result.",),
        )


def test_provider_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.services.combined.C2PAInspector", NoCredential)
    h = Harness(upload().content, provider=Recorder(claims(), error=RuntimeError))
    asyncio.run(h.run(document()))
    processing, text = h.texts
    assert processing == messages.PROCESSING
    assert text.startswith("<b>⚪ Receipt analysis unavailable</b>\nImage origin: Unknown")
    assert "Payment remains unverified" in text
    assert len(h.ai.document_ids) == 1


def test_plain_results() -> None:
    for response, part in [
        (claims((FLAG,)), "Suspicious receipt"),
        (claims(tx=None), "Inconclusive"),
    ]:
        h = Harness(upload().content, provider=Recorder(response))
        asyncio.run(h.run(document()))
        assert part in h.texts[-1]
        assert "unverified" in h.texts[-1]
        assert "အတည်မပြုရသေးပါ" not in h.texts[-1]
        assert len(h.texts[-1].encode("utf-16-le")) // 2 < 4096
    tx = TX.model_copy(update={"transaction_reference": "<b>bad</b>\u202e"})
    h = Harness(upload().content, provider=Recorder(claims(tx=tx)))
    asyncio.run(h.run(document()))
    # Extracted values are escaped inside <code>; markup and overrides never pass through.
    assert "<code>&lt;b&gt;bad&lt;/b&gt;</code>" in h.texts[-1]
    assert "<b>bad" not in h.texts[-1]
    assert "\u202e" not in h.texts[-1]


def test_parallel_users(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAX_CONCURRENT_ANALYSES", "2")

    async def scenario() -> None:
        release = asyncio.Event()
        h = Harness(upload().content, provider=Recorder(claims(), release=release))
        await h.bot.initialize()
        try:
            first = asyncio.create_task(h.bot.process_update(document()))
            await h.ai.started.wait()
            await h.bot.process_update(document())
            assert h.texts[-1] == messages.BUSY
            assert h.files.methods == ["POST", "GET"]
            h.files.payload = Stream(upload().content)
            second = asyncio.create_task(h.bot.process_update(document(2)))
            while len(h.ai.document_ids) < 2:
                await asyncio.sleep(0.001)
            release.set()
            await asyncio.gather(first, second)
            assert h.files.methods == ["POST", "GET"] * 2
        finally:
            release.set()
            await h.bot.shutdown()

    asyncio.run(asyncio.wait_for(scenario(), 5))


def test_acknowledgement_failure_releases_slot(caplog: pytest.LogCaptureFixture) -> None:
    async def scenario() -> None:
        h = Harness(upload().content)
        await h.bot.initialize()
        try:
            h.api.failure = "connection"
            await h.bot.process_update(document())
            assert not h.files.methods
            h.api.failure = ""
            await h.bot.process_update(document())
            assert h.api.calls == ["getMe", "sendMessage", "sendMessage", "sendMessage"]
            assert len(h.ai.document_ids) == 1
        finally:
            await h.bot.shutdown()

    asyncio.run(scenario())
    assert_masked(caplog.text)


def test_truncated_download_and_recovery() -> None:
    async def scenario() -> None:
        data = upload().content
        h = Harness(data)
        await h.bot.initialize()
        try:
            await h.bot.process_update(document(file_size=len(data) + 1))
            assert h.texts[-1] == messages.DOWNLOAD_FAILED
            assert not h.ai.document_ids
            h.files.payload = Stream(data)
            await h.bot.process_update(document())
            assert len(h.ai.document_ids) == 1
        finally:
            await h.bot.shutdown()

    asyncio.run(scenario())


def test_mismatch_declared_image_type() -> None:
    h = Harness(upload().content)
    asyncio.run(h.run(document(file_name="wrong.jpg", mime_type="image/jpeg")))
    assert h.texts[-1] == messages.INVALID
    assert not h.ai.document_ids


def test_oversized_metadata_body() -> None:
    h = Harness()
    h.files.info["unknown"] = "x" * 17000
    asyncio.run(h.run(document()))
    assert h.files.meta.closed
    assert h.files.methods == ["POST"]
    assert not h.ai.document_ids


def test_partial_offline_composition_disabled() -> None:
    with pytest.raises(ProcessingError):
        TelegramCommands(
            request=Transport().adapter(),
            updates_request=Transport().adapter(),
            offline_provider=Recorder(claims()),
        )


def test_result_send_failure_no_retry(caplog: pytest.LogCaptureFixture) -> None:
    h = Harness(upload().content)
    original = h.api.handler

    async def fail_result(request: httpx.Request) -> httpx.Response:
        if h.api.replies:
            h.api.failure = "connection"
        return await h.api.respond(request)

    with patch.object(h.api, "handler", fail_result):
        asyncio.run(h.run(document()))
    assert h.api.handler == original
    assert h.api.calls == ["getMe", "sendMessage", "sendMessage"]
    assert h.texts == [messages.PROCESSING]
    assert len(h.ai.document_ids) == 1
    assert_masked(caplog.text)


def test_actual_one_byte_over_no_assessment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAX_FILE_SIZE_MB", "1")
    h = Harness(bytes(1024**2), b"!", b"unread")
    asyncio.run(h.run(document()))
    assert h.files.payload.read == 2
    assert h.files.payload.closed
    assert h.texts[-1] == messages.TOO_LARGE
    assert not h.ai.document_ids
