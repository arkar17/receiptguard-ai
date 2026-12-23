"""G5.4 amount transcription checks (G5-E01) and the versioned decision policies."""

import asyncio
from decimal import Decimal

import pytest
from app.config import AppSettings
from app.errors import ProcessingError
from app.schemas.analysis import AnalysisResult
from app.schemas.enums import (
    AmountCheck,
    AssessmentStatus,
    DecisionReason,
    DocumentQuality,
    DocumentType,
    ObservationCategory,
    ObservationIndicator,
    ObservationSeverity,
    ReceiptLanguage,
)
from app.schemas.observation import AIObservation
from app.schemas.provider import ProviderAnalysis
from app.schemas.transaction import ExtractedTransaction
from app.services.amount_text import DigitScript, check_amount, digit_script, read_number
from app.services.assessment import POLICY_V2, POLICY_VERSION, ReceiptAssessmentService
from tools.metrics_v2 import transcription

from tests.fakes.ai_provider import FakeAIProvider
from tests.unit.test_assessment import upload

Sev = ObservationSeverity
Cat = ObservationCategory
Ind = ObservationIndicator
Status = AssessmentStatus
Reason = DecisionReason


def tx(**fields: object) -> ExtractedTransaction:
    base: dict[str, object] = {
        "provider_name": "Sample Wallet",
        "amount": "1460.00",
        "original_amount_text": "1,460.00",
        "original_amount_line": "1,460.00 MMK",
        "currency": "MMK",
        "original_currency_text": "MMK",
        "transaction_reference": "00010003",
    }
    return ExtractedTransaction.model_validate({**base, **fields})


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1,460.00", (Decimal("1460.00"), False)),
        ("၅၀၉၀", (Decimal("5090"), False)),
        ("၆,၉၇၅.၀၀", (Decimal("6975.00"), False)),  # noqa: RUF001 - intentional Myanmar digits
        ("MMK 3,825.00", (Decimal("3825.00"), True)),
        ("၅၀၉၀ ကျပ်", (Decimal("5090"), True)),
        ("0.50", (Decimal("0.50"), False)),
        ("5ဝ9ဝ", None),  # Myanmar letter WA looks like digit zero: never guessed.  # noqa: RUF001 - intentional Myanmar digits
        ("5၀90", None),  # Mixed digit scripts in one number.  # noqa: RUF001 - intentional Myanmar digits
        ("1,460.00 / 1,460.00", None),
        ("1,46,0.00", None),
        ("MMK", None),
    ],
)
def test_read_number(text: str, expected: object) -> None:
    assert read_number(text) == expected


def test_scale_is_preserved() -> None:
    reading = read_number("1,460.00")
    assert reading is not None
    assert reading[0].as_tuple().exponent == -2


def test_digit_script() -> None:
    assert digit_script("၅၀၉၀") is DigitScript.MYANMAR
    assert digit_script("5090") is DigitScript.ASCII
    assert digit_script("5၀") is DigitScript.MIXED  # noqa: RUF001 - intentional Myanmar digits
    assert digit_script("ကျပ်") is DigitScript.NONE


@pytest.mark.parametrize(
    ("fields", "check"),
    [
        ({}, AmountCheck.CONSISTENT),
        (
            {"amount": "5090", "original_amount_text": "၅၀၉၀", "original_amount_line": "၅၀၉၀ ကျပ်"},
            AmountCheck.CONSISTENT,
        ),
        ({"original_amount_text": "1,460.00 MMK"}, AmountCheck.CURRENCY_BOUNDARY),
        ({"amount": "1460"}, AmountCheck.SCALE_DIFFERENCE),
        (
            {"original_amount_text": "1,860.00", "original_amount_line": "1,860.00 MMK"},
            AmountCheck.VALUE_CONFLICT,
        ),
        ({"original_amount_line": "1,860.00 MMK"}, AmountCheck.LINE_CONFLICT),
        ({"original_amount_text": "၁ဝဝ", "original_amount_line": None}, AmountCheck.AMBIGUOUS),
        ({"original_amount_text": None}, AmountCheck.NOT_CHECKED),
        ({"amount": None}, AmountCheck.NOT_CHECKED),
        # A printed leading zero still agrees in value and scale.
        (
            {"original_amount_text": "01,460.00", "original_amount_line": None},
            AmountCheck.CONSISTENT,
        ),
    ],
)
def test_check_amount(fields: dict[str, object], check: AmountCheck) -> None:
    assert check_amount(tx(**fields)) is check
    assert check_amount(None) is AmountCheck.NOT_CHECKED


