"""Gemini Developer API adapter. Default composition is offline."""

from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

import httpx2
from pydantic import SecretStr

from app.errors import ProcessingError
from app.errors import ProcessingErrorCode as Code
from app.providers.gemini_diagnostics import (
    Diagnostics,
    Failure,
    UsageDiagnostics,
    ValidationDiagnostics,
)
from app.providers.gemini_schema import (
    EXTRACTION_POLICIES,
    EXTRACTION_V1,
    EXTRACTION_V4,
    ExtractionPolicy,
)
from app.providers.gemini_transport import ORIGIN, BoundedTransport
from app.providers.parsing import checked_json_object, parse_provider_response
from app.providers.validation_diagnostics import EnvelopeReason, finish_label
from app.schemas.document import ReceiptDocument
from app.schemas.enums import DocumentFormat
from app.schemas.provider import ProviderAnalysis

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

    from google.genai.client import AsyncClient


@dataclass(frozen=True, slots=True)
class TimeoutPolicy:
    """HTTP read timeout and overall deadline. Never a retry or fallback."""

    name: str
    http_ms: int
    deadline_seconds: int


# STANDARD is the historical bound used by every earlier composition.
STANDARD_TIMEOUT = TimeoutPolicy("standard-20s", 20_000, 25)
# G5.6: G5.4-DEV-1 had two timeouts exactly at the 20 s HTTP bound while
# validated responses took up to 16.3 s. Only the separately authorized targeted
# evaluation opts in. Each request is still a single attempt.
EXTENDED_TIMEOUT = TimeoutPolicy("extended-40s", 40_000, 45)
TIMEOUT_POLICIES = (STANDARD_TIMEOUT, EXTENDED_TIMEOUT)

# Request image bounds. Only the separately authorized G5.10 session opts in to the larger one.
STANDARD_IMAGE_BYTES = 1024 * 1024
EXTENDED_IMAGE_BYTES = 2 * 1024 * 1024
IMAGE_LIMITS = (STANDARD_IMAGE_BYTES, EXTENDED_IMAGE_BYTES)

PRIMARY = "gemini-3.5-flash-lite"
COMPARISON = "gemini-3.8-flash"
DEADLINE_SECONDS = 25
_IMAGES = {
    DocumentFormat.PNG: ("image/png", b"\x89PNG\r\n\x1a\n"),
    DocumentFormat.JPEG: ("image/jpeg", b"\xff\xd8\xff"),
}
_UNSAFE_ENV = (
    "GOOGLE_GENAI_CLIENT_MODE",
    "GOOGLE_GENAI_REPLAYS_DIRECTORY",
    "GOOGLE_GENAI_REPLAY_ID",
    "GOOGLE_GENAI_HTTP_CLIENT",
    "GOOGLE_GENAI_USE_ENTERPRISE",
    "GOOGLE_GENAI_USE_VERTEXAI",
    "SSLKEYLOGFILE",
)


def _reject_sync(_request: httpx2.Request) -> httpx2.Response:
    raise ProcessingError(Code.INTERNAL_ERROR)


@asynccontextmanager
async def offline_gemini(
    key: SecretStr, transport: httpx2.MockTransport, *, model: str = PRIMARY
) -> AsyncIterator[GeminiProvider]:
    """Take ownership of a local mock on entry. No default network transport."""
    if not isinstance(transport, httpx2.MockTransport) or not key.get_secret_value().startswith(
        "SYNTHETIC-"
    ):
        raise ProcessingError(Code.INTERNAL_ERROR)
    async with _configured_gemini(key, lambda: transport, model, one_shot=False) as provider:
        yield provider


