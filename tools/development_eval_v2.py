"""G5.4 post-improvement development evaluation. Separately authorized. No paths from the CLI.

Pins the G5.1-R1 manifest and the 14 development images, extraction-v2 and the
G5.4-v2 decision policy. Each sample is reserved on disk before its single
dispatch and its sanitized result is persisted immediately afterwards. A
reservation is never repeated, even after a crash, so there are no retries,
fallback models or duplicate attempts. Independent provider or invalid-response
failures are recorded and the run continues within the authorized cumulative
budget. Security, authorization, input, internal, rate-limit and cancellation
failures stop the run. Held-out samples are never loaded.
"""

import asyncio
import fcntl
import json
import logging
import os
import stat
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from time import monotonic_ns
from typing import Literal

from app.config import AppSettings
from app.errors import ProcessingError
from app.errors import ProcessingErrorCode as Code
from app.providers.gemini import PRIMARY, _configured_gemini
from app.providers.gemini_diagnostics import ValidationDiagnostics, elapsed_ms
from app.providers.gemini_schema import EXTRACTION_V2
from app.schemas.common import Contract
from app.services.assessment import POLICY_V2, ReceiptAssessmentService
from app.services.file_inspection import ReceiptUpload
from pydantic import Field

from tools import development_eval as base
from tools.dataset import HELD_OUT, Sample
from tools.metrics import LANGUAGES, Failure, Summary, summarize
from tools.metrics_v2 import Issue, ResultV2, score_v2, tallies

AUTHORIZATION = "--authorize-g5-4-post-improvement-development"
RUN: Literal["G5.4-DEV-1"] = "G5.4-DEV-1"
CEILING = 14
MAX_CONSECUTIVE_FAILURES = 3
# Only these independent outcomes may be recorded while the run continues.
CONTINUE = frozenset(
    {
        Code.INVALID_PROVIDER_OUTPUT,
        Code.PROVIDER_RESPONSE_TOO_LARGE,
        Code.PROVIDER_UNAVAILABLE,
        Code.PROVIDER_TIMEOUT,
    }
)
HISTORY = (
    "G5.3.2 baseline (G4.0-v1, extraction-v1) used 6 dispatches of its own 14-dispatch budget: "
    "partial and incomplete, 8 development samples unattempted. Separate ledger, not reused."
)
# Read-only digests of the partial G5.3.2 baseline. They are checked, never written.
BASELINE = {
    "g5.3.2-run/results.json": "4f58367cab2bb53925f50a47afc0ee1dc12cf7a1a18f0f5d4cb7fa8587117ae3",
    "g5.3.2-run/summary.md": "a1ec2c8829a4bd7ce0cab78482c9ae4f361da9f27f3152fbc2c7b4f088b30866",
    "g5.3.2-r1-continuation/continuation.json": (
        "a760b90e9e768f71f0d5ec4e916fc76eaf8db4462e2728a50c454fc9566df197"
    ),
    "g5.3.2-r1-continuation/continuation.md": (
        "ee904615068436a752cfa996cd0f36226fd300330ae3eaff3443a72fd7055b3f"
    ),
    "g5.3.2-r1-continuation/merged.json": (
        "ceafeec3c8734bdf3b810f363a80f7a8ed3865908cb496452659d69925eec70e"
    ),
    "g5.3.2-r1-continuation/merged.md": (
        "b4afa3267628d6280fcfa3ad7cc9e309707128fcf7fe6f22e0f4607d79af5ce7"
    ),
    "g5.3.2-r1-continuation/f02-clean.json": (
        "0984bdb61e379fc2e54f4ee92e65a7e40ce9eb9ebe9a16b90c01d222313f0658"
    ),
    "g5.3.2-r1-continuation/f02-modified.json": (
        "fe954acb74c3bf68e8f901c7990fb2f9760da3710d8ec45dfcfd7e672cf6a7d9"
    ),
    "g5.3.2-r1-continuation/f04-clean.json": (
        "86098940a46294cb0cc478b79abe21cb7902754878ea3897f770991fdabb4487"
    ),
}
type Mode = Literal["MOCK - NOT AI PERFORMANCE", "LIVE DEVELOPMENT"]
type Stop = Literal[
    "completed", "budget", "unsafe_failure", "consecutive_failures", "cancelled", "error"
]


class Reservation(Contract):
    run: Literal["G5.4-DEV-1"] = RUN
    sample_id: str = Field(pattern=r"^f[0-9]{2}-(clean|modified|low_quality|non_receipt)$")
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    mode: Mode
    model: str = PRIMARY
    extraction: Literal["extraction-v2"] = "extraction-v2"
    policy: Literal["G5.4-v2"] = "G5.4-v2"
    manifest_sha256: str = base.MANIFEST_SHA