@pytest.mark.parametrize(
    ("expected", "line", "actual", "label"),
    [
        ("1,460.00", "1,460.00 MMK", "1,460.00", "exact"),
        ("1,460.00", "1,460.00 MMK", "1,460.00 MMK", "currency_boundary"),
        ("3,825.00", "MMK 3,825.00", "MMK 3,825.00", "currency_boundary"),
        ("၅၀၉၀", "၅၀၉၀ ကျပ်", "၅၀၉၀ ကျပ်", "currency_boundary"),
        ("၅၀၉၀", "၅၀၉၀ ကျပ်", "5090", "digit_script"),
        ("1,460.00", "1,460.00 MMK", "1460", "mismatch"),
        ("1,460.00", "1,460.00 MMK", "1,860.00", "mismatch"),
        ("1,460.00", "1,460.00 MMK", None, "missing"),
        (None, None, "1", "not_applicable"),
    ],
)
def test_transcription_classes(
    expected: str | None, line: str | None, actual: str | None, label: str
) -> None:
    assert transcription(expected, line, actual) == label


def obs(
    category: Cat = Cat.TEXT_INCONSISTENCY,
    severity: Sev = Sev.INFORMATIONAL,
    indicator: Ind | None = None,
    page: int | None = None,
) -> AIObservation:
    return AIObservation(
        category=category,
        severity=severity,
        description="Provider prose is never trusted for decisions.",
        indicator=indicator,
        page=page,
    )


def claims(
    observations: tuple[AIObservation, ...] = (),
    *,
    transaction: ExtractedTransaction | str | None = "default",
    quality: DocumentQuality = DocumentQuality.READABLE,
    kind: DocumentType = DocumentType.PAYMENT_RECEIPT,
    limitations: tuple[str, ...] = (),
    omit: bool = False,
) -> ProviderAnalysis:
    data: dict[str, object] = {
        "document_type": kind,
        "languages": (ReceiptLanguage.ENGLISH,),
        "quality": quality,
        "transaction": tx() if transaction == "default" else transaction,
        "limitations": limitations,
    }
    if not omit:
        data["observations"] = observations
    return ProviderAnalysis(**data)  # type: ignore[arg-type]


def assess(response: ProviderAnalysis, policy: str = POLICY_V2) -> AnalysisResult:
    service = ReceiptAssessmentService(FakeAIProvider(response), AppSettings(), policy)
    assert service.policy == policy
    result = asyncio.run(service.assess(upload()))
    assert result.policy == policy
    assert result.payment_verified is False
    assert result.independent_verification_required is True
    assert "Provider prose" not in result.model_dump_json()
    return result


EDIT_HIGH = obs(Cat.VISUAL_INCONSISTENCY, Sev.HIGH, Ind.EDIT_ARTIFACT)
CONFLICT_MEDIUM = obs(Cat.TEXT_INCONSISTENCY, Sev.MEDIUM, Ind.CONTENT_CONFLICT)
FORMAT_NOTE = obs(Cat.TEXT_INCONSISTENCY, Sev.INFORMATIONAL, Ind.FORMATTING_VARIATION)
MISSING_NOTE = obs(Cat.MISSING_INFORMATION, Sev.LOW, Ind.MISSING_FIELD)
OTHER_NOTE = obs(Cat.OTHER, Sev.INFORMATIONAL, Ind.OTHER_NOTE)