@asynccontextmanager
async def _configured_gemini(
    key: SecretStr,
    make_transport: Callable[[], httpx2.AsyncBaseTransport],
    model: str,
    *,
    one_shot: bool,
    diagnostics: Diagnostics | None = None,
    extraction: ExtractionPolicy = EXTRACTION_V1,
    timeout: TimeoutPolicy = STANDARD_TIMEOUT,
    max_image_bytes: int = STANDARD_IMAGE_BYTES,
) -> AsyncIterator[GeminiProvider]:
    """Compose with an explicit transport only, after rejecting ambient SDK modes."""
    if (
        model not in (PRIMARY, COMPARISON)
        or type(extraction) is not ExtractionPolicy
        or extraction not in EXTRACTION_POLICIES.values()
        or type(timeout) is not TimeoutPolicy
        or timeout not in TIMEOUT_POLICIES
        or max_image_bytes not in IMAGE_LIMITS
        or not key.get_secret_value().strip()
        or any(name in os.environ for name in _UNSAFE_ENV)
    ):
        if diagnostics is not None:
            diagnostics.failure = Failure.CONFIGURATION_FAILURE
        raise ProcessingError(Code.INTERNAL_ERROR)
    from app.logging_config import suppress_provider_logs

    suppress_provider_logs()
    from google import genai
    from google.genai import types

    with httpx2.Client(transport=httpx2.MockTransport(_reject_sync), trust_env=False) as sync:
        async with httpx2.AsyncClient(
            transport=BoundedTransport(
                make_transport(), model, one_shot=one_shot, diagnostics=diagnostics
            ),
            trust_env=False,
            follow_redirects=False,
        ) as http:
            options = types.HttpOptions(
                base_url=ORIGIN,
                api_version="v1",
                timeout=timeout.http_ms,
                retry_options=types.HttpRetryOptions(attempts=1),
                httpx_client=sync,
                httpx_async_client=http,
            )
            with genai.Client(
                enterprise=False, api_key=key.get_secret_value(), http_options=options
            ) as sdk:
                async with sdk.aio as client:
                    yield GeminiProvider(
                        client, model, diagnostics, extraction, timeout, max_image_bytes
                    )


class _RejectedError(ValueError):
    """Envelope rejection with a fixed reason. Carries no response content."""

    def __init__(self, reason: EnvelopeReason) -> None:
        super().__init__(reason.value)
        self.reason = reason


def _check_safety(item: object, reason: EnvelopeReason) -> None:
    if not isinstance(item, dict) or "blockReason" in item:
        raise _RejectedError(reason)
    ratings = item.get("safetyRatings", [])
    if not isinstance(ratings, list) or any(
        not isinstance(r, dict) or r.get("blocked", False) is not False for r in ratings
    ):
        raise _RejectedError(reason)


def _usage(envelope: dict[str, object], diagnostics: UsageDiagnostics) -> None:
    usage = envelope.get("usageMetadata")
    if isinstance(usage, dict):
        diagnostics.record_usage(
            usage.get("promptTokenCount"),
            usage.get("candidatesTokenCount"),
            usage.get("totalTokenCount"),
        )


def _extract(body: str | None, diagnostics: Diagnostics | None = None) -> str:
    from google.genai.types import FinishReason

    if not body:
        raise _RejectedError(EnvelopeReason.EMPTY_BODY)
    try:
        envelope = checked_json_object(body)
    except (ValueError, RecursionError):
        raise _RejectedError(EnvelopeReason.MALFORMED_ENVELOPE) from None
    if isinstance(diagnostics, ValidationDiagnostics):
        # G5.4: usage and finish reason are known even when the candidate is rejected.
        _usage(envelope, diagnostics)
        candidates = envelope.get("candidates")
        if isinstance(candidates, list) and len(candidates) == 1:
            first = candidates[0]
            if isinstance(first, dict):
                diagnostics.finish_reason = finish_label(first.get("finishReason"))
    _check_safety(envelope.get("promptFeedback", {}), EnvelopeReason.PROMPT_BLOCKED)
    candidates = envelope.get("candidates")
    if "continuationToken" in envelope or not isinstance(candidates, list) or len(candidates) != 1:
        raise _RejectedError(EnvelopeReason.CANDIDATE_COUNT)
    candidate = candidates[0]
    _check_safety(candidate, EnvelopeReason.CANDIDATE_BLOCKED)
    if candidate.get("finishReason") != FinishReason.STOP.value:
        raise _RejectedError(EnvelopeReason.FINISH_NOT_STOP)
    content = candidate.get("content")
    if not isinstance(content, dict) or content.get("role", "model") != "model":
        raise _RejectedError(EnvelopeReason.CONTENT_SHAPE)
    parts = content.get("parts")
    if not isinstance(parts, list) or len(parts) != 1:
        raise _RejectedError(EnvelopeReason.PART_SHAPE)
    part = parts[0]
    if (
        not isinstance(part, dict)
        or part.keys() - {"text", "thought", "thoughtSignature"}
        or part.get("thought", False) is not False
    ):
        raise _RejectedError(EnvelopeReason.PART_SHAPE)
    text = part.get("text")
    if not isinstance(text, str):
        raise _RejectedError(EnvelopeReason.PART_SHAPE)
    if isinstance(diagnostics, UsageDiagnostics) and not isinstance(
        diagnostics, ValidationDiagnostics
    ):
        _usage(envelope, diagnostics)
    return text