class ReportV2(Contract):
    run: Literal["G5.4-DEV-1"] = RUN
    mode: Mode
    dataset: Literal["G5.1-R1"] = "G5.1-R1"
    manifest_sha256: str = base.MANIFEST_SHA
    model: str = PRIMARY
    extraction: Literal["extraction-v2"] = "extraction-v2"
    policy: Literal["G5.4-v2"] = "G5.4-v2"
    planned: int = CEILING
    authorized_dispatches: int = Field(ge=1, le=CEILING)
    reserved: int = Field(ge=0, le=CEILING)
    dispatched: int = Field(ge=0, le=CEILING)
    uncertain: tuple[str, ...] = ()
    stop: Stop
    rows: tuple[ResultV2, ...] = Field(max_length=CEILING)
    overall: Summary
    languages: dict[str, Summary]
    tallies: dict[str, dict[str, int]]
    history: str = HISTORY
    limitations: tuple[str, ...] = (
        "Development partition only. Not a held-out result and not evidence of accuracy.",
        "Programmatic controls and edits only. No authenticity, AI-origin or settlement labels.",
        "Myanmar review pending. Degraded inputs are ungraded.",
        "Dispatches are attempts. Tokens cover reported rows only. Cost is unknown.",
    )

    def markdown(self) -> str:
        lines = [
            f"# {self.mode} — {self.run}",
            f"{self.dataset} / {self.manifest_sha256}",
            f"{self.model} / {self.extraction} / {self.policy}",
            f"Stop {self.stop} / processed {len(self.rows)} of {self.planned} / "
            f"reserved {self.reserved} / dispatched {self.dispatched} / "
            f"authorized {self.authorized_dispatches}",
            f"Uncertain reservations: {', '.join(self.uncertain) or 'none'}",
            self.history,
            *self.limitations,
        ]
        for name, counts in self.tallies.items():
            lines.append(f"- {name} " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
        for name, summary in {"overall": self.overall, **self.languages}.items():
            lines.append(f"## {name}")
            lines.append("- Counts " + ", ".join(f"{k}={v}" for k, v in summary.counts.items()))
            for metric, r in {**summary.rates, **summary.extraction}.items():
                text = "undefined" if r.value is None else f"{r.value:.2%}"
                lines.append(f"- {metric} {r.numerator}/{r.denominator} ({text})")
        for row in self.rows:
            lines.append(f"## {row.sample_id} / {row.language} / {row.status or row.failure}")
            lines.append(
                f"attempts {row.attempts} / reason {row.reason} / amount check "
                f"{row.amount_check} / transcription {row.amount_transcription} / error "
                f"{row.error} / finish {row.finish_reason} / envelope {row.envelope_reason} / "
                f"stage {row.validation_stage} / tokens {row.total_tokens}"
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
    return base.ROOT / "evaluations/g5.4-post-improvement-dev"


def _write_once(path: Path, text: str) -> None:
    """Exclusive creation with durable contents. Never overwrite a ledger entry."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as file:
        file.write(text + "\n")
        file.flush()
        os.fsync(file.fileno())
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def _replace(path: Path, text: str) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.unlink(missing_ok=True)
    _write_once(temporary, text)
    os.replace(temporary, path)


def _private_dir(path: Path) -> Path:
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or stat.S_IMODE(info.st_mode) & 0o077:
        raise ValueError("unsafe output directory")
    return path


@contextmanager
def _locked(folder: Path) -> Iterator[None]:
    """One process per run directory. The kernel releases the lock on any exit."""
    descriptor = os.open(folder / "run.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise FileExistsError("run already in progress") from None
        yield
    finally:
        os.close(descriptor)


def _check_plan(plan: base.Plan) -> None:
    if len(plan) != CEILING or any(
        s.partition != "development" or int(s.family[1:]) in HELD_OUT for s, _ in plan
    ):
        raise ValueError("unexpected development plan")


def _ledger(folder: Path, plan: base.Plan, mode: Mode) -> tuple[dict[str, ResultV2], set[str]]:
    """Validate every persisted reservation and row against the pinned plan."""
    samples = {s.sample_id: s for s, _ in plan}
    reserved: set[str] = set()
    rows: dict[str, ResultV2] = {}
    names = {p.name for p in (folder / "reservations").iterdir()}
    for name in names:
        sample_id = name.removesuffix(".json")
        sample = samples.get(sample_id)
        if sample is None or name != f"{sample_id}.json":
            raise ValueError("unexpected reservation")
        entry = Reservation.model_validate_json((folder / "reservations" / name).read_bytes())
        if entry != Reservation(sample_id=sample_id, sha256=sample.sha256, mode=mode):
            raise ValueError("reservation metadata differs")
        reserved.add(sample_id)
    for path in (folder / "rows").iterdir():
        sample_id = path.name.removesuffix(".json")
        if sample_id not in reserved or path.name != f"{sample_id}.json":
            raise ValueError("row without reservation")
        row = ResultV2.model_validate_json(path.read_bytes())
        sample = samples[sample_id]
        if (row.sample_id, row.category, row.language) != (
            sample.sample_id,
            sample.category,
            sample.language,
        ):
            raise ValueError("unexpected row")
        rows[sample_id] = row
    return rows, reserved


def _failure_row(
    sample: Sample,
    stats: ValidationDiagnostics,
    attempts: int,
    began: int,
    failure: Failure,
    code: Code,
) -> ResultV2:
    return ResultV2(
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
    )


async def _one(
    settings: AppSettings,
    sample: Sample,
    data: bytes,
    budget: base._Budget,
    factory: base.Factory,
) -> ResultV2:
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
            extraction=EXTRACTION_V2,
        ) as provider:
            capture = base._Capture(provider, sample.sha256)
            assessment = await ReceiptAssessmentService(capture, settings, POLICY_V2).assess(
                ReceiptUpload(data, "sample.png", "image/png")
            )
        if capture.claims is None or stats.dispatch_count != 1:
            raise ProcessingError(Code.INTERNAL_ERROR)
        return score_v2(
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


def _safe_to_continue(row: ResultV2) -> bool:
    return row.failure is None or (
        row.failure in ("provider_failure", "invalid_response") and row.error in CONTINUE
    )


def _report(
    rows: tuple[ResultV2, ...],
    *,
    live: bool,
    authorized: int,
    reserved: set[str],
    stop: Stop,
) -> ReportV2:
    done = {r.sample_id for r in rows}
    return ReportV2(
        mode="LIVE DEVELOPMENT" if live else "MOCK - NOT AI PERFORMANCE",
        authorized_dispatches=authorized,
        reserved=len(reserved),
        dispatched=sum(r.attempts for r in rows),
        uncertain=tuple(sorted(reserved - done)),
        stop=stop,
        rows=rows,
        overall=summarize(rows),
        languages={
            lang: summarize(tuple(r for r in rows if r.language == lang)) for lang in LANGUAGES
        },
        tallies=tallies(rows),
    )


async def _run(
    factory: base.Factory, *, authorization: str | None = None, authorized: int = CEILING
) -> ReportV2:
    live = factory is base._network_transport
    if live and authorization != AUTHORIZATION:
        raise ProcessingError(Code.UNAUTHORIZED_USER)
    if type(authorized) is not int or not 1 <= authorized <= CEILING:
        raise ProcessingError(Code.UNAUTHORIZED_USER)
    plan = base._plan()
    _check_plan(plan)
    baseline_state()
    settings, transport = base._runtime(factory)
    mode: Mode = "LIVE DEVELOPMENT" if live else "MOCK - NOT AI PERFORMANCE"
    folder = _private_dir(_output())
    stop: Stop | None = None
    with _locked(folder):
        for sub in ("reservations", "rows"):
            _private_dir(folder / sub)
        done, reserved = _ledger(folder, plan, mode)
        budget = base._Budget(plan)
        budget.spent.update(reserved)
        logger = logging.getLogger("PIL")
        previous = logger.level
        logger.setLevel(logging.WARNING)
        consecutive = 0
        try:
            for sample, data in plan:
                if sample.sample_id in reserved:
                    continue
                if len(reserved) >= authorized:
                    stop = "budget"
                    break
                _write_once(
                    folder / "reservations" / f"{sample.sample_id}.json",
                    Reservation(
                        sample_id=sample.sample_id,
                        sha256=sample.sha256,
                        mode=mode,
                    ).model_dump_json(),
                )
                reserved.add(sample.sample_id)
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
                    _write_once(folder / "rows" / f"{sample.sample_id}.json", row.model_dump_json())
                    done[sample.sample_id] = row
                    raise
                _write_once(folder / "rows" / f"{sample.sample_id}.json", row.model_dump_json())
                done[sample.sample_id] = row
                consecutive = consecutive + 1 if row.failure else 0
                if not _safe_to_continue(row):
                    stop = "unsafe_failure"
                    break
                if consecutive >= MAX_CONSECUTIVE_FAILURES:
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
            _replace(folder / "report.json", report.model_dump_json(indent=2))
            _replace(folder / "report.md", report.markdown())
    return report


def baseline_state() -> str:
    """Verify the preserved baseline files that are present. Raise on any change."""
    present = 0
    for name, digest in BASELINE.items():
        path = base.ROOT / "evaluations" / name
        if os.path.lexists(path):
            base._read(path, digest)
            present += 1
    return f"baseline {present}/{len(BASELINE)} present and unchanged"


def _check() -> str:
    plan = base._plan()
    _check_plan(plan)
    folder = _output()
    state = "not started" if not os.path.lexists(folder) else "existing ledger, review first"
    ids = json.dumps([s.sample_id for s, _ in plan])
    return (
        f"READY OFFLINE | {RUN} | {baseline_state()} | {state} | "
        f"14 development samples | ceiling 14 | {ids}"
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
        print(f"{report.stop.upper()} | processed {len(report.rows)} | DO NOT REPEAT BLINDLY")
        return 0 if report.stop in ("completed", "budget") else 1
    except KeyboardInterrupt:
        print("INTERRUPTED | REVIEW LEDGER BEFORE ANY FURTHER AUTHORIZATION")
        return 130
    except Exception:
        print("BLOCKED | REVIEW REQUIRED")
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
