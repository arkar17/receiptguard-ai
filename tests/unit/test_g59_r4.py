"""Printed receipt dates: deterministic reading, conflicts, display and frozen history."""

from datetime import date
from uuid import uuid4

import pytest
from app.bot import explain
from app.config import AppSettings
from app.providers.gemini_schema import EXTRACTION_V4
from app.schemas.enums import AmountCheck, AssessmentStatus, DateCheck, DecisionReason
from app.schemas.provider import ProviderAnalysis
from app.schemas.transaction import ExtractedTransaction
from app.services.assessment import (
    POLICY_V2,
    POLICY_V3,
    POLICY_VERSION,
    ReceiptAssessmentService,
    _assess,
)
from app.services.receipt_date import (
    NO_CONVENTIONS,
    DateConvention,
    DateOutcome,
    check_date,
    convention_for,
    read_date,
)
from tools.telegram_preview import _IMAGE, _claims

from tests.unit.test_g56_validation import _invoke
from tests.unit.test_g59_r2 import body
from tests.unit.test_g581_english import check_interface

DMY, MDY = DateConvention.DMY, DateConvention.MDY
PRINTED = "02/12/2026 22:47:38"
DEC, FEB = date(2026, 12, 2), date(2026, 2, 12)


@pytest.mark.parametrize(
    ("text", "convention", "expected"),
    [
        (PRINTED, DMY, DEC),
        (PRINTED, MDY, FEB),
        ("၀၂/၁၂/၂၀၂၆ ၂၂:၄၇:၃၈", DMY, DEC),
        ("ရက်စွဲ ၀၂-၁၂-၂၀၂၆ 22:47", DMY, DEC),
        ("2 / 12 / 2026", DMY, DEC),
        # Only one order exists on the calendar, or both orders agree.
        ("25/12/2026", None, date(2026, 12, 25)),
        ("12/25/2026", None, date(2026, 12, 25)),
        ("05/05/2026", None, date(2026, 5, 5)),
        ("2026-12-02", None, DEC),
        ("2026-12-02", MDY, DEC),
        ("2026-12-02T22:47:38+06:30", None, DEC),
        ("2026/12/02 22:47", None, DEC),
        ("၂၀၂၆-၁၂-၀၂", None, DEC),
        ("2 December 2026", None, DEC),
        ("02 Dec 2026, 9:43 PM", None, DEC),
        ("02-DEC-2026 22:47:38", None, DEC),
        ("Dec 2, 2026 22:47", None, DEC),
        ("Wed, December 2nd, 2026", None, DEC),
        ("2026 Dec. 02", None, DEC),
        ("၂ Dec ၂၀၂၆", None, DEC),
        ("1 Sept 2026", None, date(2026, 9, 1)),
        ("3 May 2026", None, date(2026, 5, 3)),
        ("02/12/2026 22.47.38", DMY, DEC),
        ("29/02/2024", None, date(2024, 2, 29)),
        ("29 Feb 2000", None, date(2000, 2, 29)),
    ],
)
def test_resolved(text: str, convention: DateConvention | None, expected: date) -> None:
    reading = read_date(text, convention)
    assert (reading.outcome, reading.value) == (DateOutcome.RESOLVED, expected)


@pytest.mark.parametrize(
    ("text", "convention", "outcome"),
    [
        (PRINTED, None, DateOutcome.AMBIGUOUS),
        ("၀၂/၁၂/၂၀၂၆", None, DateOutcome.AMBIGUOUS),
        ("02/12/26", None, DateOutcome.AMBIGUOUS),
        ("02/12/26", DMY, DateOutcome.AMBIGUOUS),
        ("0၂/12/2026", DMY, DateOutcome.AMBIGUOUS),
        ("2026-12-02 / 2026-12-03", None, DateOutcome.AMBIGUOUS),
        ("29/02/2025", None, DateOutcome.INVALID),
        ("29 Feb 1900", None, DateOutcome.INVALID),
        ("2025-02-29", None, DateOutcome.INVALID),
        ("31/04/2026", DMY, DateOutcome.INVALID),
        ("32 Dec 2026", None, DateOutcome.INVALID),
        ("2026-13-01", None, DateOutcome.INVALID),
        ("00/00/0000", None, DateOutcome.INVALID),
        # Valid only in the order that the configuration excludes.
        ("12/25/2026", DMY, DateOutcome.INVALID),
        ("25/12/2026", MDY, DateOutcome.INVALID),
        (None, DMY, DateOutcome.NOT_FOUND),
        ("", DMY, DateOutcome.NOT_FOUND),
        ("22:47:38", DMY, DateOutcome.NOT_FOUND),
        ("22.47.38", DMY, DateOutcome.NOT_FOUND),
        ("Yesterday 3 PM", None, DateOutcome.NOT_FOUND),
        ("99902/12/2026", DMY, DateOutcome.NOT_FOUND),
        ("1/02/12/2026", DMY, DateOutcome.NOT_FOUND),
        ("2 Foo 2026", None, DateOutcome.NOT_FOUND),
        # Myanmar letter WA is not a digit zero.
        ("\u101d၂/၁၂/၂၀၂၆", DMY, DateOutcome.NOT_FOUND),
    ],
)
def test_not_resolved(
    text: str | None, convention: DateConvention | None, outcome: DateOutcome
) -> None:
    reading = read_date(text, convention)
    assert (reading.outcome, reading.value) == (outcome, None)


def test_conventions_are_explicit_and_exact() -> None:
    assert not NO_CONVENTIONS
    assert convention_for("KBZPay", NO_CONVENTIONS) is None
    configured = {"Example Pay": DMY}
    assert convention_for("EXAMPLEPAY", configured) is DMY
    assert convention_for("Example Pay Plus", configured) is None
    assert convention_for(None, configured) is None


