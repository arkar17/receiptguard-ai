"""Per-experiment progress only. No request, exception or payload references."""

import ssl
from dataclasses import dataclass
from enum import StrEnum
from time import monotonic_ns

import httpx2

from app.errors import ProcessingErrorCode as Code
from app.providers.validation_diagnostics import MAX_ISSUES, EnvelopeReason, Stage


class Failure(StrEnum):
    CONNECTION_FAILURE = "CONNECTION_FAILURE"
    TLS_FAILURE = "TLS_FAILURE"
    NETWORK_FAILURE = "NETWORK_FAILURE"
    SDK_API_ERROR = "SDK_API_ERROR"
    PROVIDER_HTTP_ERROR = "PROVIDER_HTTP_ERROR"
    RATE_LIMITED = "RATE_LIMITED"
    TIMEOUT = "TIMEOUT"
    RESPONSE_TOO_LARGE = "RESPONSE_TOO_LARGE"
    INVALID_RESPONSE = "INVALID_RESPONSE"
    CONFIGURATION_FAILURE = "CONFIGURATION_FAILURE"
    UNKNOWN_INTERNAL_FAILURE = "UNKNOWN_INTERNAL_FAILURE"
    CANCELLED = "CANCELLED"


def elapsed_ms(start: int) -> float:
    return (monotonic_ns() - start) / 1_000_000


@dataclass(slots=True)
class Diagnostics:
    dispatch_count: int = 0
    http_status: int | None = None
    headers_received: bool = False
    body_complete: bool = False
    candidate_accepted: bool = False
    analysis_validated: bool = False
    service_revalidated: bool = False
    dispatch_ms: float | None = None
    invocation_ms: float | None = None
    experiment_ms: float | None = None
    code: Code | None = None
    failure: Failure | None = None

    def network_failure(self, error: httpx2.NetworkError | httpx2.RemoteProtocolError) -> None:
        self.failure = Failure.NETWORK_FAILURE
        if isinstance(error, httpx2.ConnectError):
            self.failure = Failure.CONNECTION_FAILURE
            # HTTPX2 and HTTPcore2 wrap SSL errors with explicit causes.
            cause: BaseException | None = error.__cause__
            for _ in range(4):
                if cause is None:
                    break
                if isinstance(cause, ssl.SSLError):
                    self.failure = Failure.TLS_FAILURE
                    break
                cause = cause.__cause__

    def fail(self, code: Code) -> None:
        self.code = code
        if self.failure is not None:
            return
        self.failure = {
            Code.PROVIDER_RATE_LIMITED: Failure.RATE_LIMITED,
            Code.PROVIDER_TIMEOUT: Failure.TIMEOUT,
            Code.PROVIDER_RESPONSE_TOO_LARGE: Failure.RESPONSE_TOO_LARGE,
            Code.INVALID_PROVIDER_OUTPUT: Failure.INVALID_RESPONSE,
            Code.INVALID_DOCUMENT: Failure.CONFIGURATION_FAILURE,
        }.get(code, Failure.UNKNOWN_INTERNAL_FAILURE)


@dataclass(slots=True)
class UsageDiagnostics(Diagnostics):
    """Opt-in counters for development evaluation only. Never retain SDK objects."""

    prompt_tokens: int | None = None
    candidate_tokens: int | None = None
    total_tokens: int | None = None

    def record_usage(self, prompt: object, candidates: object, total: object) -> None:
        def count(value: object) -> int | None:
            return value if type(value) is int and 0 <= value <= 2**31 - 1 else None

        self.prompt_tokens = count(prompt)
        self.candidate_tokens = count(candidates)
        self.total_tokens = count(total)


@dataclass(slots=True)
class ValidationDiagnostics(UsageDiagnostics):
    """G5.4 development evaluation only. Fixed vocabularies, never values."""

    finish_reason: str | None = None
    envelope_reason: EnvelopeReason | None = None
    validation_stage: Stage | None = None
    validation_issues: tuple[tuple[str, str], ...] = ()

    def reject_envelope(self, reason: EnvelopeReason) -> None:
        self.validation_stage = Stage.ENVELOPE
        self.envelope_reason = reason

    def reject_output(self, stage: Stage, found: tuple[tuple[str, str], ...]) -> None:
        self.validation_stage = stage
        self.validation_issues = found[:MAX_ISSUES]
