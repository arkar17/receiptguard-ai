"""G5.6 targeted development evaluation (G5.6-TGT-1). Separately authorized. No CLI paths.

Six development samples chosen for the failure modes seen in G5.4-DEV-1, with
extraction-v3, decision policy G5.6-v3 and the extended 40 s timeout. Same
ledger discipline as G5.4-DEV-1: a durable reservation before each single
dispatch, an immutable sanitized row after it, no retries, no fallback model,
a cumulative budget and stop rules for unsafe failures. A fixed pause between
dispatches spaces requests; it never repeats one. Acceptance criteria are fixed
in tools.metrics_v3 before execution. Held-out samples are never loaded.
"""

import asyncio
import logging
import os
import sys
from pathlib import Path
from time import monotonic_ns
from typing import Literal

from app.config import AppSettings
from app.errors import ProcessingError
from app.errors import ProcessingErrorCode as Code
from app.providers.gemini import EXTENDED_TIMEOUT, PRIMARY, _configured_gemini
from app.providers.gemini_diagnostics import ValidationDiagnostics, elapsed_ms
from app.providers.gemini_schema import EXTRACTION_V3
from app.schemas.common import Contract
from app.services.assessment import POLICY_V3, ReceiptAssessmentService
from app.services.file_inspection import ReceiptUpload
from pydantic import Field

from tools import development_eval as base
from tools import development_eval_v2 as v2
from tools.dataset import HELD_OUT, Sample
from tools.metrics import Failure, Summary, summarize
from tools.metrics_v2 import Issue, tallies
from tools.metrics_v3 import Criterion, ResultV3, evaluate, score_v3, verdict
from tools.preserved_artifacts import ALL_PRESERVED, G56_TGT_1, PRESERVED

AUTHORIZATION = "--authorize-g5-6-targeted-development"
RUN: Literal["G5.6-TGT-1"] = "G5.6-TGT-1"
SAMPLES = (
    "f04-clean",
    "f05-clean",
    "f05-modified",
    "f02-modified",
    "f04-low_quality",
    "f07-modified",
)
CEILING = len(SAMPLES)
PAUSE_SECONDS = 5.0
type Mode = Literal["MOCK - NOT AI PERFORMANCE", "LIVE DEVELOPMENT"]
type Stop = v2.Stop


class Reservation(Contract):
    run: Literal["G5.6-TGT-1"] = RUN
    sample_id: str = Field(pattern=r"^f[0-9]{2}-(clean|modified|low_quality|non_receipt)$")
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    mode: Mode
    model: str = PRIMARY
    extraction: Literal["extraction-v3"] = "extraction-v3"
    policy: Literal["G5.6-v3"] = "G5.6-v3"
    timeout: Literal["extended-40s"] = "extended-40s"
    manifest_sha256: str = base.MANIFEST_SHA


