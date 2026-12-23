"""Synthetic transports only. Never invoke the authorized command."""

import asyncio
import base64
import json
import logging
import os
import subprocess
import sys
import traceback
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

import httpx
import httpx2
import pytest
from app import gemini_experiment as original
from app import telegram_experiment as exp
from app.bot import messages
from app.bot.application import TelegramCommands
from app.bot.trial import SIZE, SyntheticTrial, _PinnedProvider
from app.errors import ProcessingError
from app.providers.gemini import PRIMARY, _configured_gemini
from app.providers.gemini_diagnostics import Diagnostics
from app.schemas.document import ReceiptDocument
from app.schemas.enums import DocumentFormat
from telegram import Update
from telegram.request import BaseRequest

from tests.unit.test_gemini import KEY, Local, envelope
from tests.unit.test_gemini_experiment import SAMPLE, URL
from tests.unit.test_submission import FILE, Files, attachment
from tests.unit.test_telegram import PRIVATE, TOKEN, Transport, assert_masked, message


@pytest.fixture(autouse=True)
def isolated(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        os,
        "environ",
        {
            "TELEGRAM_BOT_TOKEN": TOKEN.get_secret_value(),
            "ALLOWED_TELEGRAM_USER_IDS": "[1,2]",
            "GEMINI_API_KEY": KEY,
        },
    )


def document(user: int = 1, name: str = "receipt.png") -> dict[str, object]:
    return attachment(user, document={**FILE, "file_name": name, "file_size": SIZE})


class API(Transport):
    def __init__(self) -> None:
        super().__init__()
        self.webhook = ""
        self.pending = 0
        self.fail_result = False

    async def respond(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/getWebhookInfo"):
            self.calls.append("getWebhookInfo")
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "result": {
                        "url": self.webhook,
                        "pending_update_count": self.pending,
                        "has_custom_certificate": False,
                    },
                },
            )
        if self.fail_result and self.replies:
            self.failure = "connection"
        return await super().respond(request)

    @property
    def texts(self) -> list[str]:
        return [item["text"][0] for item in self.replies]


class Poll(Transport):
    def __init__(self, *items: dict[str, object]) -> None:
        super().__init__()
        self.items = list(items)
        self.offsets: list[str] = []
        self.waiting = asyncio.Event()

    async def respond(self, request: httpx.Request) -> httpx.Response:
        if not request.url.path.endswith("/getUpdates"):
            pytest.fail("Unexpected Telegram operation")
        fields = parse_qs(request.content.decode())
        if fields["limit"] != ["1"] or json.loads(fields["allowed_updates"][0]) != ["message"]:
            pytest.fail("Unsafe selection")
        self.offsets.append(fields.get("offset", ["initial"])[0])
        if self.items:
            result = [{"update_id": len(self.offsets), "message": self.items.pop(0)}]
        else:
            if fields["timeout"] != ["0"]:
                self.waiting.set()
                await asyncio.Event().wait()
            result = []
        return httpx.Response(200, json={"ok": True, "result": result})


class Session:
    def __init__(self, *items: dict[str, object]) -> None:
        self.api = API()
        self.poll = Poll(*items)
        self.files = Files(original._fixture().content)
        self.gemini = Local(httpx2.Response(200, json=envelope(SAMPLE)))
        self.adapters = iter([self.api, self.poll])

    def request(self) -> BaseRequest:
        return next(self.adapters).adapter()

    async def run(self, seconds: float = 4) -> None:
        await exp._session(self.request, lambda: self.files, lambda: self.gemini, seconds=seconds)

    def closed(self) -> None:
        assert self.api.closed
        assert self.poll.closed
        assert self.gemini.closed


def test_cold_import() -> None:
    probe = """
import sys
sys.path.insert(0,sys.argv[1])
def guard(event,args):
    if event.startswith('socket.') or (event=='open' and str(args[0]).endswith(('.env','.png'))):
        raise AssertionError('unexpected startup')
sys.addaudithook(guard)
from unittest.mock import patch
with (
    patch('app.config.load_settings',side_effect=AssertionError),
    patch('telegram.ext.Application.builder',side_effect=AssertionError),
):
    import app.telegram_experiment
assert 'google.genai' not in sys.modules
"""
    subprocess.run(  # noqa: S603 - fixed probe with no inherited environment
        [sys.executable, "-I", "-c", probe, str(Path(__file__).resolve().parents[2])],
        check=True,
        env={},
    )


