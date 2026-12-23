"""Shared pinned evaluation primitives. The initial live run is spent."""

import logging
import os
import stat
import sys
from collections.abc import Callable
from hashlib import sha256
from pathlib import Path
from time import monotonic_ns
from typing import Literal

import httpx2
from app.config import AppSettings, load_settings
from app.errors import ProcessingError
from app.errors import ProcessingErrorCode as Code
from app.gemini_experiment import _CONFLICTS
from app.gemini_experiment import _network_transport as _network_transport
from app.logging_config import suppress_provider_logs
from app.providers.base import AIProvider
from app.providers.gemini import PRIMARY, _configured_gemini
from app.providers.gemini_diagnostics import UsageDiagnostics, elapsed_ms
from app.schemas.common import Contract
from app.schemas.document import ReceiptDocument
from app.schemas.enums import DocumentFormat
from app.schemas.provider import ProviderAnalysis
from app.services.assessment import POLICY_VERSION, ReceiptAssessmentService
from app.services.file_inspection import ReceiptUpload
from pydantic import Field

from tools.dataset import MANIFEST, OUTPUT, Dataset, Sample
from tools.dataset import ROOT as ROOT
from tools.metrics import LANGUAGES, Failure, Result, Summary, score, summarize

AUTHORIZATION = "--authorize-g5-3-2-development-once"
MANIFEST_SHA = "21ebcb8d40af4b4c1eec4c7a04e1edcb7ecddf8aeb070fe136df4e27450c5397"
LIMIT = 14
type Factory = Callable[[], httpx2.AsyncBaseTransport]
type Plan = tuple[tuple[Sample, bytes], ...]


def _read(path: Path, digest: str) -> bytes:
    # Reject symbolic links, devices and unbounded inputs before decoding.
    if path.resolve(strict=True) != path or not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("unapproved path")
    with path.open("rb") as file:
        data = file.read(2**20 + 1)
    if len(data) > 2**20 or sha256(data).hexdigest() != digest:
        raise ValueError("integrity failure")
    return data


def _plan() -> Plan:
    folder = ROOT / "evaluations"
    dataset = Dataset.model_validate_json(_read(folder / MANIFEST.name, MANIFEST_SHA))
    plan = tuple(
        (s, _read(folder / OUTPUT.name / f"{s.sample_id}.png", s.sha256))
        for s in dataset.samples
        if s.partition == "development"
    )
    if len(plan) != LIMIT:
        raise ValueError("development count")
    return plan


class _Budget:
    def __init__(self, plan: Plan):
        self.allowed = {s.sample_id: s.sha256 for s, _ in plan if s.partition == "development"}
        self.spent: set[str] = set()

    def spend(self, sample: Sample) -> None:
        if (
            len(self.spent) >= LIMIT
            or sample.sample_id in self.spent
            or self.allowed.get(sample.sample_id) != sample.sha256
        ):
            raise ProcessingError(Code.INTERNAL_ERROR)
        self.spent.add(sample.sample_id)


class _Dispatch(httpx2.AsyncBaseTransport):
    """Inside the existing one-shot destination and response guard."""

    def __init__(self, inner: httpx2.AsyncBaseTransport, budget: _Budget, sample: Sample):
        self.inner = inner
        self.budget = budget
        self.sample = sample

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        self.budget.spend(self.sample)
        return await self.inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self.inner.aclose()


class _Capture:
    """Check prepared content and retain structured claims only for local scoring."""

    def __init__(self, provider: AIProvider, digest: str):
        self.provider = provider
        self.digest = digest
        self.claims: ProviderAnalysis | None = None

    async def analyze(self, document: ReceiptDocument) -> ProviderAnalysis:
        if (
            document.format != DocumentFormat.PNG
            or sha256(document.content).hexdigest() != self.digest
        ):
            raise ProcessingError(Code.INVALID_DOCUMENT)
        self.claims = await self.provider.analyze(document)
        return self.claims


async def _one(
    settings: AppSettings, sample: Sample, data: bytes, budget: _Budget, factory: Factory
) -> Result:
    start = monotonic_ns()
    stats = UsageDiagnostics()
    failure: Failure = "internal_failure"
    try:
        async with _configured_gemini(
            settings.require_gemini_api_key(),
            lambda: _Dispatch(factory(), budget, sample),
            PRIMARY,
            one_shot=True,
            diagnostics=stats,
        ) as provider:
            capture = _Capture(provider, sample.sha256)
            assessment = await ReceiptAssessmentService(capture, settings).assess(
                ReceiptUpload(data, "sample.png", "image/png")
            )
        if capture.claims is None or stats.dispatch_count != 1:
            raise ProcessingError(Code.INTERNAL_ERROR)
        return score(
            sample,
            capture.claims,
            assessment,
            attempts=1,
            elapsed_ms=elapsed_ms(start),
            prompt_tokens=stats.prompt_tokens,
            candidate_tokens=stats.candidate_tokens,
            total_tokens=stats.total_tokens,
        )
    except ProcessingError as exc:
        code = exc.code
        if code in (Code.INVALID_PROVIDER_OUTPUT, Code.PROVIDER_RESPONSE_TOO_LARGE):
            failure = "invalid_response"
        elif code in (Code.INVALID_DOCUMENT, Code.UNSUPPORTED_FILE, Code.FILE_TOO_LARGE):
            failure = "input_failure"
        elif (
            stats.http_status == 200
            and not stats.analysis_validated
            and code == Code.INTERNAL_ERROR
        ):
            failure = "invalid_response"
        elif stats.dispatch_count and not stats.analysis_validated:
            failure = "provider_failure"
    except Exception:
        code = Code.INTERNAL_ERROR
    return Result(
        sample_id=sample.sample_id,
        category=sample.category,
        language=sample.language,
        attempts=int(sample.sample_id in budget.spent),
        elapsed_ms=elapsed_ms(start),
        failure=failure,
        error=code,
    )


