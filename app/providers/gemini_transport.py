"""Bound identity bytes before HTTPX2 or the SDK reads the whole response."""

from time import monotonic_ns

import httpx2

from app.errors import ProcessingError
from app.errors import ProcessingErrorCode as Code
from app.providers.gemini_diagnostics import Diagnostics, elapsed_ms

ORIGIN = "https://generativelanguage.googleapis.com"
MAX_ENVELOPE = 512 * 1024


class BoundedTransport(httpx2.AsyncBaseTransport):
    """Own the supplied streaming transport for the lifetime of one async client."""

    def __init__(
        self,
        inner: httpx2.AsyncBaseTransport,
        model: str,
        *,
        one_shot: bool = False,
        diagnostics: Diagnostics | None = None,
    ) -> None:
        self._diagnostics = diagnostics
        self._one_shot = one_shot
        self._spent = False
        self._inner = inner
        self._url = httpx2.URL(f"{ORIGIN}/v1/models/{model}:generateContent")

    async def aclose(self) -> None:
        await self._inner.aclose()

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        if (
            self._spent
            or request.method != "POST"
            # HTTPcore2 accepts target, TLS name and trace overrides via extensions.
            or request.extensions.keys() - {"timeout"}
            or "proxy-authorization" in request.headers
            or request.url != self._url
            or request.headers.get("host") != self._url.host
            or "authorization" in request.headers
            or "cookie" in request.headers
        ):
            raise ProcessingError(Code.INTERNAL_ERROR)
        # Consume the budget before yielding control, including failed attempts.
        self._spent = self._one_shot
        request.headers["accept-encoding"] = "identity"
        stats = self._diagnostics
        if stats is None:
            return await self._receive(request)
        start = monotonic_ns()
        stats.dispatch_count += 1
        try:
            return await self._receive(request)
        finally:
            stats.dispatch_ms = elapsed_ms(start)

    async def _receive(self, request: httpx2.Request) -> httpx2.Response:
        response = await self._inner.handle_async_request(request)
        try:
            stats = self._diagnostics
            if stats is not None:
                stats.headers_received = True
                stats.http_status = response.status_code
            body = await _read(response)
            if stats is not None:
                stats.body_complete = True
            if response.status_code != 200:
                # Keep only status for SDK error handling. Never relay Location or cookies.
                if response.status_code < 400:
                    raise ProcessingError(Code.INVALID_PROVIDER_OUTPUT)
                return httpx2.Response(
                    response.status_code, json={"error": {"code": response.status_code}}
                )
            try:
                text = body.decode("utf-8")
            except UnicodeError:
                raise ProcessingError(Code.INVALID_PROVIDER_OUTPUT) from None
            return httpx2.Response(200, text=text)
        finally:
            await response.aclose()


async def _read(response: httpx2.Response) -> bytearray:
    if response.headers.get("content-encoding", "identity").lower() != "identity":
        raise ProcessingError(Code.INVALID_PROVIDER_OUTPUT)
    length = response.headers.get("content-length")
    if length is not None:
        if not length.isascii() or not length.isdecimal() or len(length) > 20:
            raise ProcessingError(Code.INVALID_PROVIDER_OUTPUT)
        if int(length) > MAX_ENVELOPE:
            raise ProcessingError(Code.PROVIDER_RESPONSE_TOO_LARGE)
    if not isinstance(response.stream, httpx2.AsyncByteStream):
        raise ProcessingError(Code.INTERNAL_ERROR)
    body = bytearray()
    async for chunk in response.stream:
        if len(chunk) > MAX_ENVELOPE - len(body):
            raise ProcessingError(Code.PROVIDER_RESPONSE_TOO_LARGE)
        body.extend(chunk)
    if length is not None and len(body) != int(length):
        raise ProcessingError(Code.INVALID_PROVIDER_OUTPUT)
    return body