@pytest.mark.parametrize("args", [[], ["--live"], [exp._AUTHORIZATION, "extra"]])
def test_disabled(args: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    with patch.object(exp, "_session") as session, patch.object(exp, "load_settings") as load:
        assert exp.main(args) == 2
    assert capsys.readouterr().out == "DISABLED\n"
    session.assert_not_called()
    load.assert_not_called()


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("TELEGRAM_BOT_TOKEN", ""),
        ("TELEGRAM_BOT_TOKEN", "../bad"),
        ("GEMINI_API_KEY", ""),
        ("GEMINI_API_KEY", "bad key"),
        ("ALLOWED_TELEGRAM_USER_IDS", "[]"),
        ("ALLOWED_TELEGRAM_USER_IDS", "[true]"),
        ("MAX_IMAGE_PIXELS", "1"),
        ("GOOGLE_API_KEY", "conflict"),
        ("SSLKEYLOGFILE", "bad"),
    ],
)
def test_reject_configuration(name: str, value: str) -> None:
    os.environ[name] = value
    factory = Mock()
    with pytest.raises(ProcessingError) as caught:
        asyncio.run(exp._session(factory, factory, factory))
    factory.assert_not_called()
    assert caught.value.__context__ is None


@pytest.mark.parametrize("duration", [0, -1, 301, float("nan"), float("inf"), True])
def test_invalid_deadline(duration: float) -> None:
    factory = Mock()
    with pytest.raises(ProcessingError):
        asyncio.run(exp._session(factory, factory, factory, seconds=duration))
    factory.assert_not_called()


def test_changed_fixture() -> None:
    fixture = original._fixture()
    assert fixture.size_bytes == SIZE
    changed = fixture.model_copy(update={"content": fixture.content[:-1] + b"!"})
    factory = Mock()
    with patch.object(exp, "_fixture", return_value=changed), pytest.raises(ProcessingError):
        asyncio.run(exp._session(factory, factory, factory))
    factory.assert_not_called()


