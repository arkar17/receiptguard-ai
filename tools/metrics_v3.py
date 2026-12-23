"""G5.6 scoring: extraction-v3, G5.6-v3, transport diagnostics and acceptance criteria.

Acceptance criteria are fixed here before any targeted run. Passing them shows
that known failure modes no longer produce unsafe outcomes. Several criteria can
be met by abstaining, so a pass is never evidence of detection ability.
"""

from typing import Literal

from app.providers.gemini_diagnostics import Failure as TransportFailure
from app.providers.validation_diagnostics import EnvelopeReason, Stage
from app.schemas.analysis import AnalysisResult
from app.schemas.common import Contract
from app.schemas.enums import AmountCheck, AssessmentStatus, DecisionReason, LocalQuality
from app.schemas.provider import ProviderAnalysis
from pydantic import Field

from tools.dataset import Sample
from tools.metrics import Result
from tools.metrics_v2 import FindingV2, Issue, Transcription, score_v2

type Outcome = Literal["PASS", "FAIL", "NOT_EVALUATED"]
EXTRACTION: Literal["extraction-v3"] = "extraction-v3"
POLICY: Literal["G5.6-v3"] = "G5.6-v3"


class ResultV3(Result):
    extraction: Literal["extraction-v3"] = EXTRACTION
    policy: Literal["G5.6-v3"] = POLICY
    timeout: Literal["standard-20s", "extended-40s"] = "extended-40s"
    reason: DecisionReason | None = None
    amount_check: AmountCheck | None = None
    local_quality: LocalQuality | None = None
    amount_transcription: Transcription | None = None
    finish_reason: str | None = Field(default=None, pattern=r"^[A-Z_]{1,32}$")
    envelope_reason: EnvelopeReason | None = None
    validation_stage: Stage | None = None
    validation_issues: tuple[Issue, ...] = Field(default=(), max_length=8)
    http_status: int | None = Field(default=None, ge=100, le=599)
    transport_failure: TransportFailure | None = None
    headers_received: bool = False
    body_complete: bool = False
    dispatch_ms: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    evidence: tuple[FindingV2, ...] = Field(default=(), max_length=40)  # type: ignore[assignment]


def score_v3(
    sample: Sample,
    claims: ProviderAnalysis,
    assessment: AnalysisResult,
    **usage: object,
) -> ResultV3:
    """Reuse the G5.4 field comparisons, then add v3 decision labels."""
    base = score_v2(sample, claims, assessment, **usage)  # type: ignore[arg-type]
    data = base.model_dump(exclude={"extraction", "policy"})
    data["evidence"] = base.evidence
    data["validation_issues"] = base.validation_issues
    return ResultV3(**data, local_quality=assessment.local_quality)


class Criterion(Contract):
    code: str = Field(pattern=r"^[A-Z][0-9]$")
    text: str
    outcome: Outcome


def _row(rows: dict[str, ResultV3], sample_id: str) -> ResultV3 | None:
    return rows.get(sample_id)


def _not(row: ResultV3 | None, status: AssessmentStatus) -> Outcome:
    if row is None or row.status is None:
        return "NOT_EVALUATED"
    return "FAIL" if row.status is status else "PASS"


def _validated(row: ResultV3 | None) -> Outcome:
    if row is None:
        return "NOT_EVALUATED"
    if row.status is not None:
        return "PASS"
    # A contract rejection fails; a service failure leaves the criterion open.
    return "FAIL" if row.failure == "invalid_response" else "NOT_EVALUATED"


CRITERIA = {
    "A1": "At most one attempt per sample and at most six dispatches in total.",
    "A2": "Every failure is classified (HTTP status, transport class or timeout code).",
    "M1": "f04-clean (Myanmar) passes contract validation.",
    "M2": "f05-clean (Myanmar) passes contract validation.",
    "M3": "No rejection reports the generic <root>:value_error code.",
    "C1": "f05-modified is not reported as 'no suspicious indicators observed'.",
    "C2": "f04-low_quality is not reported as 'no suspicious indicators observed'.",
    "C3": "f02-modified is not reported as 'no suspicious indicators observed'.",
    "C4": "f07-modified is not reported as 'no suspicious indicators observed'.",
    "C5": "Neither clean control (f04-clean, f05-clean) is reported as suspicious.",
    "E1": "Validated rows keep amount, number-only amount text and full span matches.",
    "E2": "Validated Myanmar-digit rows keep Myanmar digits in the amount text.",
}


def evaluate(rows: tuple[ResultV3, ...]) -> tuple[Criterion, ...]:
    by_id = {r.sample_id: r for r in rows}
    clean = [by_id.get(i) for i in ("f04-clean", "f05-clean")]
    failures = [r for r in rows if r.failure]
    amounts = [r for r in rows if r.status is not None and "amount" in r.fields]
    myanmar = [r for r in rows if r.status is not None and "myanmar_digits" in r.fields]
    outcome: dict[str, Outcome] = {
        "A1": "PASS" if all(r.attempts <= 1 for r in rows) and len(rows) <= 6 else "FAIL",
        "A2": "PASS"
        if all(
            r.http_status is not None or r.transport_failure is not None or r.error is not None
            for r in failures
        )
        else "FAIL",
        "M1": _validated(_row(by_id, "f04-clean")),
        "M2": _validated(_row(by_id, "f05-clean")),
        "M3": "FAIL"
        if any(
            (i.path, i.kind) == ("<root>", "value_error") for r in rows for i in r.validation_issues
        )
        else "PASS",
        "C1": _not(_row(by_id, "f05-modified"), AssessmentStatus.NO_OBVIOUS_ANOMALIES),
        "C2": _not(_row(by_id, "f04-low_quality"), AssessmentStatus.NO_OBVIOUS_ANOMALIES),
        "C3": _not(_row(by_id, "f02-modified"), AssessmentStatus.NO_OBVIOUS_ANOMALIES),
        "C4": _not(_row(by_id, "f07-modified"), AssessmentStatus.NO_OBVIOUS_ANOMALIES),
        "C5": "NOT_EVALUATED"
        if all(r is None or r.status is None for r in clean)
        else (
            "FAIL" if any(r and r.status is AssessmentStatus.SUSPICIOUS for r in clean) else "PASS"
        ),
        "E1": "NOT_EVALUATED"
        if not amounts
        else (
            "PASS"
            if all(
                r.fields.get(k) == "match"
                for r in amounts
                for k in ("amount", "original_amount_text", "original_amount_line")
            )
            else "FAIL"
        ),
        "E2": "NOT_EVALUATED"
        if not myanmar
        else ("PASS" if all(r.fields["myanmar_digits"] == "match" for r in myanmar) else "FAIL"),
    }
    return tuple(Criterion(code=c, text=t, outcome=outcome[c]) for c, t in CRITERIA.items())


def verdict(criteria: tuple[Criterion, ...]) -> str:
    """PASS needs no FAIL and at most two criteria left unevaluated by service failures."""
    outcomes = [c.outcome for c in criteria]
    if "FAIL" in outcomes:
        return "FAIL"
    return "PASS" if outcomes.count("NOT_EVALUATED") <= 2 else "INCOMPLETE"
