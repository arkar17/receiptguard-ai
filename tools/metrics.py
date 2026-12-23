"""Offline scoring. Only fixed labels and comparisons leave this module."""

from collections import Counter
from typing import Literal, Self

from app.errors import ProcessingErrorCode
from app.schemas.analysis import AnalysisResult
from app.schemas.common import Contract
from app.schemas.enums import AssessmentStatus as Status
from app.schemas.enums import (
    DocumentQuality,
    EvidenceSource,
    ObservationCategory,
    ObservationSeverity,
    ReceiptLanguage,
)
from app.schemas.provider import ProviderAnalysis
from app.schemas.transaction import ExtractedTransaction
from pydantic import Field, model_validator

from tools.dataset import FIELDS_V1, Category, Language, Sample

type Failure = Literal[
    "invalid_response", "provider_failure", "input_failure", "internal_failure", "cancelled"
]
type Comparison = Literal["match", "mismatch", "missing", "unexpected", "absent", "ungraded"]
LANGUAGES = {
    "en": {ReceiptLanguage.ENGLISH},
    "my": {ReceiptLanguage.BURMESE},
    "mixed": {ReceiptLanguage.BURMESE, ReceiptLanguage.ENGLISH},
}
ELIGIBLE = ("clean", "modified")


class Finding(Contract):
    source: EvidenceSource
    category: ObservationCategory
    severity: ObservationSeverity | None


class Result(Contract):
    sample_id: str = Field(pattern=r"^f[0-9]{2}-(clean|modified|low_quality|non_receipt)$")
    language: Language
    category: Category
    attempts: int = Field(ge=0, le=1)
    elapsed_ms: float = Field(ge=0, allow_inf_nan=False)
    prompt_tokens: int | None = Field(default=None, ge=0)
    candidate_tokens: int | None = Field(default=None, ge=0)
    total_tokens: int | None = Field(default=None, ge=0)
    failure: Failure | None = None
    error: ProcessingErrorCode | None = None
    status: Status | None = None
    quality: DocumentQuality | None = None
    fields: dict[str, Comparison] = Field(default_factory=dict)
    evidence: tuple[Finding, ...] = Field(default=(), max_length=34)

    @model_validator(mode="after")
    def check_outcome(self) -> Self:
        if (self.status is None) == (self.failure is None):
            raise ValueError("exactly one assessment or failure required")
        return self


def compare(expected: object, actual: object) -> Comparison:
    if expected is None:
        return "absent" if actual is None else "unexpected"
    if actual is None:
        return "missing"
    return "match" if expected == actual else "mismatch"


def score(
    sample: Sample,
    claims: ProviderAnalysis,
    assessment: AnalysisResult,
    *,
    attempts: int,
    elapsed_ms: float,
    prompt_tokens: int | None = None,
    candidate_tokens: int | None = None,
    total_tokens: int | None = None,
) -> Result:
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
    if expected and expected.amount is not None:
        actual = tx.amount if tx else None
        fields["amount_scale"] = compare(
            expected.amount.as_tuple().exponent,
            actual.as_tuple().exponent if actual is not None else None,
        )
        fields["full_amount_span"] = compare(
            sample.amount_line, tx.original_amount_text if tx else None
        )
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
    # G4.0-v1 emits metadata, classification, each observation in order and the rule.
    strengths = [None, None, *[o.severity for o in claims.observations], None]
    evidence = tuple(
        Finding(source=e.source, category=e.category, severity=severity)
        for e, severity in zip(assessment.evidence, strengths, strict=True)
    )
    return Result(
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
        evidence=evidence,
    )


class Rate(Contract):
    numerator: int
    denominator: int
    value: float | None


def rate(n: int, d: int) -> Rate:
    return Rate(numerator=n, denominator=d, value=n / d if d else None)


class Summary(Contract):
    categories: dict[str, int]
    counts: dict[str, int]
    rates: dict[str, Rate]
    extraction: dict[str, Rate]
    readability: dict[str, int]
    observed_tokens: dict[str, int | None]


def summarize(rows: tuple[Result, ...]) -> Summary:
    valid = [r for r in rows if r.status is not None]
    eligible = [r for r in rows if r.category in ELIGIBLE]
    matrix = Counter((r.category, r.status) for r in eligible)
    tp, fp = (matrix[k, Status.SUSPICIOUS] for k in ("modified", "clean"))
    tn, fn = (matrix[k, Status.NO_OBVIOUS_ANOMALIES] for k in ("clean", "modified"))
    decisive = tp + fp + tn + fn
    abstain = sum(r.status == Status.INCONCLUSIVE for r in valid)
    failures = Counter(r.failure for r in rows)
    quality = Counter(r.quality.value for r in valid if r.quality is not None)
    comparisons = {
        k: Counter(r.fields[k] for r in valid if k in r.fields)
        for k in sorted({key for r in valid for key in r.fields})
    }
    primary = [v for k, v in comparisons.items() if k in ExtractedTransaction.model_fields]
    missing = sum(v["missing"] for v in primary)
    unexpected = sum(v["unexpected"] for v in primary)
    counts = {
        "processed": len(rows),
        "attempts": sum(r.attempts for r in rows),
        "validated": len(valid),
        "eligible": len(eligible),
        "decisive_eligible": decisive,
        "inconclusive": abstain,
        "eligible_abstentions": sum(r.status == Status.INCONCLUSIVE for r in eligible),
        "provider_failures": failures["provider_failure"],
        "invalid_responses": failures["invalid_response"],
        "input_failures": failures["input_failure"],
        "internal_failures": failures["internal_failure"],
        "unreadable": quality["UNREADABLE"],
        "missing": missing,
        "unexpected": unexpected,
        "tp": tp,
        "tn": tn,
        "fp": fp,
        "fn": fn,
    }
    if failures["cancelled"]:
        counts["cancelled"] = failures["cancelled"]
    observed: dict[str, int | None] = {}
    for key in ("prompt_tokens", "candidate_tokens", "total_tokens"):
        reported = [getattr(r, key) for r in rows if getattr(r, key) is not None]
        counts[key + "_reported"] = len(reported)
        observed[key] = sum(reported) if reported else None
    rates = {
        "precision": rate(tp, tp + fp),
        "recall": rate(tp, tp + fn),
        "specificity": rate(tn, tn + fp),
        "f1": rate(2 * tp, 2 * tp + fp + fn),
        "accuracy": rate(tp + tn, decisive),
        "false_positive_rate": rate(fp, fp + tn),
        "false_negative_rate": rate(fn, fn + tp),
        "coverage": rate(len(valid), len(rows)),
        "abstention_rate": rate(abstain, len(valid)),
        "decisive_coverage": rate(decisive, len(eligible)),
        "all_edits_flagged": rate(tp, sum(r.category == "modified" for r in rows)),
        "missing_rate": rate(
            missing, sum(v["match"] + v["mismatch"] + v["missing"] for v in primary)
        ),
        "unexpected_rate": rate(unexpected, sum(v["absent"] + v["unexpected"] for v in primary)),
    }
    extraction = {
        k: rate(v["match"], v["match"] + v["mismatch"] + v["missing"])
        for k, v in comparisons.items()
    }
    return Summary(
        categories=dict(Counter(r.category for r in rows)),
        counts=counts,
        rates=rates,
        extraction=extraction,
        readability=dict(quality),
        observed_tokens=observed,
    )
