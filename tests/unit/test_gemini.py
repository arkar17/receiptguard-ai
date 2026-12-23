"""Real google-genai SDK with only the HTTP transport mocked."""

import asyncio
import base64
import json
import os
from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Any
from unittest.mock import patch

import httpx2
import pytest
from app.errors import ProcessingError
from app.errors import ProcessingErrorCode as Code
from app.providers import gemini, parsing
from app.providers.gemini_schema import PROMPT, generation_schema
from app.providers.gemini_transport import MAX_ENVELOPE, BoundedTransport
from app.schemas.document import ReceiptDocument
from app.schemas.enums import DocumentFormat
from app.schemas.provider import ProviderAnalysis
from app.services.provider_invocation import ProviderInvocationService
from pydantic import SecretStr

KEY = "SYNTHETIC-offline-key"
MARKER = "private-canary-00071"
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAASABIAAD/wAALCAABAAEBAREA/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL"
    "/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRol"
    "JicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWm"
    "p6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/9sAQwACAgICAgIDAgID"
    "BQMDAwUGBQUFBQYIBgYGBgYICggICAgICAoKCgoKCgoKDAwMDAwMDg4ODg4PDw8PDw8PDw8P/90ABAAB/9oACAEB"
    "AAA/APwDr//Z"
)
DOC = ReceiptDocument(format=DocumentFormat.PNG, content=PNG)
VALID = '{"document_type":"PAYMENT_RECEIPT","languages":["ENGLISH"],"quality":"READABLE"}'


INVALID_PARTS: tuple[list[dict[str, object]], ...] = (
    [],
    [{"text": VALID}, {"text": VALID}],
    [{"text": VALID, "thought": True}],
    [{"text": VALID, "functionCall": {}}],
    [{"inlineData": {}}],
)


@pytest.fixture(autouse=True)
def clean(monkeypatch: pytest.MonkeyPatch) -> None:
    class Environment(dict[str, str]):
        def get(self, key: str, default: Any = None) -> Any:
            if key in {"GOOGLE_API_KEY", "GEMINI_API_KEY", "GOOGLE_APPLICATION_CREDENTIALS"}:
                pytest.fail("ambient credential lookup")
            return super().get(key, default)

    monkeypatch.setattr(os, "environ", Environment())


def envelope(text: str = VALID, finish: str = "STOP") -> dict[str, Any]:
    return {
        "candidates": [
            {"finishReason": finish, "content": {"role": "model", "parts": [{"text": text}]}}
        ]
    }


class Local(httpx2.MockTransport):
    def __init__(self, response: httpx2.Response | Exception) -> None:
        self.requests: list[httpx2.Request] = []
        self.closed = False

        def handler(request: httpx2.Request) -> httpx2.Response:
            self.requests.append(request)
            if isinstance(response, Exception):
                raise response
            return response

        super().__init__(handler)

    async def aclose(self) -> None:
        self.closed = True


def invoke(
    response: httpx2.Response | Exception,
    expected: Code | None = None,
    doc: ReceiptDocument = DOC,
    attempts: int = 1,
) -> ProviderAnalysis | None:
    local = Local(response)

    async def run() -> ProviderAnalysis | None:
        async with gemini.offline_gemini(SecretStr(KEY), local) as provider:
            if expected is None:
                return await ProviderInvocationService(provider).analyze(doc)
            with pytest.raises(ProcessingError) as caught:
                await provider.analyze(doc)
            error = caught.value
            assert error.code is expected
            assert error.__context__ is error.__cause__ is None
            for marker in (KEY, MARKER, "https://"):
                assert marker not in repr((error.public(), error, error.__dict__))
            return None

    result = asyncio.run(run())
    assert local.closed
    assert len(local.requests) == attempts
    return result


