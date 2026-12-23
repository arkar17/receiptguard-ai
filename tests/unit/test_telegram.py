"""PTB integration tests. Both HTTP clients use in-memory transports only."""

import asyncio
import io
import logging
import subprocess
import sys
import traceback
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs

import httpx
import pytest
from app.bot.application import TelegramCommands
from app.bot.messages import COMMANDS
from app.config import ConfigurationError, MissingCredentialError, load_settings
from app.errors import ProcessingError, ProcessingErrorCode
from pydantic import SecretStr
from telegram import Update
from telegram.request import HTTPXRequest

TOKEN = SecretStr("123456789:" + "synthetic_telegram_canary_".ljust(35, "X"))
PRIVATE = "sensitive-message-canary"


def assert_masked(value: str) -> None:
    if TOKEN.get_secret_value() in value or PRIVATE in value:
        pytest.fail("Private data escaped", pytrace=False)


class Transport(httpx.MockTransport):
    def __init__(self) -> None:
        super().__init__(self.respond)
        self.calls: list[str] = []
        self.replies: list[dict[str, list[str]]] = []
        self.failure = ""
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True
        await super().aclose()

    def adapter(self) -> HTTPXRequest:
        return HTTPXRequest(httpx_kwargs={"transport": self, "trust_env": False})

    async def respond(self, request: httpx.Request) -> httpx.Response:
        endpoint = request.url.path.split("/")[-1]
        self.calls.append(endpoint)
        if self.failure == "cancel":
            raise asyncio.CancelledError
        if self.failure == "unauthorized":
            return httpx.Response(401, json={"ok": False, "description": str(request.url)})
        if self.failure == "connection":
            raise httpx.ConnectError(f"{request.url} {PRIVATE}", request=request)
        if endpoint == "getMe":
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "result": {
                        "id": 123456789,
                        "first_name": "Synthetic",
                        "is_bot": True,
                        "username": "synthetic_bot",
                    },
                },
            )
        if endpoint == "sendMessage":
            fields = parse_qs(request.content.decode())
            self.replies.append(fields)
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "result": {
                        "message_id": 2,
                        "date": 1700000000,
                        "chat": {"id": 1, "type": "private"},
                        "text": fields["text"][0],
                    },
                },
            )
        pytest.fail("Unexpected Telegram endpoint")


@pytest.fixture
def configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN.get_secret_value())
    monkeypatch.setenv("ALLOWED_TELEGRAM_USER_IDS", "[1]")


@pytest.fixture
def clients(configured: None) -> tuple[Transport, Transport]:
    return Transport(), Transport()


def build(clients: tuple[Transport, Transport]) -> TelegramCommands:
    request, updates = clients
    return TelegramCommands(request=request.adapter(), updates_request=updates.adapter())


def message(text: str = "/start", **changes: object) -> dict[str, object]:
    return {
        "message_id": 1,
        "date": 1700000000,
        "chat": {"id": 1, "type": "private"},
        "from": {"id": 1, "is_bot": False, "first_name": PRIVATE, "username": "same_name"},
        "text": text,
        **changes,
    }


def update(**fields: object) -> Update:
    return Update.de_json({"update_id": 4, **fields}, None)


async def dispatch(bot: TelegramCommands, *items: object) -> None:
    await bot.initialize()
    try:
        for item in items:
            await bot.process_update(item)
    finally:
        await bot.shutdown()


def test_cold_import() -> None:
    probe = """
import sys
sys.path.insert(0,sys.argv[1])
def guard(event,args):
    if event.startswith('socket.') or (event=='open' and str(args[0]).endswith('.env')):
        raise AssertionError('unexpected IO')
sys.addaudithook(guard)
import app.bot.application
assert 'app.services.assessment' not in sys.modules
assert 'app.providers.gemini' not in sys.modules
"""
    subprocess.run(  # noqa: S603 - isolated interpreter with a fixed local probe
        [sys.executable, "-I", "-c", probe, str(Path(__file__).resolve().parents[2])],
        env={},
        check=True,
    )


def test_construction(clients: tuple[Transport, Transport]) -> None:
    bot = build(clients)
    assert_masked(repr(bot) + str(bot) + repr(load_settings(None)))
    assert all(not client.calls for client in clients)
    asyncio.run(dispatch(bot))
    assert clients[0].calls == ["getMe"]
    assert not clients[1].calls
    assert all(client.closed for client in clients)


def test_no_token() -> None:
    with pytest.raises(MissingCredentialError, match="TELEGRAM_BOT_TOKEN"):
        build((Transport(), Transport()))


