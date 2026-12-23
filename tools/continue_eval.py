"""One recovery for the pinned G5.3.2 interruption. No paths from the CLI."""

import asyncio
import logging
import math
import os
import sys
from pathlib import Path
from time import monotonic_ns

from app.errors import ProcessingError, ProcessingErrorCode
from app.providers.gemini_diagnostics import elapsed_ms
from app.schemas.enums import AssessmentStatus

from tools import development_eval as base
from tools.metrics import Result

AUTHORIZATION = "--authorize-g5-3-2-r1-remaining-once"
ORIGINAL_SHA = "4f58367cab2bb53925f50a47afc0ee1dc12cf7a1a18f0f5d4cb7fa8587117ae3"
SUMMARY_SHA = "a1ec2c8829a4bd7ce0cab78482c9ae4f361da9f27f3152fbc2c7b4f088b30866"
PREFIX = ("f01-clean", "f01-modified", "f01-low_quality")
REMAINING = 11


def _output() -> Path:
    return base.ROOT / "evaluations/g5.3.2-r1-continuation"


def _validate(report: base.Report, plan: base.Plan, *, live: bool, original: bool) -> None:
    """Recompute every aggregate and bind ordered outcomes to the manifest."""
    rows = report.rows
    planned = base.LIMIT if original else REMAINING
    if (
        not math.isfinite(report.elapsed_ms)
        or report.elapsed_ms < 0
        or not 0 < len(rows) <= len(plan)
    ):
        raise ValueError("invalid run length")
    if report != base._report(rows, report.elapsed_ms, live=live, planned=planned):
        raise ValueError("report metadata or totals differ")
    for i, row in enumerate(rows):
        sample = plan[i][0]
        if (row.sample_id, row.category, row.language) != (
            sample.sample_id,
            sample.category,
            sample.language,
        ):
            raise ValueError("unexpected sample")
        if row.failure and i != len(rows) - 1:
            raise ValueError("continued after failure")
        if row.attempts != 1 and (
            original or row.status or row.failure in ("provider_failure", "invalid_response")
        ):
            raise ValueError("invalid dispatch count")
        if row.failure and any(
            v is not None for v in (row.prompt_tokens, row.candidate_tokens, row.total_tokens)
        ):
            raise ValueError("unexpected failure usage")
    if original and (
        tuple(r.sample_id for r in rows) != PREFIX
        or rows[0].status != AssessmentStatus.INCONCLUSIVE
        or rows[1].status != AssessmentStatus.SUSPICIOUS
        or rows[2].failure != "provider_failure"
        or rows[2].error != ProcessingErrorCode.PROVIDER_UNAVAILABLE
        or report.overall.observed_tokens["total_tokens"] != 3071
    ):
        raise ValueError("unexpected interruption")


def _preflight(*, live: bool = True) -> tuple[base.Report, base.Plan]:
    plan = base._plan()
    folder = base.ROOT / "evaluations/g5.3.2-run"
    raw = base._read(folder / "results.json", ORIGINAL_SHA)
    summary = base._read(folder / "summary.md", SUMMARY_SHA)
    report = base.Report.model_validate_json(raw)
    if (
        raw != (report.model_dump_json(indent=2) + "\n").encode()
        or summary != (report.markdown() + "\n").encode()
    ):
        raise ValueError("inconsistent reports")
    _validate(report, plan[: len(PREFIX)], live=live, original=True)
    if len(plan) != 14 or base.LIMIT != 14 or len(plan) - len(report.rows) != REMAINING:
        raise ValueError("unexpected budget")
    if os.path.lexists(_output()):
        raise FileExistsError("continuation already reserved")
    return report, plan


def merge(original: base.Report, continuation: base.Report, plan: base.Plan) -> base.Report:
    """Combine disjoint ordered rows once. Never add averages or summary counters."""
    live = original.mode == "LIVE DEVELOPMENT"
    _validate(original, plan[: len(PREFIX)], live=live, original=True)
    _validate(continuation, plan[len(PREFIX) :], live=live, original=False)
    rows = original.rows + continuation.rows
    if (
        len(plan) != 14
        or len({r.sample_id for r in rows}) != len(rows)
        or sum(r.attempts for r in rows) > 14
        or any(sample.partition != "development" for sample, _ in plan)
    ):
        raise ValueError("invalid cumulative plan")
    return base._report(rows, original.elapsed_ms + continuation.elapsed_ms, live=live)


def _save(path: Path, text: str) -> None:
    with path.open("x", encoding="utf-8") as file:
        file.write(text + "\n")
        file.flush()
        os.fsync(file.fileno())


async def _continue(factory: base.Factory, *, authorization: str | None = None) -> base.Report:
    live = factory is base._network_transport
    if live and authorization != AUTHORIZATION:
        raise ProcessingError(ProcessingErrorCode.UNAUTHORIZED_USER)
    original, plan = _preflight(live=live)
    remaining = plan[len(original.rows) :]
    settings, transport = base._runtime(factory)
    budget = base._Budget(remaining)
    budget.spent.update(r.sample_id for r in original.rows)
    folder = _output()
    # Exclusive creation is the cross-process claim. Never remove it, even on error.
    folder.mkdir(mode=0o700)
    start = monotonic_ns()
    logger = logging.getLogger("PIL")
    previous = logger.level
    logger.setLevel(logging.WARNING)
    rows: list[Result] = []
    try:
        for sample, data in remaining:
            began = monotonic_ns()
            try:
                row = await base._one(settings, sample, data, budget, transport)
            except asyncio.CancelledError:
                rows.append(
                    Result(
                        sample_id=sample.sample_id,
                        category=sample.category,
                        language=sample.language,
                        attempts=int(sample.sample_id in budget.spent),
                        elapsed_ms=elapsed_ms(began),
                        failure="cancelled",
                    )
                )
                raise
            rows.append(row)
            _save(folder / f"{sample.sample_id}.json", row.model_dump_json(indent=2))
            if row.failure or len(budget.spent) >= base.LIMIT:
                break
    finally:
        logger.setLevel(previous)
        if rows:
            segment = base._report(tuple(rows), elapsed_ms(start), live=live, planned=REMAINING)
            combined = merge(original, segment, plan)
            for name, report in (("continuation", segment), ("merged", combined)):
                _save(folder / f"{name}.json", report.model_dump_json(indent=2))
                _save(folder / f"{name}.md", report.markdown())
    return segment


def main(argv: list[str]) -> int:
    try:
        if argv == ["--check"]:
            _preflight()
            print("READY OFFLINE | original partial | 3 spent | 11 remaining | 14 maximum")
            return 0
        if argv != [AUTHORIZATION]:
            print("DISABLED")
            return 2
        segment = asyncio.run(
            _continue(base._network_transport, authorization=argv[0]), debug=False
        )
        if len(segment.rows) == REMAINING and not segment.rows[-1].failure:
            print("CONTINUATION COMPLETE | ORIGINAL PROVIDER FAILURE RETAINED")
            return 0
        print("PARTIAL | DO NOT REPEAT")
    except KeyboardInterrupt:
        print("INTERRUPTED | DO NOT REPEAT")
        return 130
    except Exception:
        print("RECOVERY BLOCKED | REVIEW REQUIRED")
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
