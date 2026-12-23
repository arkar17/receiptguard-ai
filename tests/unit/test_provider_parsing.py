"""Synthetic wire inputs exercise both the JSON safety pass and strict model validation."""

import json
from datetime import date, time
from decimal import Decimal
from typing import Never, cast

import pytest
from app.errors import ProcessingError, ProcessingErrorCode
from app.providers.parsing import MAX_JSON_DEPTH, MAX_RESPONSE_BYTES, parse_provider_response
from app.schemas.provider import ProviderAnalysis

BASE = '{"document_type":"PAYMENT_RECEIPT","quality":"READABLE","languages":["ENGLISH"]}'


@pytest.mark.parametrize(
    ("languages", "name"),
    [(["ENGLISH"], "Test A"), (["BURMESE"], "မောင်မောင်"), (["BURMESE", "ENGLISH"], "မမြ Test")],
)
def test_native_json_forms(languages: list[str], name: str) -> None:
    payload = json.loads(BASE)
    payload["languages"] = languages
    payload["transaction"] = {
        "sender_name": name,
        "amount": "123456789012345678.123400",
        "transaction_reference": "0007",
        "transaction_date": "2024-02-29",
        "transaction_time": "09:15",
    }
    payload["limitations"] = ['literal "quote" and \\ ' + "[{" * 20]
    text = json.dumps(payload, ensure_ascii=False)
    result = parse_provider_response(text)
    assert result == parse_provider_response(text.encode())
    assert result == ProviderAnalysis.model_validate_json(text)
    tx = result.transaction
    assert tx is not None
    assert tx.sender_name == name
    assert tx.recipient_name is None
    assert tx.transaction_reference == "0007"
    assert tx.amount == Decimal("123456789012345678.123400")
    assert str(tx.amount) == payload["transaction"]["amount"]
    assert tx.transaction_date == date(2024, 2, 29)
    assert tx.transaction_time == time(9, 15)


@pytest.mark.parametrize(
    "raw",
    [
        "",
        b"",
        "  ",
        "{",
        "[]",
        "null",
        '"text"',
        b"\xff",
        BASE.encode("utf-16"),
        "\ud800",
        BASE + " trailing",
        BASE + BASE,
        "Result: " + BASE,
        "```json\n" + BASE + "\n```",
        BASE[:-1] + ",}",
        BASE[:-1] + ',"transaction":{"amount":1.5}}',
        BASE[:-1] + ',"transaction":{"transaction_date":"2023-02-29"}}',
        BASE[:-1] + ',"limitations":["\\ud800"]}',
        bytearray(BASE.encode()),
        {"quality": "READABLE"},
        None,
    ],
)
def test_invalid_wire(raw: object) -> None:
    with pytest.raises(ProcessingError) as caught:
        parse_provider_response(cast(str | bytes, raw))
    assert caught.value.code is ProcessingErrorCode.INVALID_PROVIDER_OUTPUT


@pytest.mark.parametrize(
    "extra",
    [
        '"quality":"READABLE"',
        '"quality":"UNREADABLE"',
        r'"qual\u0069ty":"READABLE"',
        '"transaction":{"amount":"1","amount":"2"}',
        '"observations":[{"severity":"LOW","severity":"HIGH","description":"x","category":"OTHER"}]',
    ],
)
def test_duplicate_keys(extra: str) -> None:
    raw = BASE[:-1] + "," + extra + "}"
    # Without the pairs hook each of these would silently become a valid response.
    ProviderAnalysis.model_validate_json(raw)
    with pytest.raises(ProcessingError) as caught:
        parse_provider_response(raw)
    assert caught.value.code is ProcessingErrorCode.INVALID_PROVIDER_OUTPUT


def _unexpected(*args: object, **kwargs: object) -> Never:
    pytest.fail("unexpected parser stage")


@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity"])
def test_constants_rejected_before_schema(token: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ProviderAnalysis, "model_validate_json", _unexpected)
    with pytest.raises(ProcessingError) as caught:
        parse_provider_response(BASE[:-1] + ',"transaction":{"amount":' + token + "}}")
    assert caught.value.code is ProcessingErrorCode.INVALID_PROVIDER_OUTPUT


@pytest.mark.parametrize(
    "field",
    [
        "unknown",
        "payment_verified",
        "payment_approved",
        "assessment_status",
        "local_metadata",
        "evidence",
        "deterministic_rule_results",
    ],
)
def test_no_authority(field: str) -> None:
    with pytest.raises(ProcessingError) as caught:
        parse_provider_response(BASE[:-1] + ',"' + field + '":true}')
    assert caught.value.code is ProcessingErrorCode.INVALID_PROVIDER_OUTPUT


def test_depth_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(json, "loads", _unexpected)
    for depth in (MAX_JSON_DEPTH + 1, 2000):
        with pytest.raises(ProcessingError) as caught:
            parse_provider_response("[" * depth + "]" * depth)
        assert caught.value.code is ProcessingErrorCode.INVALID_PROVIDER_OUTPUT


def test_decoder_recursion(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args: object, **kwargs: object) -> Never:
        raise RecursionError("synthetic decoder error")

    monkeypatch.setattr(json, "loads", fail)
    with pytest.raises(ProcessingError) as caught:
        parse_provider_response(BASE)
    assert caught.value.code is ProcessingErrorCode.INVALID_PROVIDER_OUTPUT
    assert caught.value.__context__ is None


def test_byte_limit_before_parsing(monkeypatch: pytest.MonkeyPatch) -> None:
    body = BASE[:-1] + ',"limitations":["မြန်မာ"]}'
    exact = body + " " * (MAX_RESPONSE_BYTES - len(body.encode()))
    assert len(exact.encode()) == 131072
    assert len(exact + " ") < MAX_RESPONSE_BYTES
    assert parse_provider_response(exact).limitations == ("မြန်မာ",)
    assert parse_provider_response(exact.encode()) == parse_provider_response(exact)
    monkeypatch.setattr(json, "loads", _unexpected)
    monkeypatch.setattr(ProviderAnalysis, "model_validate_json", _unexpected)
    for raw in (
        exact + " ",
        exact.encode() + b" ",
        b"\xff" * (MAX_RESPONSE_BYTES + 1),
        " " * (MAX_RESPONSE_BYTES + 1),
    ):
        with pytest.raises(ProcessingError) as caught:
            parse_provider_response(raw)
        assert caught.value.code is ProcessingErrorCode.PROVIDER_RESPONSE_TOO_LARGE