@pytest.mark.parametrize(
    ("response", "status", "reason"),
    [
        (claims(), Status.NO_OBVIOUS_ANOMALIES, Reason.NO_OBSERVATIONS),
        (
            claims((FORMAT_NOTE, MISSING_NOTE, OTHER_NOTE)),
            Status.NO_OBVIOUS_ANOMALIES,
            Reason.BENIGN_NOTES_ONLY,
        ),
        (claims((EDIT_HIGH,)), Status.SUSPICIOUS, Reason.SUSPICIOUS_INDICATOR),
        (claims((CONFLICT_MEDIUM, FORMAT_NOTE)), Status.SUSPICIOUS, Reason.SUSPICIOUS_INDICATOR),
        # A clear edit stays reviewable when details are missing or partially readable.
        (
            claims((EDIT_HIGH,), transaction=tx(transaction_reference=None)),
            Status.SUSPICIOUS,
            Reason.SUSPICIOUS_INDICATOR,
        ),
        (
            claims((EDIT_HIGH,), quality=DocumentQuality.PARTIALLY_READABLE),
            Status.SUSPICIOUS,
            Reason.SUSPICIOUS_INDICATOR,
        ),
        # ...but never on an unreadable image, a non-receipt or an omitted list.
        (
            claims((EDIT_HIGH,), quality=DocumentQuality.UNREADABLE),
            Status.INCONCLUSIVE,
            Reason.NOT_FULLY_READABLE,
        ),
        (
            claims((EDIT_HIGH,), kind=DocumentType.OTHER_DOCUMENT, transaction=None),
            Status.INCONCLUSIVE,
            Reason.NOT_A_RECEIPT,
        ),
        (claims(omit=True), Status.INCONCLUSIVE, Reason.OBSERVATIONS_OMITTED),
        (claims((obs(page=2),)), Status.INCONCLUSIVE, Reason.PAGE_CONFLICT),
        # Legitimate abstentions are preserved.
        (
            claims(transaction=tx(transaction_reference=None)),
            Status.INCONCLUSIVE,
            Reason.REQUIRED_FIELDS_MISSING,
        ),
        (
            claims(quality=DocumentQuality.PARTIALLY_READABLE),
            Status.INCONCLUSIVE,
            Reason.NOT_FULLY_READABLE,
        ),
        (
            claims(limitations=("Glare covers the reference.",)),
            Status.INCONCLUSIVE,
            Reason.PROVIDER_LIMITATIONS,
        ),
        (
            claims((obs(Cat.VISUAL_INCONSISTENCY, Sev.LOW, Ind.EDIT_ARTIFACT),)),
            Status.INCONCLUSIVE,
            Reason.WEAK_INDICATOR,
        ),
        (
            claims((obs(Cat.TEXT_INCONSISTENCY, Sev.INFORMATIONAL, Ind.CONTENT_CONFLICT),)),
            Status.INCONCLUSIVE,
            Reason.WEAK_INDICATOR,
        ),
        # Untyped v1-style observations keep their v1 meaning.
        (claims((obs(),)), Status.INCONCLUSIVE, Reason.WEAK_INDICATOR),
        (claims((obs(Cat.DOCUMENT_QUALITY),)), Status.INCONCLUSIVE, Reason.UNCLASSIFIED_CONCERN),
        (claims((obs(Cat.OTHER, Sev.HIGH),)), Status.INCONCLUSIVE, Reason.UNCLASSIFIED_CONCERN),
        # Contradictory typing and conflicting strength never become decisive.
        (
            claims((obs(Cat.MISSING_INFORMATION, Sev.HIGH, Ind.EDIT_ARTIFACT),)),
            Status.INCONCLUSIVE,
            Reason.UNCLASSIFIED_CONCERN,
        ),
        (
            claims((obs(Cat.TEXT_INCONSISTENCY, Sev.HIGH, Ind.FORMATTING_VARIATION),)),
            Status.INCONCLUSIVE,
            Reason.SEVERITY_CONFLICT,
        ),
        (
            claims((obs(Cat.DOCUMENT_QUALITY, Sev.LOW, Ind.IMAGE_QUALITY),)),
            Status.INCONCLUSIVE,
            Reason.NOT_FULLY_READABLE,
        ),
        (
            claims((obs(Cat.DOCUMENT_QUALITY, Sev.INFORMATIONAL, Ind.IMAGE_QUALITY),)),
            Status.NO_OBVIOUS_ANOMALIES,
            Reason.BENIGN_NOTES_ONLY,
        ),
        # Amount transcription conflicts block; harmless boundary differences do not.
        (
            claims(transaction=tx(original_amount_text="1,860.00", original_amount_line=None)),
            Status.INCONCLUSIVE,
            Reason.EXTRACTION_CONFLICT,
        ),
        (
            claims(transaction=tx(original_amount_line="9,999.00 MMK")),
            Status.INCONCLUSIVE,
            Reason.EXTRACTION_CONFLICT,
        ),
        (
            claims(transaction=tx(original_amount_text="1,460.00 MMK")),
            Status.NO_OBVIOUS_ANOMALIES,
            Reason.NO_OBSERVATIONS,
        ),
        (
            claims(transaction=tx(amount="1460")),
            Status.NO_OBVIOUS_ANOMALIES,
            Reason.NO_OBSERVATIONS,
        ),
    ],
)
def test_v2_matrix(response: ProviderAnalysis, status: Status, reason: Reason) -> None:
    result = assess(response)
    assert (result.status, result.reason) == (status, reason)
    assert result.evidence[-1].description.startswith(POLICY_V2)
    if status is Status.INCONCLUSIVE:
        assert len(result.limitations) >= 2


