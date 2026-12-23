"""G2.1-R. No live entry point. Replace dispatch before constructing the transport."""

import asyncio
import base64
import json
import os
from pathlib import Path
from unittest.mock import Mock, patch

import httpx2
import pytest
from app import gemini_experiment as exp
from app.config import load_settings
from app.errors import ProcessingError
from app.providers.gemini import PRIMARY
from app.providers.gemini_transport import MAX_ENVELOPE, ORIGIN, BoundedTransport

from tests.unit.test_gemini import KEY, MARKER, VALID, Local, Stream, envelope

URL = f"{ORIGIN}/v1/models/{PRIMARY}:generateContent"
SAMPLE = json.dumps(
    {
        **json.loads(VALID),
        "transaction": {
            "amount": "1250.00",
            "original_amount_text": "1,250.00",
            "currency": "MMK",
            "original_currency_text": "MMK",
            "transaction_reference": "000TEST42",
            "transaction_date": "2026-01-15",
        },
    }
)
BODY = json.dumps(envelope(SAMPLE)).encode()


@pytest.fixture(autouse=True)
def synthetic(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        os, "environ", {"GEMINI_API_KEY": KEY, "HTTPS_PROXY": "http://proxy.invalid"}
    )


@pytest.mark.parametrize(
    "args",
    [[], ["--live"], [exp._AUTHORIZATION, "extra.png"], [exp._AUTHORIZATION, exp._AUTHORIZATION]],
)
def test_disabled(args: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    factory = Mock()
    with patch.object(exp, "load_settings") as settings:
        assert exp._run(args, factory) == 2
        settings.assert_not_called()
    factory.assert_not_called()
    assert capsys.readouterr().out == "DISABLED\n"


@pytest.mark.parametrize(
    "conflict",
    [
        *exp._CONFLICTS,
        "GOOGLE_GENAI_USE_VERTEXAI",
        "GOOGLE_GENAI_CLIENT_MODE",
        "SSLKEYLOGFILE",
        "missing",
        "invalid",
    ],
)
def test_config_rejected(conflict: str, capsys: pytest.CaptureFixture[str]) -> None:
    if conflict == "missing":
        del os.environ["GEMINI_API_KEY"]
    elif conflict == "invalid":
        os.environ["GEMINI_API_KEY"] = KEY + "\n"
    else:
        os.environ[conflict] = MARKER
    factory = Mock()
    assert exp._run([exp._AUTHORIZATION], factory) == 1
    assert capsys.readouterr().out == "INTERNAL_ERROR\n"
    factory.assert_not_called()


def test_no_fixture_substitution(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "other.png"
    path.write_bytes(exp._fixture().content + b"extra")
    monkeypatch.setattr(exp, "_FIXTURE", path)
    factory = Mock()
    assert exp._run([exp._AUTHORIZATION], factory) == 1
    factory.assert_not_called()


@pytest.mark.parametrize(
    ("status", "headers", "expected", "chunks"),
    [
        (200, {}, "SAMPLE_FIELDS_MATCH", 2),
        (200, {"transfer-encoding": "chunked"}, "PROVIDER_RESPONSE_TOO_LARGE", 3),
        (503, {}, "PROVIDER_RESPONSE_TOO_LARGE", 3),
        (200, {"content-length": "1"}, "PROVIDER_RESPONSE_TOO_LARGE", 3),
        (503, {"content-length": str(MAX_ENVELOPE + 1)}, "PROVIDER_RESPONSE_TOO_LARGE", 0),
        (200, {"content-encoding": "gzip"}, "INVALID_PROVIDER_OUTPUT", 0),
        (503, {"content-encoding": "unsupported"}, "INVALID_PROVIDER_OUTPUT", 0),
        (302, {"location": "https://wrong.invalid"}, "INVALID_PROVIDER_OUTPUT", 2),
        (429, {}, "PROVIDER_RATE_LIMITED", 2),
        (503, {}, "PROVIDER_UNAVAILABLE", 2),
    ],
)
def test_network_configuration_offline(
    status: int,
    headers: dict[str, str],
    expected: str,
    chunks: int,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("DEBUG")
    tail = [b"x", b"unread"] if chunks == 3 else []
    stream = Stream(BODY, b" " * (MAX_ENVELOPE - len(BODY)), *tail)
    transport = httpx2.AsyncHTTPTransport
    with (
        patch.object(
            transport,
            "handle_async_request",
            autospec=True,
            return_value=httpx2.Response(status, headers=headers, stream=stream),
        ) as dispatch,
        patch.object(transport, "__init__", autospec=True, side_effect=transport.__init__) as init,
        patch.object(transport, "aclose", autospec=True, side_effect=transport.aclose) as close,
        patch.object(exp, "load_settings", wraps=load_settings) as settings,
    ):
        experiment = exp._experiment(exp._network_transport)
        if expected == "SAMPLE_FIELDS_MATCH":
            result = asyncio.run(experiment)
        else:
            with pytest.raises(ProcessingError) as failure:
                asyncio.run(experiment)
            assert failure.value.__cause__ is failure.value.__context__ is None
            result = failure.value.code.value
        assert result == expected
        settings.assert_called_once_with(env_file=None)
        init.assert_called_once()
        opts = init.call_args.kwargs
        assert opts["verify"] is True
        assert opts["trust_env"] is False
        assert opts["proxy"] is None
        assert opts["retries"] == 0
        assert opts["limits"].max_connections == 1
        dispatch.assert_awaited_once()
        close.assert_awaited_once()
        request = dispatch.call_args.args[1]
    assert stream.closed
    assert stream.count == chunks
    assert str(request.url) == URL
    assert request.headers["x-goog-api-key"] == KEY
    assert request.headers["accept-encoding"] == "identity"
    assert set(request.extensions["timeout"].values()) == {20.0}
    body = json.loads(request.content)
    assert body["cacheControl"] == {"mode": "OFF"}
    assert body["store"] is False
    assert "cachedContent" not in body
    [content] = body["contents"]
    [part] = content["parts"]
    inline = part["inlineData"]
    assert inline["mime_type"] == "image/png"
    assert base64.urlsafe_b64decode(inline["data"]) == exp._fixture().content
    output = capsys.readouterr()
    for private in (KEY, URL, inline["data"], "000TEST42"):
        assert private not in output.out + output.err + caplog.text


def test_cancel_consumption() -> None:
    stream = Stream(wait=True)
    transport = httpx2.AsyncHTTPTransport

    async def cancel() -> None:
        task = asyncio.create_task(exp._experiment(exp._network_transport))
        await asyncio.wait_for(stream.started.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    with (
        patch.object(
            transport,
            "handle_async_request",
            autospec=True,
            return_value=httpx2.Response(200, stream=stream),
        ) as dispatch,
        patch.object(transport, "aclose", autospec=True, side_effect=transport.aclose) as close,
    ):
        asyncio.run(cancel())
        close.assert_awaited_once()
        dispatch.assert_awaited_once()
    assert stream.closed


@pytest.mark.parametrize(
    ("url", "extensions"),
    [
        (URL.replace("https:", "http:"), {}),
        (URL.replace("/v1", ":8443/v1"), {}),
        (URL + "?key=other", {}),
        (URL.replace("googleapis.com", "invalid"), {}),
        (URL, {"sni_hostname": "other.invalid"}),
        (URL, {"target": b"/other"}),
        (URL, {"trace": object()}),
    ],
)
def test_reject_overrides(url: str, extensions: dict[str, object]) -> None:
    local = Local(httpx2.Response(200))
    guard = BoundedTransport(local, PRIMARY, one_shot=True)
    with pytest.raises(ProcessingError):
        asyncio.run(guard.handle_async_request(httpx2.Request("POST", url, extensions=extensions)))
    assert not local.requests


def test_budget_spent_before_await() -> None:
    stream = Stream(wait=True)
    local = Local(httpx2.Response(200, stream=stream))
    guard = BoundedTransport(local, PRIMARY, one_shot=True)

    async def run() -> None:
        async with guard:
            task = asyncio.create_task(guard.handle_async_request(httpx2.Request("POST", URL)))
            await asyncio.wait_for(stream.started.wait(), 2)
            with pytest.raises(ProcessingError):
                await guard.handle_async_request(httpx2.Request("POST", URL))
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            with pytest.raises(ProcessingError):
                await guard.handle_async_request(httpx2.Request("POST", URL))

    asyncio.run(run())
    assert len(local.requests) == 1
    assert local.closed


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (SAMPLE, "SAMPLE_FIELDS_MATCH"),
        (VALID, "SAMPLE_FIELDS_DIFFER"),
        (KEY + MARKER, "INVALID_PROVIDER_OUTPUT"),
    ],
)
def test_mock_output(text: str, expected: str, capsys: pytest.CaptureFixture[str]) -> None:
    local = Local(httpx2.Response(200, json=envelope(text)))
    assert exp._run([exp._AUTHORIZATION], lambda: local) == int(text != SAMPLE)
    assert capsys.readouterr().out == expected + "\n"
    assert local.closed
    assert len(local.requests) == 1


def test_sanitized_setup_failure(capsys: pytest.CaptureFixture[str]) -> None:
    assert exp._run([exp._AUTHORIZATION], Mock(side_effect=RuntimeError(KEY + MARKER))) == 1
    output = capsys.readouterr()
    assert output.out == "INTERNAL_ERROR\n"
    assert not output.err