@pytest.mark.parametrize("model", [gemini.PRIMARY, gemini.COMPARISON])
def test_request(model: str) -> None:
    os.environ.update(
        GOOGLE_GEMINI_BASE_URL="https://other.invalid",
        GOOGLE_GENAI_API_VERSION="v99",
        HTTPS_PROXY="http://proxy.invalid",
        GOOGLE_API_KEY="alternate",
        GEMINI_API_KEY="alternate",
    )
    local = Local(httpx2.Response(200, json=envelope()))
    original = ProviderAnalysis.model_json_schema()

    async def run() -> None:
        async with gemini.offline_gemini(SecretStr(KEY), local, model=model) as provider:
            service = ProviderInvocationService(provider)
            for doc in (DOC, ReceiptDocument(format=DocumentFormat.JPEG, content=JPEG)):
                assert (await service.analyze(doc)).transaction is None
                assert not local.closed

    from google import genai

    with patch.object(genai, "Client", wraps=genai.Client) as factory:
        asyncio.run(run())
        factory.assert_called_once()
        assert factory.call_args.kwargs["enterprise"] is False
        assert factory.call_args.kwargs["http_options"].retry_options.attempts == 1
    assert local.closed
    for r, (mime, data) in zip(
        local.requests, [("image/png", PNG), ("image/jpeg", JPEG)], strict=True
    ):
        assert r.method == "POST"
        assert (
            str(r.url)
            == f"https://generativelanguage.googleapis.com/v1/models/{model}:generateContent"
        )
        assert r.headers["x-goog-api-key"] == KEY
        assert r.headers["accept-encoding"] == "identity"
        assert set(r.extensions["timeout"].values()) == {20.0}
        payload = json.loads(r.content)
        assert set(payload) == {
            "contents",
            "systemInstruction",
            "generationConfig",
            "store",
            "cacheControl",
        }
        assert payload["store"] is False
        assert payload["cacheControl"] == {"mode": "OFF"}
        assert payload["systemInstruction"]["parts"] == [{"text": PROMPT}]
        assert PROMPT.startswith("ReceiptGuard extraction v1")
        inline = payload["contents"][0]["parts"][0]["inlineData"]
        assert inline["mime_type"] == mime
        assert base64.urlsafe_b64decode(inline["data"]) == data
        assert payload["generationConfig"] == {
            "candidateCount": 1,
            "maxOutputTokens": 2048,
            "responseMimeType": "application/json",
            "responseJsonSchema": generation_schema(),
        }
    assert ProviderAnalysis.model_json_schema() == original


def test_schema() -> None:
    source = ProviderAnalysis.model_json_schema()
    schema = generation_schema()
    assert len(schema["$defs"]) == 7
    assert set(schema["properties"]) == {
        "transaction",
        "document_type",
        "quality",
        "languages",
        "observations",
        "limitations",
    }
    for key, node in {"root": schema, **schema["$defs"]}.items():
        original = source if key == "root" else source["$defs"][key]
        if "enum" in node:
            assert node["enum"] == original["enum"]
            continue
        assert node["additionalProperties"] is False
        assert node.get("required") == original.get("required")
        # extraction-v1 never offers the later optional v2 fields.
        assert set(node["properties"]) == set(original["properties"]) - {
            "original_amount_line",
            "indicator",
        }
        for field, value in node["properties"].items():
            if "anyOf" in original["properties"][field]:
                assert value["anyOf"][1] == {"type": "null"}
            if field in {"amount", "fee"}:
                assert value["anyOf"][0]["type"] == "string"
    assert schema["properties"]["transaction"]["anyOf"][0] == {
        "$ref": "#/$defs/ExtractedTransaction"
    }
    for forbidden in (
        "AnalysisResult",
        "Evidence",
        "ReceiptDocument",
        "assessment",
        "approval",
        "pattern",
    ):
        assert forbidden not in json.dumps(schema)


@pytest.mark.parametrize(
    ("languages", "name"),
    [(["ENGLISH"], MARKER), (["BURMESE"], "မြန်မာ"), (["BURMESE", "ENGLISH"], "မောင် Test")],
)
def test_text(languages: list[str], name: str) -> None:
    text = (
        " \n"
        + json.dumps(
            {
                **json.loads(VALID),
                "languages": languages,
                "transaction": {
                    "amount": "100000000000000001.010000",
                    "sender_name": name,
                    "transaction_reference": "00071",
                },
            },
            ensure_ascii=False,
        )
        + "  "
    )
    with patch.object(
        gemini, "parse_provider_response", wraps=parsing.parse_provider_response
    ) as parse:
        result = invoke(httpx2.Response(200, json=envelope(text)))
        parse.assert_called_once_with(text, None, local_clock_only=True)
    assert result
    assert result.transaction
    assert result.transaction.amount
    assert result.transaction.amount.as_tuple() == Decimal("100000000000000001.010000").as_tuple()
    assert result.transaction.transaction_reference == "00071"
    assert result.transaction.sender_name == name
    assert list(result.languages) == languages


