import json
from datetime import UTC, date, time, timedelta, timezone
from decimal import Decimal

import pytest
from app.schemas.transaction import ExtractedTransaction as Transaction
from pydantic import ValidationError


def test_exact_boundary_and_zero_fee() -> None:
    amount = "999999999999999999.123400"
    tx = Transaction(amount=Decimal(amount), fee=Decimal(0))
    wire = tx.model_dump_json()
    assert json.loads(wire)["amount"] == amount
    assert Transaction.model_validate_json(wire) == tx
    assert Transaction.model_validate({"amount": "0.000001"}).amount == Decimal("0.000001")


@pytest.mark.parametrize(
    "value",
    [
        0.1,
        True,
        1,
        "-1",
        "-0",
        "+2",
        "01",
        "1.",
        ".5",
        "1,000",
        "၁၂",
        "1e3",
        " 1",
        "1\n",
        "NaN",
        "Infinity",
        "-Infinity",
        "1.1234567",
        "9" * 19,
        "1" * 5000,
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
        Decimal("-1"),
        Decimal("1.0000000"),
        Decimal("1E+999999"),
        Decimal("0E-999999"),
        Decimal("1" * 19),
    ],
)
def test_invalid_money(value: object) -> None:
    for field in ("amount", "fee"):
        with pytest.raises(ValidationError):
            Transaction.model_validate({field: value})


@pytest.mark.parametrize("token", ["0", "1", "1.5", "true", '"0.00"', "NaN", "Infinity"])
def test_json_amount_requires_positive_string(token: str) -> None:
    with pytest.raises(ValidationError):
        Transaction.model_validate_json('{"amount":' + token + "}")


def test_preserve_partial_unicode() -> None:
    fields = {
        "sender_name": " မောင်မောင် A\u0301 ",
        "recipient_name": "မမြ",
        "transaction_reference": "0007",
        "original_amount_text": "၁၂၃ ကျပ်",
        "original_currency_text": "ကျပ်",
        "original_datetime_text": "မနေ့က 3 PM",
    }
    tx = Transaction.model_validate_json(json.dumps(fields))
    assert tx.model_dump(exclude_none=True) == fields
    assert all(
        v is None
        for v in (tx.amount, tx.currency, tx.fee, tx.transaction_date, tx.transaction_time)
    )
    assert json.loads(tx.model_dump_json())["amount"] is None


@pytest.mark.parametrize("code", ["MMK", "THB", "EUR", "USD", "ZZZ"])
def test_currency_syntax_only(code: str) -> None:
    assert Transaction(currency=code).currency == code


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("currency", "mmk"),
        ("currency", "USD "),
        ("currency", "$"),
        ("currency", " A1"),
        ("transaction_reference", 7),
        ("transaction_reference", "\t"),
        ("sender_name", "  "),
        ("sender_name", "a\x00b"),
        ("sender_name", "a\nb"),
        ("sender_name", "a" * 129),
        ("original_amount_text", "a" * 257),
        ("phone_number", "synthetic"),
        ("transaction_date", "2024-02-29"),
        ("transaction_time", time(9, tzinfo=UTC, fold=1)),
    ],
)
def test_invalid_python_fields(field: str, value: object) -> None:
    with pytest.raises(ValidationError):
        Transaction.model_validate({field: value})


def test_date_and_time_independent() -> None:
    day = Transaction.model_validate_json('{"transaction_date":"2024-02-29"}')
    assert day.transaction_date == date(2024, 2, 29)
    assert day.transaction_time is None
    clock = Transaction.model_validate_json('{"transaction_time":"09:05:01.123456"}')
    assert clock.transaction_time == time(9, 5, 1, 123456)
    assert clock.transaction_time.tzinfo is None
    assert clock.transaction_date is None
    assert Transaction.model_validate_json(clock.model_dump_json()) == clock


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("transaction_date", "2023-02-29"),
        ("transaction_date", "2024-01-01T00:00:00"),
        ("transaction_date", 1700000000),
        ("transaction_time", "12:01ZZ"),
        ("transaction_time", "12:01+06:60"),
        ("transaction_time", "25:00"),
        ("transaction_time", "02:15:00.1234567"),
    ],
)
def test_invalid_json_temporal(field: str, value: object) -> None:
    with pytest.raises(ValidationError):
        Transaction.model_validate_json(json.dumps({field: value}))


@pytest.mark.parametrize(
    ("wire", "expected"),
    [
        ("12:01Z", time(12, 1, tzinfo=UTC)),
        ("12:01+06:30", time(12, 1, tzinfo=timezone(timedelta(hours=6, minutes=30)))),
        ("00:05:02.123456-04:00", time(0, 5, 2, 123456, tzinfo=timezone(-timedelta(hours=4)))),
        ("23:59+14:00", time(23, 59, tzinfo=timezone(timedelta(hours=14)))),
        ("09:05", time(9, 5)),
        (None, None),
    ],
)
def test_clock_round_trip(wire: str | None, expected: time | None) -> None:
    tx = Transaction.model_validate_json(json.dumps({"transaction_time": wire}))
    assert tx.transaction_time == expected
    assert Transaction.model_validate(tx).transaction_time == expected
    restored = Transaction.model_validate_json(tx.model_dump_json())
    if expected is not None:
        assert restored.transaction_time is not None
        assert restored.transaction_time.isoformat() == expected.isoformat()
    else:
        assert restored.transaction_time is None


@pytest.mark.parametrize(
    "invalid",
    [
        "10:00+14:01",
        "10:00-00:00",
        "09:60",
        "25:61Z",
        "08:10+0630",
        "09:15 UTC",
        "9:15 AM",
        "၀၉:၁၅",
        123,
    ],
)
def test_invalid_normalized_clock(invalid: object) -> None:
    with pytest.raises(ValidationError):
        Transaction.model_validate_json(json.dumps({"transaction_time": invalid}))
