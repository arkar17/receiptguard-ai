"""G2.2 preparation only. No execution without explicit owner authorization."""

import asyncio
import hashlib
import json
import os
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from time import monotonic_ns

import httpx2

from app.config import ConfigurationError, MissingCredentialError, load_settings
from app.errors import ProcessingError, ProcessingErrorCode
from app.providers.gemini import PRIMARY, _configured_gemini
from app.providers.gemini_diagnostics import Diagnostics, Failure, elapsed_ms
from app.schemas.document import ReceiptDocument
from app.schemas.enums import DocumentFormat
from app.services.provider_invocation import ProviderInvocationService
from app.synthetic_comparison import compare_sample, legacy_outcome

_AUTHORIZATION = "--authorize-g2-2-one-synthetic-request"
_FIXTURE = Path(__file__).resolve().parents[1] / "tests/fixtures/gemini_test_only.png"
_DIGEST = "1caa0cbfb9e78f87a279cd47d7bdac3be447e369c37f4b15679f4255de65b3d7"
_CONFLICTS = (
    "GOOGLE_API_KEY",
    "GOOGLE_APPLICATION_CREDENTIALS",
    "GOOGLE_GEMINI_BASE_URL",
    "GOOGLE_VERTEX_BASE_URL",
    "GOOGLE_GENAI_API_VERSION",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
)


def _network_transport() -> httpx2.AsyncHTTPTransport:
    return httpx2.AsyncHTTPTransport(
        verify=True,
        trust_env=False,
        proxy=None,
        retries=0,
        limits=httpx2.Limits(max_connections=1, max_keepalive_connections=0),
    )


def _fixture() -> ReceiptDocument:
    with _FIXTURE.open("rb") as source:
        data = source.read(1024 * 1024 + 1)
    if len(data) > 1024 * 1024 or hashlib.sha256(data).hexdigest() != _DIGEST:
        raise ProcessingError(ProcessingErrorCode.INVALID_DOCUMENT)
    return ReceiptDocument(format=DocumentFormat.PNG, content=data)


@dataclass(slots=True)
class _Report:
    stats: Diagnostics = field(default_factory=Diagnostics)
    comparison: dict[str, object] | None = None

    def render(self) -> str:
        return json.dumps(
            {
                "fixture": "PINNED_SYNTHETIC_RECEIPT",
                "model": PRIMARY,
                "prompt_version": "extraction-v1",
                "ground_truth": "G2.1-R",
                "dispatch_attempted": self.stats.dispatch_count > 0,
                "provider": asdict(self.stats),
                "evaluation": self.comparison,
            },
            ensure_ascii=True,
            separators=(",", ":"),
        )


async def _experiment(
    make_transport: Callable[[], httpx2.AsyncBaseTransport], report: _Report | None = None
) -> str:
    stats = report.stats if report is not None else Diagnostics()
    start = monotonic_ns()
    try:
        return await _invoke(make_transport, stats, report)
    except asyncio.CancelledError:
        stats.failure = Failure.CANCELLED
        raise
    except ProcessingError as error:
        stats.fail(error.code)
        raise
    except (ConfigurationError, MissingCredentialError):
        stats.failure = Failure.CONFIGURATION_FAILURE
    except Exception:
        stats.failure = Failure.UNKNOWN_INTERNAL_FAILURE
    finally:
        stats.experiment_ms = elapsed_ms(start)
    stats.fail(ProcessingErrorCode.INTERNAL_ERROR)
    raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)


async def _invoke(
    make_transport: Callable[[], httpx2.AsyncBaseTransport],
    stats: Diagnostics,
    report: _Report | None,
) -> str:
    if any(name in os.environ for name in _CONFLICTS):
        stats.failure = Failure.CONFIGURATION_FAILURE
        raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)
    document = _fixture()
    key = load_settings(env_file=None).require_gemini_api_key()
    value = key.get_secret_value()
    if not value.isascii() or not value.isprintable() or " " in value:
        stats.failure = Failure.CONFIGURATION_FAILURE
        raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)
    async with _configured_gemini(
        key, make_transport, PRIMARY, one_shot=True, diagnostics=stats
    ) as provider:
        start = monotonic_ns()
        try:
            result = await ProviderInvocationService(provider).analyze(document)
            stats.service_revalidated = True
        finally:
            stats.invocation_ms = elapsed_ms(start)
    if report is not None:
        report.comparison = compare_sample(result)
    return legacy_outcome(result)


def _run(argv: list[str], make_transport: Callable[[], httpx2.AsyncBaseTransport]) -> int:
    detailed = argv == [_AUTHORIZATION, "--diagnostics"]
    if not detailed and argv != [_AUTHORIZATION]:
        print("DISABLED")
        return 2
    report = _Report() if detailed else None
    try:
        outcome = asyncio.run(_experiment(make_transport, report))
    except ProcessingError as error:
        outcome = error.code.value
    except KeyboardInterrupt:
        outcome = "INTERRUPTED"
    except Exception:
        outcome = ProcessingErrorCode.INTERNAL_ERROR.value
    if report is not None:
        print(report.render())
    print(outcome)
    return 0 if outcome == "SAMPLE_FIELDS_MATCH" else 1


if __name__ == "__main__":
    raise SystemExit(_run(sys.argv[1:], _network_transport))