def _status_code(status: int) -> Code:
    if status in (408, 504):
        return Code.PROVIDER_TIMEOUT
    if status == 429:
        return Code.PROVIDER_RATE_LIMITED
    if status in (500, 502, 503):
        return Code.PROVIDER_UNAVAILABLE
    return Code.INTERNAL_ERROR


class GeminiProvider:
    """Borrow the composition root's configured client across invocations."""

    def __init__(
        self,
        client: AsyncClient,
        model: str,
        diagnostics: Diagnostics | None = None,
        extraction: ExtractionPolicy = EXTRACTION_V1,
        timeout: TimeoutPolicy = STANDARD_TIMEOUT,
        max_image_bytes: int = STANDARD_IMAGE_BYTES,
    ) -> None:
        self._diagnostics = diagnostics
        self._client = client
        self._model = model
        self._extraction = extraction
        self._deadline = timeout.deadline_seconds
        self._max_image_bytes = max_image_bytes

    async def analyze(self, document: ReceiptDocument) -> ProviderAnalysis:
        from google.genai import errors, types

        if document.format not in _IMAGES:
            raise ProcessingError(Code.UNSUPPORTED_FILE)
        if document.size_bytes > self._max_image_bytes:
            raise ProcessingError(Code.FILE_TOO_LARGE)
        mime, signature = _IMAGES[document.format]
        if not document.content.startswith(signature):
            raise ProcessingError(Code.INVALID_DOCUMENT)
        try:
            async with asyncio.timeout(self._deadline):
                response = await self._client.models.generate_content(
                    model=self._model,
                    contents=types.Content(
                        role="user",
                        parts=[types.Part.from_bytes(data=document.content, mime_type=mime)],
                    ),
                    config=types.GenerateContentConfig(
                        system_instruction=self._extraction.prompt,
                        store=False,
                        cache_control=types.RequestCacheControl(
                            mode=types.RequestCacheControlMode.OFF
                        ),
                        candidate_count=1,
                        max_output_tokens=self._extraction.max_output_tokens,
                        response_mime_type="application/json",
                        response_json_schema=self._extraction.schema(),
                        automatic_function_calling=types.AutomaticFunctionCallingConfig(
                            disable=True
                        ),
                        automatic_continuation=False,
                        should_return_http_response=True,
                    ),
                )
                raw = response.sdk_http_response
                validation = (
                    self._diagnostics
                    if isinstance(self._diagnostics, ValidationDiagnostics)
                    else None
                )
                try:
                    text = _extract(raw.body if raw else None, self._diagnostics)
                except ValueError as exc:
                    if validation is not None:
                        validation.reject_envelope(
                            exc.reason
                            if isinstance(exc, _RejectedError)
                            else EnvelopeReason.MALFORMED_ENVELOPE
                        )
                    raise ProcessingError(Code.INVALID_PROVIDER_OUTPUT) from None
                if self._diagnostics is not None:
                    self._diagnostics.candidate_accepted = True
                analysis = parse_provider_response(
                    text,
                    validation.reject_output if validation is not None else None,
                    local_clock_only=self._extraction != EXTRACTION_V4,
                )
                if self._diagnostics is not None:
                    self._diagnostics.analysis_validated = True
                return analysis
        except ProcessingError as exc:
            code = exc.code
        except (TimeoutError, httpx2.TimeoutException):
            code = Code.PROVIDER_TIMEOUT
        except (httpx2.NetworkError, httpx2.RemoteProtocolError) as exc:
            if self._diagnostics is not None:
                self._diagnostics.network_failure(exc)
            code = Code.PROVIDER_UNAVAILABLE
        except errors.APIError as exc:
            code = _status_code(exc.code)
            if self._diagnostics is not None and code in (
                Code.PROVIDER_UNAVAILABLE,
                Code.INTERNAL_ERROR,
            ):
                self._diagnostics.failure = (
                    Failure.PROVIDER_HTTP_ERROR
                    if self._diagnostics.http_status == exc.code
                    else Failure.SDK_API_ERROR
                )
        except Exception:
            code = Code.INTERNAL_ERROR
        raise ProcessingError(code)
