"""Bounded Telegram cloud file protocol. Never follow a path supplied as a URL."""

import asyncio
import json
import re
from collections.abc import Callable
from io import BytesIO

import httpx
from pydantic import SecretStr

from app.errors import ProcessingError, ProcessingErrorCode
from app.logging_config import TELEGRAM_LOGGERS, suppress_provider_logs

TELEGRAM_LIMIT = 20_000_000
_DEADLINE = 25.0
_PATH = re.compile(r"(?:[A-Za-z0-9_-]+/){1,4}[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)?")
_HOST = "https://api.telegram.org"


def check_size(size: object, limit: int) -> None:
    if size is None:
        return
    if type(size) is not int or size <= 0:
        raise ProcessingError(ProcessingErrorCode.INVALID_DOCUMENT)
    if size > limit:
        raise ProcessingError(ProcessingErrorCode.FILE_TOO_LARGE)


async def _read(response: httpx.Response, limit: int, expected: int | None = None) -> bytes:
    headers = response.headers
    if (
        response.status_code != 200
        or headers.get("content-encoding", "identity").lower() != "identity"
        or "content-range" in headers
        or headers.get("transfer-encoding", "chunked").lower() != "chunked"
    ):
        raise ValueError
    length = headers.get("content-length")
    if length is not None:
        if "transfer-encoding" in headers or not re.fullmatch("[0-9]{1,16}", length):
            raise ValueError
        size = int(length)
        check_size(size, limit)
        if expected is not None and size != expected:
            raise ValueError
        expected = size
    with BytesIO() as buffer:
        async for chunk in response.aiter_raw():
            total = buffer.tell() + len(chunk)
            if total > limit:
                raise ProcessingError(ProcessingErrorCode.FILE_TOO_LARGE)
            if expected is not None and total > expected:
                raise ValueError
            buffer.write(chunk)
        if not buffer.tell() or (expected is not None and buffer.tell() != expected):
            raise ValueError
        return buffer.getvalue()


async def _fetch(
    client: httpx.AsyncClient, token: str, file_id: str, size: int | None, limit: int
) -> bytes:
    if not re.fullmatch(r"[0-9]{1,20}:[A-Za-z0-9_-]{1,128}", token):
        raise ValueError
    # PTB get_file expands file_path and probes local paths. Keep the relative
    # cloud path unmodified until it passes our own check. Bound JSON too.
    async with client.stream("POST", f"{_HOST}/bot{token}/getFile", data={"file_id": file_id}) as r:
        envelope = json.loads(await _read(r, 16_384))
    if envelope["ok"] is not True:
        raise ValueError
    info = envelope["result"]
    path = info["file_path"]
    if (
        info["file_id"] != file_id
        or not isinstance(path, str)
        or len(path) > 256
        or not _PATH.fullmatch(path)
    ):
        raise ValueError
    reported = info.get("file_size")
    check_size(reported, limit)
    if size is not None and reported is not None and size != reported:
        raise ValueError
    async with client.stream("GET", f"{_HOST}/file/bot{token}/{path}") as r:
        return await _read(r, limit, size if size is not None else reported)


async def download(
    transport: httpx.MockTransport, token: SecretStr, file_id: str, size: int | None, limit: int
) -> bytes:
    if not isinstance(transport, httpx.MockTransport):
        raise ProcessingError(ProcessingErrorCode.INVALID_DOCUMENT)
    return await _transfer(lambda: transport, token, file_id, size, limit)


async def _transfer(
    make_transport: Callable[[], httpx.AsyncBaseTransport],
    token: SecretStr,
    file_id: str,
    size: int | None,
    limit: int,
) -> bytes:
    """Own both responses for a single attempt. Drop all HTTP exception details."""
    # Also protect direct use outside TelegramCommands. Filters are idempotent.
    suppress_provider_logs(TELEGRAM_LOGGERS)
    limit = min(limit, TELEGRAM_LIMIT)
    check_size(size, limit)
    if type(file_id) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,512}", file_id):
        raise ProcessingError(ProcessingErrorCode.INVALID_DOCUMENT)
    code = ProcessingErrorCode.INTERNAL_ERROR
    try:
        async with (
            asyncio.timeout(_DEADLINE),
            httpx.AsyncClient(
                transport=make_transport(),
                trust_env=False,
                verify=True,
                follow_redirects=False,
                timeout=httpx.Timeout(10, connect=5),
                headers={"Accept-Encoding": "identity"},
            ) as client,
        ):
            return await _fetch(client, token.get_secret_value(), file_id, size, limit)
    except ProcessingError as exc:
        if exc.code is ProcessingErrorCode.FILE_TOO_LARGE:
            code = exc.code
    except Exception:
        code = ProcessingErrorCode.INTERNAL_ERROR
    raise ProcessingError(code)