def test_boundary_difference_is_not_editing_evidence() -> None:
    result = assess(claims(transaction=tx(original_amount_text="1,460.00 MMK")))
    assert result.amount_check is AmountCheck.CURRENCY_BOUNDARY
    rule = [e for e in result.evidence if "Amount text check" in e.description]
    assert len(rule) == 1
    assert rule[0].category is Cat.OTHER
    assert "Not evidence of editing" in rule[0].description


@pytest.mark.parametrize(
    "response",
    [
        claims(),
        claims((obs(),)),
        claims((FORMAT_NOTE,)),
        claims((EDIT_HIGH,)),
        claims(transaction=tx(transaction_reference=None)),
        claims((obs(Cat.OTHER, Sev.HIGH),)),
    ],
)
def test_v1_policy_unchanged_and_default(response: ProviderAnalysis) -> None:
    service = ReceiptAssessmentService(FakeAIProvider(response), AppSettings())
    assert service.policy == POLICY_VERSION
    result = asyncio.run(service.assess(upload()))
    assert result.policy == POLICY_VERSION
    assert result.amount_check is None
    assert not any("Amount text check" in e.description for e in result.evidence)
    # v1 ignores indicators entirely: an informational formatting note still abstains.
    if response.observations and all(
        o.severity is Sev.INFORMATIONAL for o in response.observations
    ):
        assert result.status is Status.INCONCLUSIVE


def test_baseline_pattern_under_both_policies() -> None:
    """Untyped informational text notes caused the G5.3.2 clean-control abstentions."""
    baseline = claims((obs(),))
    assert assess(baseline, POLICY_VERSION).status is Status.INCONCLUSIVE
    assert assess(baseline).status is Status.INCONCLUSIVE
    typed = claims((FORMAT_NOTE,))
    assert assess(typed, POLICY_VERSION).status is Status.INCONCLUSIVE
    assert assess(typed).status is Status.NO_OBVIOUS_ANOMALIES


@pytest.mark.parametrize("name", ["Test Kite", "Mock Lilac", "SYNTHETIC BANK", "နမူနာ", None])
def test_no_name_or_label_shortcuts(name: str | None) -> None:
    for observations in ((), (EDIT_HIGH,), (obs(),), (FORMAT_NOTE,)):
        reference = assess(claims(observations, transaction=tx()))
        renamed = assess(claims(observations, transaction=tx(provider_name=name)))
        assert (renamed.status, renamed.reason) == (reference.status, reference.reason)


def test_unknown_policy_rejected() -> None:
    with pytest.raises(ProcessingError):
        ReceiptAssessmentService(FakeAIProvider(claims()), AppSettings(), "G9.9-v9")


def test_v2_evidence_carries_structured_labels_only() -> None:
    result = assess(claims((EDIT_HIGH, FORMAT_NOTE)))
    labelled = [e for e in result.evidence if e.severity is not None]
    assert [(e.severity, e.indicator) for e in labelled] == [
        (Sev.HIGH, Ind.EDIT_ARTIFACT),
        (Sev.INFORMATIONAL, Ind.FORMATTING_VARIATION),
    ]