def test_end_to_end(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    photo = attachment(photo=[{**FILE, "width": 800, "height": 540}])
    test = Session(
        message("/start"),
        message("/help"),
        message("/status"),
        document(3),
        photo,
        document(name="file.pdf"),
        document(),
    )
    with caplog.at_level(logging.DEBUG):
        asyncio.run(test.run())
    test.closed()
    assert test.poll.offsets == ["initial", "2", "3", "4", "5", "6", "7", "8"]
    assert test.api.texts[:3] == [messages.TRIAL_HELP] * 3
    assert test.api.texts[3:6] == [messages.TRIAL_REJECTED, messages.PDF, messages.PROCESSING]
    assert len(test.api.texts) == 7
    assert messages.TRIAL_SPENT in test.api.texts[-1]
    assert "unverified" in test.api.texts[-1]
    assert "အတည်မပြုရသေးပါ" not in test.api.texts[-1]
    assert test.files.methods == ["POST", "GET"]
    (request,) = test.gemini.requests
    assert str(request.url) == URL
    data = json.loads(request.content)["contents"][0]["parts"][0]["inlineData"]
    assert base64.urlsafe_b64decode(data["data"]) == original._fixture().content
    rendered = caplog.text + str(test.api.texts)
    assert_masked(rendered)
    if KEY in rendered:
        pytest.fail("Synthetic key exposed", pytrace=False)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("pending", [True, False])
def test_no_webhook_mutation_or_backlog_drop(pending: bool) -> None:
    test = Session(document())
    test.api.pending = int(pending)
    test.api.webhook = "" if pending else "https://example.invalid"
    with pytest.raises(ProcessingError):
        asyncio.run(test.run())
    assert test.api.calls == ["getMe", "getWebhookInfo"]
    assert not test.poll.offsets
    assert not test.gemini.requests
    test.closed()


def test_digest_before_decode() -> None:
    test = Session(document())
    test.files = Files(original._fixture().content[:-1] + b"!")

    async def scenario() -> None:
        task = asyncio.create_task(test.run())
        await test.poll.waiting.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    with patch("PIL.Image.open") as decode:
        asyncio.run(asyncio.wait_for(scenario(), 5))
    decode.assert_not_called()
    assert test.api.texts == [messages.TRIAL_REJECTED]
    assert not test.gemini.requests
    test.closed()


@pytest.mark.parametrize("failure", ["reply", "timeout", "unavailable", "invalid"])
def test_failed_attempt(failure: str, caplog: pytest.LogCaptureFixture) -> None:
    test = Session(document(), document())
    if failure == "reply":
        test.api.fail_result = True
    elif failure == "timeout":
        test.gemini = Local(httpx2.ReadTimeout(KEY + PRIVATE))
    elif failure == "unavailable":
        test.gemini = Local(httpx2.Response(503, text=PRIVATE))
    else:
        test.gemini = Local(httpx2.Response(200, json=envelope("invalid")))
    with caplog.at_level(logging.DEBUG), pytest.raises(ProcessingError) as caught:
        asyncio.run(test.run())
    test.closed()
    assert len(test.gemini.requests) == 1
    assert test.poll.offsets == ["initial"]
    assert caught.value.__cause__ is caught.value.__context__ is None
    rendered = caplog.text + str(test.api.texts) + "".join(traceback.format_exception(caught.value))
    assert_masked(rendered)
    if KEY in rendered:
        pytest.fail("Synthetic API key exposed", pytrace=False)


def test_session_deadline() -> None:
    test = Session()
    with pytest.raises(TimeoutError):
        asyncio.run(test.run(1))
    assert test.poll.waiting.is_set()
    assert not test.gemini.requests
    test.closed()


def test_interrupted_poll() -> None:
    test = Session()

    async def scenario() -> None:
        task = asyncio.create_task(test.run())
        await test.poll.waiting.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(asyncio.wait_for(scenario(), 5))
    assert not test.gemini.requests
    test.closed()


def test_racing_and_cancelled_dispatch() -> None:
    async def scenario() -> None:
        entered = asyncio.Event()
        count = 0

        async def blocked(request: httpx2.Request) -> httpx2.Response:
            nonlocal count
            count += 1
            entered.set()
            await asyncio.Event().wait()
            raise AssertionError

        settings = exp._preflight()
        stats = Diagnostics()
        local = httpx2.MockTransport(blocked)
        async with _configured_gemini(
            settings.require_gemini_api_key(),
            lambda: local,
            PRIMARY,
            one_shot=True,
            diagnostics=stats,
        ) as provider:
            files = Files(original._fixture().content)
            api = API()
            trial = SyntheticTrial(settings, provider, lambda: files)
            bot = TelegramCommands(
                request=api.adapter(), updates_request=Poll().adapter(), _trial=trial
            )

            def incoming(uid: int, user: int = 1) -> Update:
                return Update.de_json({"update_id": uid, "message": document(user)}, None)

            await bot.initialize()
            try:
                first = asyncio.create_task(bot.process_update(incoming(1)))
                await entered.wait()
                await bot.process_update(incoming(1))
                await bot.process_update(incoming(2, 2))
                first.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await first
                await bot.process_update(incoming(3))
                assert api.texts == [
                    messages.PROCESSING,
                    messages.TRIAL_SPENT,
                    messages.TRIAL_SPENT,
                ]
                with pytest.raises(ProcessingError):
                    await provider.analyze(original._fixture())
                assert count == stats.dispatch_count == 1
                assert files.methods == ["POST", "GET"]
            finally:
                await bot.shutdown()

    asyncio.run(asyncio.wait_for(scenario(), 5))


def test_provider_pin_independent() -> None:
    fake = Mock()
    with pytest.raises(ProcessingError):
        asyncio.run(
            _PinnedProvider(fake).analyze(
                ReceiptDocument(format=DocumentFormat.PNG, content=b"not approved")
            )
        )
    fake.analyze.assert_not_called()


def test_request_composition_and_partial_failure() -> None:
    test = Session()
    test.api.failure = "unauthorized"
    with patch.object(exp, "_https", side_effect=test.adapters), pytest.raises(ProcessingError):
        asyncio.run(exp._session(exp._request, lambda: test.files, lambda: test.gemini))
    test.closed()
    assert not test.poll.offsets
    assert not test.gemini.requests


def test_duplicate_during_download() -> None:
    async def scenario() -> None:
        test = Session()
        test.files.payload.block = True
        trial = SyntheticTrial(exp._preflight(), Mock(), lambda: test.files)
        bot = TelegramCommands(request=test.request(), updates_request=test.request(), _trial=trial)
        await bot.initialize()
        try:
            update = Update.de_json({"update_id": 1, "message": document()}, None)
            first = asyncio.create_task(bot.process_update(update))
            await test.files.payload.started.wait()
            await bot.process_update(update)
            await bot.process_update(Update.de_json({"update_id": 2, "message": document(2)}, None))
            assert test.api.texts == [messages.BUSY]
            first.cancel()
            with pytest.raises(asyncio.CancelledError):
                await first
            await bot.process_update(update)
            assert test.files.payload.closed
            assert test.files.methods == ["POST", "GET"]
        finally:
            await bot.shutdown()

    asyncio.run(asyncio.wait_for(scenario(), 5))