class ReportV3(Contract):
    run: Literal["G5.6-TGT-1"] = RUN
    mode: Mode
    dataset: Literal["G5.1-R1"] = "G5.1-R1"
    manifest_sha256: str = base.MANIFEST_SHA
    model: str = PRIMARY
    extraction: Literal["extraction-v3"] = "extraction-v3"
    policy: Literal["G5.6-v3"] = "G5.6-v3"
    timeout: Literal["extended-40s"] = "extended-40s"
    planned: int = CEILING
    authorized_dispatches: int = Field(ge=1, le=CEILING)
    reserved: int = Field(ge=0, le=CEILING)
    dispatched: int = Field(ge=0, le=CEILING)
    uncertain: tuple[str, ...] = ()
    stop: Stop
    rows: tuple[ResultV3, ...] = Field(max_length=CEILING)
    overall: Summary
    tallies: dict[str, dict[str, int]]
    criteria: tuple[Criterion, ...]
    verdict: Literal["PASS", "FAIL", "INCOMPLETE"]
    detection_readiness: Literal["NOT ESTABLISHED"] = "NOT ESTABLISHED"
    limitations: tuple[str, ...] = (
        "Six targeted development samples. Not a held-out result and not evidence of accuracy.",
        "Criteria C1-C4 can be met by abstaining. A pass does not show detection ability.",
        "Programmatic controls and edits only. No authenticity, AI-origin or settlement labels.",
        "Dispatches are attempts. Tokens cover reported rows only. Cost is unknown.",
    )

    def markdown(self) -> str:
        lines = [
            f"# {self.mode} — {self.run}",
            f"{self.dataset} / {self.manifest_sha256}",
            f"{self.model} / {self.extraction} / {self.policy} / {self.timeout}",
            f"Stop {self.stop} / processed {len(self.rows)} of {self.planned} / reserved "
            f"{self.reserved} / dispatched {self.dispatched} / authorized "
            f"{self.authorized_dispatches}",
            f"Uncertain reservations: {', '.join(self.uncertain) or 'none'}",
            f"Targeted verdict {self.verdict} / detection readiness {self.detection_readiness}",
            *self.limitations,
            "## Acceptance criteria",
            *(f"- {c.code} {c.outcome}: {c.text}" for c in self.criteria),
        ]
        for name, counts in self.tallies.items():
            lines.append(f"- {name} " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
        lines.append("- Counts " + ", ".join(f"{k}={v}" for k, v in self.overall.counts.items()))
        for row in self.rows:
            lines.append(f"## {row.sample_id} / {row.language} / {row.status or row.failure}")
            lines.append(
                f"attempts {row.attempts} / reason {row.reason} / local {row.local_quality} / "
                f"amount check {row.amount_check} / transcription {row.amount_transcription} / "
                f"error {row.error} / http {row.http_status} / transport {row.transport_failure} "
                f"/ finish {row.finish_reason} / envelope {row.envelope_reason} / stage "
                f"{row.validation_stage} / dispatch ms {row.dispatch_ms} / tokens "
                f"{row.total_tokens}"
            )
            lines.append(", ".join(f"{k}={v}" for k, v in row.fields.items()))
            lines.extend(f"- issue {i.path} / {i.kind}" for i in row.validation_issues)
            lines.extend(
                f"- {e.source} / {e.category} / {e.severity or 'no severity'} / "
                f"{e.indicator or 'no indicator'}"
                for e in row.evidence
            )
        return "\n\n".join(lines)


def _output() -> Path:
    return base.ROOT / "evaluations/g5.6-targeted-dev"


def preserved_state() -> str:
    """Verify every preserved artifact that is present. Raise on any change."""
    present = 0
    for name, digest in PRESERVED.items():
        path = base.ROOT / "evaluations" / name
        if os.path.lexists(path):
            base._read(path, digest)
            present += 1
    return f"preserved {present}/{len(PRESERVED)} present and unchanged"


def verify_preserved() -> str:
    """Verify every historical and targeted artifact that is present. Raise on any change."""
    present = 0
    for name, digest in ALL_PRESERVED.items():
        path = base.ROOT / "evaluations" / name
        if os.path.lexists(path):
            base._read(path, digest)
            present += 1
    return f"preserved {present}/{len(ALL_PRESERVED)} present and unchanged"


def _plan() -> base.Plan:
    full = base._plan()
    v2._check_plan(full)
    by_id = {s.sample_id: (s, data) for s, data in full}
    plan = tuple(by_id[i] for i in SAMPLES)
    if any(s.partition != "development" or int(s.family[1:]) in HELD_OUT for s, _ in plan):
        raise ValueError("unexpected targeted plan")
    return plan


def _ledger(folder: Path, plan: base.Plan, mode: Mode) -> tuple[dict[str, ResultV3], set[str]]:
    samples = {s.sample_id: s for s, _ in plan}
    reserved: set[str] = set()
    rows: dict[str, ResultV3] = {}
    for path in (folder / "reservations").iterdir():
        sample_id = path.name.removesuffix(".json")
        sample = samples.get(sample_id)
        if sample is None or path.name != f"{sample_id}.json":
            raise ValueError("unexpected reservation")
        entry = Reservation.model_validate_json(path.read_bytes())
        if entry != Reservation(sample_id=sample_id, sha256=sample.sha256, mode=mode):
            raise ValueError("reservation metadata differs")
        reserved.add(sample_id)
    for path in (folder / "rows").iterdir():
        sample_id = path.name.removesuffix(".json")
        if sample_id not in reserved or path.name != f"{sample_id}.json":
            raise ValueError("row without reservation")
        row = ResultV3.model_validate_json(path.read_bytes())
        sample = samples[sample_id]
        if (row.sample_id, row.category, row.language) != (
            sample.sample_id,
            sample.category,
            sample.language,
        ):
            raise ValueError("unexpected row")
        rows[sample_id] = row
    return rows, reserved


def _transport(stats: ValidationDiagnostics) -> dict[str, object]:
    return {
        "http_status": stats.http_status
        if stats.http_status is not None and 100 <= stats.http_status <= 599
        else None,
        "transport_failure": stats.failure,
        "headers_received": stats.headers_received,
        "body_complete": stats.body_complete,
        "dispatch_ms": stats.dispatch_ms,
    }


def _failure_row(
    sample: Sample,
    stats: ValidationDiagnostics,
    attempts: int,
    began: int,
    failure: Failure,
    code: Code,
) -> ResultV3:
    return ResultV3(
        sample_id=sample.sample_id,
        category=sample.category,
        language=sample.language,
        attempts=attempts,
        elapsed_ms=elapsed_ms(began),
        failure=failure,
        error=code,
        prompt_tokens=stats.prompt_tokens,
        candidate_tokens=stats.candidate_tokens,
        total_tokens=stats.total_tokens,
        finish_reason=stats.finish_reason,
        envelope_reason=stats.envelope_reason,
        validation_stage=stats.validation_stage,
        validation_issues=tuple(Issue(path=p, kind=k) for p, k in stats.validation_issues),
        **_transport(stats),  # type: ignore[arg-type]
    )


async def _one(
    settings: AppSettings,
    sample: Sample,
    data: bytes,
    budget: base._Budget,
    factory: base.Factory,
) -> ResultV3:
    began = monotonic_ns()
    stats = ValidationDiagnostics()
    failure: Failure = "internal_failure"
    try:
        async with _configured_gemini(
            settings.require_gemini_api_key(),
            lambda: base._Dispatch(factory(), budget, sample),
            PRIMARY,
            one_shot=True,
            diagnostics=stats,
            extraction=EXTRACTION_V3,
            timeout=EXTENDED_TIMEOUT,
        ) as provider:
            capture = base._Capture(provider, sample.sha256)
            assessment = await ReceiptAssessmentService(capture, settings, POLICY_V3).assess(
                ReceiptUpload(data, "sample.png", "image/png")
            )
        if capture.claims is None or stats.dispatch_count != 1:
            raise ProcessingError(Code.INTERNAL_ERROR)
        row = score_v3(
            sample,
            capture.claims,
            assessment,
            attempts=1,
            elapsed_ms=elapsed_ms(began),
            prompt_tokens=stats.prompt_tokens,
            candidate_tokens=stats.candidate_tokens,
            total_tokens=stats.total_tokens,
            finish_reason=stats.finish_reason,
        )
        return row.model_copy(update=_transport(stats))
    except ProcessingError as exc:
        code = exc.code
        if code in (Code.INVALID_PROVIDER_OUTPUT, Code.PROVIDER_RESPONSE_TOO_LARGE):
            failure = "invalid_response"
        elif code in (Code.INVALID_DOCUMENT, Code.UNSUPPORTED_FILE, Code.FILE_TOO_LARGE):
            failure = "input_failure"
        elif stats.dispatch_count and not stats.analysis_validated:
            failure = "provider_failure"
    except Exception:
        code = Code.INTERNAL_ERROR
    attempts = int(sample.sample_id in budget.spent)
    return _failure_row(sample, stats, attempts, began, failure, code)


def _report(
    rows: tuple[ResultV3, ...], *, live: bool, authorized: int, reserved: set[str], stop: Stop
) -> ReportV3:
    criteria = evaluate(rows)
    return ReportV3(
        mode="LIVE DEVELOPMENT" if live else "MOCK - NOT AI PERFORMANCE",
        authorized_dispatches=authorized,
        reserved=len(reserved),
        dispatched=sum(r.attempts for r in rows),
        uncertain=tuple(sorted(reserved - {r.sample_id for r in rows})),
        stop=stop,
        rows=rows,
        overall=summarize(rows),
        tallies=tallies(rows),  # type: ignore[arg-type]
        criteria=criteria,
        verdict=verdict(criteria),  # type: ignore[arg-type]
    )


async def _run(
    factory: base.Factory, *, authorization: str | None = None, authorized: int = CEILING
) -> ReportV3:
    live = factory is base._network_transport
    if live and (authorization != AUTHORIZATION or closed()):
        raise ProcessingError(Code.UNAUTHORIZED_USER)
    if type(authorized) is not int or not 1 <= authorized <= CEILING:
        raise ProcessingError(Code.UNAUTHORIZED_USER)
    plan = _plan()
    preserved_state()
    settings, transport = base._runtime(factory)
    mode: Mode = "LIVE DEVELOPMENT" if live else "MOCK - NOT AI PERFORMANCE"
    folder = v2._private_dir(_output())
    stop: Stop | None = None
    with v2._locked(folder):
        for sub in ("reservations", "rows"):
            v2._private_dir(folder / sub)
        done, reserved = _ledger(folder, plan, mode)
        budget = base._Budget(plan)
        budget.spent.update(reserved)
        logger = logging.getLogger("PIL")
        previous = logger.level
        logger.setLevel(logging.WARNING)
        consecutive = 0
        dispatched_now = 0
        try:
            for sample, data in plan:
                if sample.sample_id in reserved:
                    continue
                if len(reserved) >= authorized:
                    stop = "budget"
                    break
                if dispatched_now:
                    # Spacing only. The previous request is never repeated.
                    await asyncio.sleep(PAUSE_SECONDS)
                v2._write_once(
                    folder / "reservations" / f"{sample.sample_id}.json",
                    Reservation(
                        sample_id=sample.sample_id, sha256=sample.sha256, mode=mode
                    ).model_dump_json(),
                )
                reserved.add(sample.sample_id)
                dispatched_now += 1
                began = monotonic_ns()
                try:
                    row = await _one(settings, sample, data, budget, transport)
                except asyncio.CancelledError:
                    stop = "cancelled"
                    row = _failure_row(
                        sample,
                        ValidationDiagnostics(),
                        int(sample.sample_id in budget.spent),
                        began,
                        "cancelled",
                        Code.INTERNAL_ERROR,
                    )
                    v2._write_once(
                        folder / "rows" / f"{sample.sample_id}.json", row.model_dump_json()
                    )
                    done[sample.sample_id] = row
                    raise
                v2._write_once(folder / "rows" / f"{sample.sample_id}.json", row.model_dump_json())
                done[sample.sample_id] = row
                consecutive = consecutive + 1 if row.failure else 0
                if not (
                    row.failure is None
                    or (
                        row.failure in ("provider_failure", "invalid_response")
                        and row.error in v2.CONTINUE
                    )
                ):
                    stop = "unsafe_failure"
                    break
                if consecutive >= v2.MAX_CONSECUTIVE_FAILURES:
                    stop = "consecutive_failures"
                    break
            else:
                stop = "completed"
        finally:
            logger.setLevel(previous)
            rows = tuple(done[s.sample_id] for s, _ in plan if s.sample_id in done)
            report = _report(
                rows, live=live, authorized=authorized, reserved=reserved, stop=stop or "error"
            )
            v2._replace(folder / "report.json", report.model_dump_json(indent=2))
            v2._replace(folder / "report.md", report.markdown())
    return report


def closed() -> bool:
    """G5.7 executed and closed G5.6-TGT-1. Its preserved ledger is never extended."""
    root = base.ROOT / "evaluations"
    return any(os.path.lexists(root / name) for name in G56_TGT_1)


def _check() -> str:
    _plan()
    if closed():
        return f"CLOSED | {RUN} executed in G5.7 | {verify_preserved()} | no further dispatches"
    state = "not started" if not os.path.lexists(_output()) else "existing ledger, review first"
    return (
        f"READY OFFLINE | {RUN} | {preserved_state()} | {state} | "
        f"{CEILING} development samples | ceiling {CEILING} | {', '.join(SAMPLES)}"
    )


def main(argv: list[str]) -> int:
    try:
        if argv == ["--check"]:
            print(_check())
            return 0
        if (
            len(argv) != 3
            or argv[0] != AUTHORIZATION
            or argv[1] != "--max-dispatches"
            or not argv[2].isdigit()
            or not 1 <= int(argv[2]) <= CEILING
        ):
            print("DISABLED")
            return 2
        report = asyncio.run(
            _run(base._network_transport, authorization=argv[0], authorized=int(argv[2])),
            debug=False,
        )
        print(
            f"{report.stop.upper()} | processed {len(report.rows)} | targeted {report.verdict} "
            "| detection readiness NOT ESTABLISHED | DO NOT REPEAT BLINDLY"
        )
        return 0 if report.stop in ("completed", "budget") else 1
    except KeyboardInterrupt:
        print("INTERRUPTED | REVIEW LEDGER BEFORE ANY FURTHER AUTHORIZATION")
        return 130
    except Exception:
        print("BLOCKED | REVIEW REQUIRED")
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