@pytest.mark.parametrize(
    ("fmt", "data", "code"),
    [
        (DocumentFormat.PDF, b"%PDF", Code.UNSUPPORTED_FILE),
        (DocumentFormat.PNG, b"%PDF", Code.INVALID_DOCUMENT),
        (DocumentFormat.JPEG, PNG, Code.INVALID_DOCUMENT),
        (DocumentFormat.PNG, PNG + b"x" * 1048576, Code.FILE_TOO_LARGE),
    ],
)
def test_input(fmt: DocumentFormat, data: bytes, code: Code) -> None:
    invoke(httpx2.Response(200), code, ReceiptDocument(format=fmt, content=data), 0)


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"candidates": []},
        {"candidates": [{}, {}]},
        {"candidates": [None]},
        {"candidates": envelope()["candidates"] * 2},
        envelope(""),
        envelope(MARKER),
        envelope(VALID[:-1] + ',"approval":true}'),
        envelope(VALID[:-1] + ',"quality":"UNKNOWN"}'),
        envelope(finish="MAX_TOKENS"),
        envelope(finish="SAFETY"),
        envelope(finish="CONTINUATION"),
        {**envelope(), "promptFeedback": {"blockReason": "SAFETY"}},
        {**envelope(), "continuationToken": "next"},
        {"candidates": [{**envelope()["candidates"][0], "safetyRatings": [{"blocked": True}]}]},
        *[
            {"candidates": [{"finishReason": "STOP", "content": {"parts": parts}}]}
            for parts in INVALID_PARTS
        ],
    ],
)
def test_invalid(body: dict[str, Any]) -> None:
    invoke(httpx2.Response(200, json=body), Code.INVALID_PROVIDER_OUTPUT)


@pytest.mark.parametrize("body", [b"", b"\xff", b'{"candidates":[],"candidates":[]}'])
def test_invalid_wire(body: bytes) -> None:
    invoke(httpx2.Response(200, content=body), Code.INVALID_PROVIDER_OUTPUT)


def test_generated_limit() -> None:
    invoke(httpx2.Response(200, json=envelope("x" * 131073)), Code.PROVIDER_RESPONSE_TOO_LARGE)


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (429, Code.PROVIDER_RATE_LIMITED),
        (503, Code.PROVIDER_UNAVAILABLE),
        (504, Code.PROVIDER_TIMEOUT),
        (302, Code.INVALID_PROVIDER_OUTPUT),
        *((s, Code.INTERNAL_ERROR) for s in (400, 401, 403, 404)),
    ],
)
def test_http(status: int, code: Code) -> None:
    invoke(
        httpx2.Response(status, text=KEY + MARKER, headers={"location": "https://other.invalid"}),
        code,
    )


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (httpx2.ReadTimeout(KEY), Code.PROVIDER_TIMEOUT),
        (httpx2.ConnectError(MARKER), Code.PROVIDER_UNAVAILABLE),
        (RuntimeError(KEY), Code.INTERNAL_ERROR),
    ],
)
def test_exception(error: Exception, code: Code) -> None:
    invoke(error, code)


class Stream(httpx2.AsyncByteStream):
    def __init__(self, *chunks: bytes, wait: bool = False) -> None:
        self.chunks = chunks
        self.wait = wait
        self.started = asyncio.Event()
        self.count = 0
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        self.started.set()
        if self.wait:
            await asyncio.Event().wait()
        for chunk in self.chunks:
            self.count += 1
            yield chunk

    async def aclose(self) -> None:
        self.closed = True