@pytest.mark.parametrize("ids", ["[true]", "[0]", "[-1]", '["1"]', "[1.0]", "[1,1]", PRIVATE])
def test_invalid_configuration(
    clients: tuple[Transport, Transport], monkeypatch: pytest.MonkeyPatch, ids: str
) -> None:
    monkeypatch.setenv("ALLOWED_TELEGRAM_USER_IDS", ids)
    with pytest.raises(ConfigurationError) as caught:
        build(clients)
    assert_masked(str(caught.value))
    assert not clients[0].calls


@pytest.mark.parametrize("command", ["/start", "/help", "/status"])
def test_command(clients: tuple[Transport, Transport], command: str) -> None:
    asyncio.run(dispatch(build(clients), update(message=message(command))))
    api, updates = clients
    assert not updates.calls
    assert api.calls == ["getMe", "sendMessage"]
    (fields,) = api.replies
    assert fields["chat_id"] == ["1"]
    assert fields["parse_mode"] == ["HTML"]
    (text,) = fields["text"]
    assert text == COMMANDS[command]
    assert_masked(text)
    assert "ပြေစာ" not in text
    assert "\ufffd" not in text
    if command == "/start":
        for part in ("ReceiptGuard AI", "Restricted development", "/help"):
            assert part in text
    else:
        for part in ("submissions are disabled", "PDF processing is unavailable", "independently"):
            assert part in text
        if command == "/help":
            assert all(key in text for key in COMMANDS)
        else:
            for part in (
                "Restricted development",
                "bank or wallet app",
                "cannot verify",
            ):
                assert part in text


