"""G5.4 scoring for extraction-v2 and G5.4-v2. Fixed labels and comparisons only.

Resolves G5-E01 in scoring: the number-only amount transcription and the full
printed amount span are graded separately, and a currency-boundary difference is
reported as its own transcription class rather than as a plain mismatch.
"""

import unicodedata
from collections import Counter
from typing import Literal

from app.providers.validation_diagnostics import EnvelopeReason, Stage
from app.schemas.analysis import AnalysisResult
from app.schemas.common import Contract
from app.schemas.enums import (
    AmountCheck,
    DecisionReason,
    DocumentQuality,
    EvidenceSource,
    ObservationCategory,
    ObservationIndicator,
    ObservationSeverity,
)
from app.schemas.provider import ProviderAnalysis
from app.services.amount_text import DigitScript, digit_script, read_number
from pydantic import Field

from tools.dataset import FIELDS_V1, Sample
from tools.metrics import LANGUAGES, Comparison, Result, compare

type Transcription = Literal[
    "exact", "currency_boundary", "digit_script", "mismatch", "missing", "not_applicable"
]
EXTRACTION: Literal["extraction-v2"] = "extraction-v2"
POLICY: Literal["G5.4-v2"] = "G5.4-v2"


class FindingV2(Contract):
    source: EvidenceSource
    category: ObservationCategory
    severity: ObservationSeverity | None
    indicator: ObservationIndicator | None


class Issue(Contract):
    path: str = Field(pattern=r"^[a-z_.\[\]<>]{1,96}$")
    kind: str = Field(pattern=r"^[a-z_]{1,48}$")


class ResultV2(Result):
    extraction: Literal["extraction-v2"] = EXTRACTION
    policy: Literal["G5.4-v2"] = POLICY
    reason: DecisionReason | None = None
    amount_check: AmountCheck | None = None
    amount_transcription: Transcription | None = None
    finish_reason: str | None = Field(default=None, pattern=r"^[A-Z_]{1,32}$")
    envelope_reason: EnvelopeReason | None = None
    validation_stage: Stage | None = None
    validation_issues: tuple[Issue, ...] = Field(default=(), max_length=8)
    evidence: tuple[FindingV2, ...] = Field(default=(), max_length=36)  # type: ignore[assignment]


def _compact(text: str) -> str:
    return "".join(unicodedata.normalize("NFC", text).split())


def transcription(expected: str | None, line: str | None, actual: str | None) -> Transcription:
    """Classify a number-only amount transcription against the frozen annotation."""
    if expected is None:
        return "not_applicable"
    if actual is None:
        return "missing"
    if actual == expected:
        return "exact"
    if line is not None and _compact(actual) == _compact(line):
        return "currency_boundary"
    want, got = read_number(expected), read_number(actual)
    if want is None or got is None or want[0].as_tuple() != got[0].as_tuple():
        return "mismatch"
    if got[1]:
        # Same number and scale, with extra text such as a currency marker.
        return "currency_boundary"
    if digit_script(expected) is not digit_script(actual):
        return "digit_script"
    return "mismatch"


def score_v2(
    sample: Sample,
    claims: ProviderAnalysis,
    assessment: AnalysisResult,
    *,
    attempts: int,
    elapsed_ms: float,
    prompt_tokens: int | None = None,
    candidate_tokens: int | None = None,
    total_tokens: int | None = None,
    finish_reason: str | None = None,
) -> ResultV2:
    tx = claims.transaction
    expected = sample.transaction
    fields: dict[str, Comparison] = {
        "document_type": compare(sample.document_type, claims.document_type),
        "languages": compare(LANGUAGES[sample.language], set(claims.languages)),
        "readability": compare(DocumentQuality.READABLE, claims.quality)
        if sample.quality == "clear"
        else "ungraded",
    }
    for key in FIELDS_V1:
        fields[key] = compare(getattr(expected, key, None), getattr(tx, key, None))
    # The full printed span is graded on its own extraction-v2 field.
    fields["original_amount_line"] = compare(
        sample.amount_line, tx.original_amount_line if tx else None
    )
    if expected and expected.amount is not None:
        actual = tx.amount if tx else None
        fields["amount_scale"] = compare(
            expected.amount.as_tuple().exponent,
            actual.as_tuple().exponent if actual is not None else None,
        )
        fields["full_amount_span"] = fields["original_amount_line"]
    if expected and expected.original_amount_text:
        script = digit_script(expected.original_amount_text)
        if script is DigitScript.MYANMAR:
            got = tx.original_amount_text if tx else None
            fields["myanmar_digits"] = compare(script, digit_script(got) if got else None)
    if (
        expected
        and expected.transaction_reference
        and expected.transaction_reference.startswith("0")
    ):

        def zeros(value: str | None) -> int | None:
            return len(value) - len(value.lstrip("0")) if value else None

        fields["leading_zeros"] = compare(
            zeros(expected.transaction_reference), zeros(tx.transaction_reference if tx else None)
        )
    return ResultV2(
        sample_id=sample.sample_id,
        language=sample.language,
        category=sample.category,
        attempts=attempts,
        elapsed_ms=elapsed_ms,
        prompt_tokens=prompt_tokens,
        candidate_tokens=candidate_tokens,
        total_tokens=total_tokens,
        status=assessment.status,
        quality=claims.quality,
        fields=fields,
        evidence=tuple(
            FindingV2(
                source=e.source, category=e.category, severity=e.severity, indicator=e.indicator
            )
            for e in assessment.evidence
        ),
        reason=assessment.reason,
        amount_check=assessment.amount_check,
        amount_transcription=transcription(
            expected.original_amount_text if expected else None,
            sample.amount_line,
            tx.original_amount_text if tx else None,
        ),
        finish_reason=finish_reason,
    )


def tallies(rows: tuple[ResultV2, ...]) -> dict[str, dict[str, int]]:
    """Fixed-vocabulary counters reported beside the shared summary."""
    return {
        "reasons": dict(Counter(r.reason.value for r in rows if r.reason)),
        "amount_checks": dict(Counter(r.amount_check.value for r in rows if r.amount_check)),
        "amount_transcription": dict(
            Counter(r.amount_transcription for r in rows if r.amount_transcription)
        ),
        "finish_reasons": dict(Counter(r.finish_reason for r in rows if r.finish_reason)),
        "envelope_rejections": dict(
            Counter(r.envelope_reason.value for r in rows if r.envelope_reason)
        ),
        "validation_issues": dict(
            Counter(f"{i.path}:{i.kind}" for r in rows for i in r.validation_issues)
        ),
    }