@pytest.mark.parametrize(
    ("printed", "claimed", "convention", "expected"),
    [
        (PRINTED, FEB, DMY, DateCheck.CONFLICT),
        (PRINTED, DEC, DMY, DateCheck.CONSISTENT),
        (PRINTED, DEC, None, DateCheck.AMBIGUOUS),
        (PRINTED, None, None, DateCheck.AMBIGUOUS),
        ("2 Dec 2026", FEB, None, DateCheck.CONFLICT),
        ("31/02/2026", FEB, None, DateCheck.INVALID),
        ("၂ ဒီဇင်ဘာ ၂၀၂၆", DEC, None, DateCheck.UNCONFIRMED),
        (None, DEC, DMY, DateCheck.UNCONFIRMED),
        ("2 Dec 2026", None, None, DateCheck.NOT_CHECKED),
        (None, None, DMY, DateCheck.NOT_CHECKED),
    ],
)
def test_check(
    printed: str | None,
    claimed: date | None,
    convention: DateConvention | None,
    expected: DateCheck,
) -> None:
    tx = ExtractedTransaction(
        provider_name="Example Pay", original_datetime_text=printed, transaction_date=claimed
    )
    conventions = {"Example Pay": convention} if convention else NO_CONVENTIONS
    assert check_date(tx, conventions) is expected
    assert check_date(None) is DateCheck.NOT_CHECKED


def _receipt(printed: str = PRINTED, claimed: str = "2026-02-12") -> ProviderAnalysis:
    """Mocked extraction-v4 reply reproducing the reported misreading with fictional data."""
    data = body("22:47:38+06:30", printed)
    tx = data["transaction"]
    assert isinstance(tx, dict)
    tx.update(transaction_date=claimed, transaction_reference=None)
    claims, _, _ = _invoke(data, EXTRACTION_V4)
    assert isinstance(claims, ProviderAnalysis)
    return claims


@pytest.mark.parametrize(
    ("order", "check", "note"),
    [
        (None, DateCheck.AMBIGUOUS, "day and month order unclear"),
        (DMY, DateCheck.CONFLICT, "the AI reading did not match this text"),
    ],
)
def test_misread_date_is_withheld(
    order: DateConvention | None, check: DateCheck, note: str
) -> None:
    claims = _receipt()
    assert claims.transaction is not None
    conventions = {claims.transaction.provider_name or "": order} if order else NO_CONVENTIONS
    result = _assess(uuid4(), _IMAGE, claims, POLICY_V3, None, conventions)
    assert result.date_check is check
    assert result.transaction is not None
    assert result.transaction.transaction_date is None
    assert result.transaction.original_datetime_text == PRINTED
    clock = result.transaction.transaction_time
    assert clock is not None
    assert clock.isoformat() == "22:47:38+06:30"
    # The provider's own claim stays available for audit and is not rewritten.
    assert claims.transaction.transaction_date == FEB
    assert result.status is AssessmentStatus.INCONCLUSIVE
    assert result.reason is DecisionReason.REQUIRED_FIELDS_MISSING
    text = explain.render_assessment(result)
    check_interface(text)
    assert f"Date as printed: <code>{PRINTED}</code> (date uncertain, {note})" in text
    assert "Time: <code>22:47:38+06:30</code>" in text
    assert "Could not read the transaction reference." in text
    for wrong in ("2026-02-12", "2026-12-02"):
        assert wrong not in text


def test_consistent_and_unconfirmed_display() -> None:
    result = _assess(uuid4(), _IMAGE, _receipt("2 Dec 2026 22:47:38", "2026-12-02"), POLICY_V3)
    assert result.date_check is DateCheck.CONSISTENT
    assert "Date: <code>2026-12-02 22:47:38+06:30</code>\n" in explain.render_assessment(result)
    printed = "၂ ဒီဇင်ဘာ ၂၀၂၆"
    result = _assess(uuid4(), _IMAGE, _receipt(printed, "2026-12-02"), POLICY_V3)
    text = explain.render_assessment(result)
    check_interface(text)
    assert "</code> (not confirmed against the printed text)" in text
    assert f"Date as printed: <code>{printed}</code>" in text


@pytest.mark.parametrize("policy", [POLICY_VERSION, POLICY_V2])
def test_historical_policies_unchanged(policy: str) -> None:
    claims = _receipt()
    result = _assess(uuid4(), _IMAGE, claims, policy, None, {"KBZPay": DMY})
    assert result.date_check is None
    assert result.transaction == claims.transaction
    assert not any("date-check" in e.description for e in result.evidence)
    assert "Date: <code>2026-02-12 22:47:38+06:30</code>\n" in explain.render_assessment(result)


def test_service_copies_configuration() -> None:
    configured = {"Example Pay": DMY}
    service = ReceiptAssessmentService(
        object(),  # type: ignore[arg-type]
        AppSettings(_env_file=None),
        POLICY_V3,
        date_conventions=configured,
    )
    configured.clear()
    assert service._conventions == {"Example Pay": DMY}


@pytest.mark.parametrize("sign", ["-", "\u2212"])
def test_negative_amount_keeps_sign_as_text(sign: str) -> None:
    claims = _claims(
        [],
        amount="1500.00",
        original_amount_text=f"{sign}1,500.00",
        original_amount_line=None,
    )
    result = _assess(uuid4(), _IMAGE, claims, POLICY_V3)
    assert result.amount_check is AmountCheck.CURRENCY_BOUNDARY
    assert result.transaction is not None
    assert str(result.transaction.amount) == "1500.00"
    text = explain.render_assessment(result)
    assert f"As printed: <code>{sign}1,500.00</code>" in text
    assert "printed minus sign does not confirm a payment" in text
    assert "harmless" not in text