@pytest.mark.parametrize("command", ["/start", "/help", "/status"])
def test_spoof_and_empty_list(
    clients: tuple[Transport, Transport], monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    monkeypatch.setenv("ALLOWED_TELEGRAM_USER_IDS", "[]")
    bot = build(clients)
    monkeypatch.setenv("ALLOWED_TELEGRAM_USER_IDS", "[1]")
    asyncio.run(dispatch(bot, update(message=message(command))))
    assert clients[0].calls == ["getMe"]
    spoof = message(command, chat={"id": 2, "type": "private"})
    spoof["from"] = {"id": 2, "is_bot": False, "first_name": PRIVATE, "username": "same_name"}
    asyncio.run(dispatch(build(clients), update(message=spoof)))
    assert clients[0].calls == ["getMe", "getMe"]


@pytest.mark.parametrize("kind", ["group", "supergroup", "channel", "unknown"])
def test_chat_type(clients: tuple[Transport, Transport], kind: str) -> None:
    asyncio.run(dispatch(build(clients), update(message=message(chat={"id": 1, "type": kind}))))
    assert clients[0].calls == ["getMe"]


@pytest.mark.parametrize("identity", [None, True, False, 0, -1, "1", 1.0, 2])
def test_sender(clients: tuple[Transport, Transport], identity: object) -> None:
    item = message()
    if identity is None:
        del item["from"]
    else:
        item["from"] = {"id": identity, "is_bot": False, "first_name": "X"}
    asyncio.run(dispatch(build(clients), update(message=item)))
    assert clients[0].calls == ["getMe"]


def test_alternate_updates(clients: tuple[Transport, Transport]) -> None:
    bot = {"id": 1, "is_bot": True, "first_name": "X"}
    callback = {
        "id": "X",
        "from": message()["from"],
        "message": message(),
        "chat_instance": "X",
        "data": "/help",
    }
    asyncio.run(
        dispatch(
            build(clients),
            None,
            {},
            update(),
            update(callback_query=callback),
            update(channel_post=message()),
            update(edited_message=message()),
            update(business_message=message()),
            update(message=message(), edited_message=message()),
            update(message=message(), future=True),
            update(message={**message(), "from": bot}),
            update(message=message(via_bot=bot)),
            update(
                message=message(
                    forward_origin={
                        "type": "hidden_user",
                        "date": 1700000000,
                        "sender_user_name": "X",
                    }
                )
            ),
            update(message=message(unknown_payload=True)),
            update(message=message(message_id=0)),
            update(message=message(date=None)),
            update(message=message(document={"file_id": "x", "file_unique_id": "x"})),
            update(message=message(sender_chat={"id": 1, "type": "private"})),
            update(message=message(edit_date=1700000001)),
            update(message=message(business_connection_id="x")),
            update(message=message("/start extra")),
            update(message=message("/help@another_bot")),
            update(message=message(chat={"id": 2, "type": "private"})),
        )
    )
    assert clients[0].calls == ["getMe"]


def test_receipts_disabled(clients: tuple[Transport, Transport], tmp_path: Path) -> None:
    document = message()
    del document["text"]
    document["document"] = {"file_id": "x", "file_unique_id": "y", "file_name": PRIVATE}
    photo = message()
    del photo["text"]
    photo["photo"] = [{"file_id": "x", "file_unique_id": "y", "width": 1, "height": 1}]
    with (
        patch("app.services.document_preparation.prepare_document") as prepare,
        patch("app.services.assessment.ReceiptAssessmentService.assess") as assess,
        patch("app.services.provider_invocation.ProviderInvocationService.analyze") as provider,
        patch("telegram.Bot.get_file") as fetch,
    ):
        asyncio.run(
            dispatch(
                build(clients),
                update(message=document),
                update(message=photo),
                update(message=message(PRIVATE)),
            )
        )
    for operation in (prepare, assess, provider, fetch):
        operation.assert_not_called()
    assert clients[0].calls == ["getMe"]
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("failure", ["unauthorized", "connection"])
def test_initialization_error(
    clients: tuple[Transport, Transport], failure: str, caplog: pytest.LogCaptureFixture
) -> None:
    clients[0].failure = failure
    with pytest.raises(ProcessingError) as caught:
        asyncio.run(build(clients).initialize())
    error = caught.value
    assert error.code is ProcessingErrorCode.INTERNAL_ERROR
    assert error.__cause__ is error.__context__ is None
    assert_masked("".join(traceback.format_exception(error)) + caplog.text + repr(error.public()))
    assert all(client.closed for client in clients)
    assert clients[0].calls == ["getMe"]


def test_reply_error_and_vendor_logs(
    clients: tuple[Transport, Transport],
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    output = io.StringIO()
    handler = logging.StreamHandler(output)
    child = logging.getLogger("telegram.ext.ExtBot")
    child.addHandler(handler)

    async def scenario() -> None:
        bot = build(clients)
        await bot.initialize()
        clients[0].failure = "connection"
        try:
            await bot.process_update(update(message=message("/help")))
        finally:
            await bot.shutdown()

    try:
        with caplog.at_level(logging.DEBUG):
            asyncio.run(scenario())
            for name in (
                "telegram",
                "telegram.ext.ExtBot",
                "telegram.request.HTTPXRequest",
                "httpx",
                "httpcore.connection",
            ):
                for level in (logging.DEBUG, logging.WARNING, logging.CRITICAL):
                    logging.getLogger(name).log(
                        level, "https://api.telegram.org/bot%s/getMe", TOKEN.get_secret_value()
                    )
        assert_masked(output.getvalue() + caplog.text + capsys.readouterr().err)
        assert "Telegram command processing failed" in caplog.text
        assert clients[0].calls == ["getMe", "sendMessage"]
    finally:
        child.removeHandler(handler)
        handler.close()


@pytest.mark.parametrize("phase", ["initialize", "reply"])
def test_cancel(clients: tuple[Transport, Transport], phase: str) -> None:
    async def scenario() -> None:
        bot = build(clients)
        if phase == "initialize":
            clients[0].failure = "cancel"
        await bot.initialize()
        try:
            clients[0].failure = "cancel"
            await bot.process_update(update(message=message()))
        finally:
            await bot.shutdown()

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(scenario())
    assert all(client.closed for client in clients)


def test_preinitialization_dispatch(clients: tuple[Transport, Transport]) -> None:
    bot = build(clients)
    with pytest.raises(ProcessingError) as caught:
        asyncio.run(bot.process_update(update(message=message())))
    assert caught.value.code is ProcessingErrorCode.INTERNAL_ERROR
    assert caught.value.__context__ is None
    assert not clients[0].calls


def test_builder_failure(
    clients: tuple[Transport, Transport], caplog: pytest.LogCaptureFixture
) -> None:
    with (
        patch(
            "telegram.ext.ApplicationBuilder.build",
            side_effect=RuntimeError(TOKEN.get_secret_value()),
        ),
        pytest.raises(ProcessingError) as caught,
    ):
        build(clients)
    assert caught.value.__context__ is caught.value.__cause__ is None
    assert_masked(repr(caught.value.public()) + caplog.text)


def test_shutdown_failure(
    clients: tuple[Transport, Transport], caplog: pytest.LogCaptureFixture
) -> None:
    async def scenario() -> None:
        bot = build(clients)
        await bot.initialize()
        with patch.object(clients[0], "aclose", side_effect=RuntimeError(TOKEN.get_secret_value())):
            await bot.shutdown()

    with pytest.raises(ProcessingError) as caught:
        asyncio.run(scenario())
    assert caught.value.__context__ is caught.value.__cause__ is None
    assert_masked(repr(caught.value.public()) + caplog.text)