@pytest.mark.parametrize("status", [200, 503])
@pytest.mark.parametrize(
    ("headers", "count"),
    [
        ({}, 2),
        ({"transfer-encoding": "chunked"}, 2),
        ({"content-length": "1"}, 2),
        ({"content-length": str(MAX_ENVELOPE + 1)}, 0),
    ],
)
def test_stream_limit(status: int, headers: dict[str, str], count: int) -> None:
    stream = Stream(b"x" * MAX_ENVELOPE, b"x", b"unread")
    invoke(
        httpx2.Response(status, headers=headers, stream=stream), Code.PROVIDER_RESPONSE_TOO_LARGE
    )
    assert stream.closed
    assert stream.count == count


def test_exact_stream_limit() -> None:
    data = json.dumps(envelope()).encode()
    stream = Stream(data, b" " * (MAX_ENVELOPE - len(data)))
    assert invoke(httpx2.Response(200, stream=stream))
    assert stream.closed


@pytest.mark.parametrize("encoding", ["gzip", "br", "unknown"])
def test_encoding(encoding: str) -> None:
    stream = Stream(b"never read")
    invoke(
        httpx2.Response(200, stream=stream, headers={"content-encoding": encoding}),
        Code.INVALID_PROVIDER_OUTPUT,
    )
    assert stream.closed
    assert stream.count == 0


@pytest.mark.parametrize("cancel", [True, False])
def test_cancel_or_deadline(cancel: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    stream = Stream(wait=True)
    local = Local(httpx2.Response(200, stream=stream))
    assert gemini.DEADLINE_SECONDS == gemini.STANDARD_TIMEOUT.deadline_seconds == 25

    async def run() -> None:
        async with gemini.offline_gemini(SecretStr(KEY), local) as provider:
            if not cancel:
                monkeypatch.setattr(provider, "_deadline", 0)
            task = asyncio.create_task(provider.analyze(DOC))
            await asyncio.wait_for(stream.started.wait(), 2)
            if cancel:
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            else:
                with pytest.raises(ProcessingError) as exc:
                    await task
                assert exc.value.code is Code.PROVIDER_TIMEOUT
            assert stream.closed

    asyncio.run(run())
    assert local.closed
    assert len(local.requests) == 1


@pytest.mark.parametrize("name", [*gemini._UNSAFE_ENV, "bad_model", "blank"])
def test_composition_guards(name: str) -> None:
    os.environ[name] = "1"
    local = Local(httpx2.Response(200))

    async def run() -> None:
        async with gemini.offline_gemini(
            SecretStr("" if name == "blank" else KEY),
            local,
            model="bad" if name == "bad_model" else gemini.PRIMARY,
        ):
            pytest.fail("unsafe composition")

    with pytest.raises(ProcessingError):
        asyncio.run(run())
    assert not local.requests


def test_host_guard() -> None:
    local = Local(httpx2.Response(200))
    transport = BoundedTransport(local, gemini.PRIMARY)
    with pytest.raises(ProcessingError):
        asyncio.run(transport.handle_async_request(httpx2.Request("POST", "https://other.invalid")))
    assert not local.requests


def test_real_sdk_logging(
    caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    caplog.set_level("DEBUG")
    invoke(httpx2.Response(403, text=KEY + MARKER), Code.INTERNAL_ERROR)
    invoke(httpx2.Response(200, json=envelope(MARKER)), Code.INVALID_PROVIDER_OUTPUT)
    invoke(httpx2.ConnectError(KEY + MARKER), Code.PROVIDER_UNAVAILABLE)
    out, err = capsys.readouterr()
    for token in (
        KEY,
        MARKER,
        "generativelanguage",
        PROMPT,
        base64.urlsafe_b64encode(PNG).decode(),
    ):
        assert token not in out + err + caplog.text


def test_sdk_shutdown_and_raw_path() -> None:
    from google import genai
    from google.genai import client, types

    with (
        patch.object(
            client.AsyncClient, "aclose", autospec=True, side_effect=client.AsyncClient.aclose
        ) as async_close,
        patch.object(genai.Client, "close", autospec=True, side_effect=genai.Client.close) as close,
        patch.object(
            types.GenerateContentResponse,
            "_from_response",
            side_effect=AssertionError("automatic parsing"),
        ) as auto,
    ):
        assert invoke(httpx2.Response(200, json=envelope()))
        auto.assert_not_called()
        async_close.assert_awaited_once()
        close.assert_called_once()