class Report(Contract):
    mode: Literal["MOCK - NOT AI PERFORMANCE", "LIVE DEVELOPMENT"]
    dataset: Literal["G5.1-R1"] = "G5.1-R1"
    manifest_sha256: str = MANIFEST_SHA
    model: str = PRIMARY
    prompt: Literal["extraction-v1"] = "extraction-v1"
    policy: str = POLICY_VERSION
    planned: int = LIMIT
    elapsed_ms: float
    rows: tuple[Result, ...] = Field(max_length=LIMIT)
    overall: Summary
    languages: dict[str, Summary]
    limitations: tuple[str, ...] = (
        "Programmatic controls and edits only. No authenticity, AI-origin or settlement labels.",
        "Myanmar review pending. Clear readability is provisional. Degraded inputs are ungraded.",
        "G5-E01 open. Both text spans are diagnostic. No explanation-quality scores.",
        "Dispatches are attempts. Tokens cover reported rows only. Cost is unknown.",
    )

    def markdown(self) -> str:
        lines = [
            f"# {self.mode}",
            f"{self.dataset} / {self.manifest_sha256}",
            f"{self.model} / {self.prompt} / {self.policy}",
            f"Processed {len(self.rows)} of {self.planned} in {self.elapsed_ms:.1f} ms",
            *self.limitations,
        ]
        for name, summary in {"overall": self.overall, **self.languages}.items():
            lines.append(f"## {name}")
            for heading, counts in (
                ("Categories", summary.categories),
                ("Counts", summary.counts),
                ("Reported quality", summary.readability),
            ):
                lines.append(f"- {heading} " + ", ".join(f"{k}={v}" for k, v in counts.items()))
            lines.append(
                "Observed tokens "
                + ", ".join(f"{k}={v}" for k, v in summary.observed_tokens.items())
            )
            for metric, r in {**summary.rates, **summary.extraction}.items():
                text = "undefined" if r.value is None else f"{r.value:.2%}"
                lines.append(f"- {metric} {r.numerator}/{r.denominator} ({text})")
        for row in self.rows:
            lines.append(f"## {row.sample_id} / {row.language} / {row.status or row.failure}")
            lines.append(
                f"{row.elapsed_ms:.1f} ms / attempts {row.attempts} / quality {row.quality}"
                f" / error {row.error} / tokens (prompt, candidates, total) "
                f"{row.prompt_tokens}, {row.candidate_tokens}, {row.total_tokens}"
            )
            lines.append(", ".join(f"{k}={v}" for k, v in row.fields.items()))
            lines.extend(
                f"- {e.source} / {e.category} / {e.severity or 'no severity'}" for e in row.evidence
            )
        return "\n\n".join(lines)


def _runtime(factory: Factory) -> tuple[AppSettings, Factory]:
    live = factory is _network_transport
    if any(name in os.environ for name in _CONFLICTS):
        raise ProcessingError(Code.INTERNAL_ERROR)
    settings = load_settings(env_file=None)
    key = settings.require_gemini_api_key().get_secret_value()
    if not key.isascii() or not key.isprintable() or " " in key:
        raise ProcessingError(Code.INTERNAL_ERROR)
    if not live and not key.startswith("SYNTHETIC-"):
        raise ProcessingError(Code.INTERNAL_ERROR)

    def transport() -> httpx2.AsyncBaseTransport:
        inner = factory()
        if not live and not isinstance(inner, httpx2.MockTransport):
            raise ProcessingError(Code.INTERNAL_ERROR)
        return inner

    suppress_provider_logs()
    return settings, transport


def _report(
    rows: tuple[Result, ...], duration: float, *, live: bool, planned: int = LIMIT
) -> Report:
    return Report(
        mode="LIVE DEVELOPMENT" if live else "MOCK - NOT AI PERFORMANCE",
        elapsed_ms=duration,
        planned=planned,
        rows=rows,
        overall=summarize(rows),
        languages={
            lang: summarize(tuple(r for r in rows if r.language == lang)) for lang in LANGUAGES
        },
    )


async def _evaluate(factory: Factory, *, authorization: str | None = None) -> Report:
    # Retain the full synthetic HTTP regression path. Never repeat the live prefix.
    if factory is _network_transport or authorization is not None:
        raise ProcessingError(Code.UNAUTHORIZED_USER)
    start = monotonic_ns()
    plan = _plan()
    settings, transport = _runtime(factory)
    logger = logging.getLogger("PIL")
    previous = logger.level
    logger.setLevel(logging.WARNING)
    budget = _Budget(plan)
    results = []
    try:
        for sample, data in plan:
            row = await _one(settings, sample, data, budget, transport)
            results.append(row)
            if row.failure or len(budget.spent) >= LIMIT:
                break
    finally:
        logger.setLevel(previous)
    rows = tuple(results)
    return _report(rows, elapsed_ms(start), live=False)


def main(argv: list[str]) -> int:
    print("DISABLED", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
