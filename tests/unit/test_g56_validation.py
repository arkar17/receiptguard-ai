"""G5.6 Myanmar validation remediation: stable codes, extraction-v3 and timeout bounds."""

import asyncio
import hashlib
import json
from typing import Any

import httpx2
import pytest
from app.errors import ProcessingError
from app.errors import ProcessingErrorCode as Code
from app.providers import gemini
from app.providers.gemini_diagnostics import ValidationDiagnostics
from app.providers.gemini_schema import (
    EXTRACTION_V2,
    EXTRACTION_V3,
    PROMPT_V2,
    PROMPT_V3,
    generation_schema_v2,
)
from app.providers.validation_diagnostics import Stage
from app.schemas.enums import DocumentType, ReceiptLanguage
from app.schemas.provider import ProviderAnalysis
from pydantic import SecretStr, ValidationError

from tests.unit.test_g54_extraction import MY_PROVIDER, claims
from tests.unit.test_gemini import DOC, KEY, Local, envelope

# extraction-v2 as used by G5.4-DEV-1. It must stay reproducible.
V2_PROMPT_SHA = "f121d7e9e66c79c32d3afe6971ea98e82ba46cd9b81b0446123ee7ca957063bd"
V2_SCHEMA_SHA = "62fa49962d13d1ad7e3c092268444b5b37721f2fbea8387637f62b63a1865469"


def _digest(value: object) -> str:
    text = value if isinstance(value, str) else json.dumps(value, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def _invoke(body: dict[str, Any], extraction: Any = EXTRACTION_V3) -> tuple[Any, Any, Any]:
    local = Local(httpx2.Response(200, json=envelope(json.dumps(body, ensure_ascii=False))))
    stats = ValidationDiagnostics()

    async def run() -> Any:
        async with gemini._configured_gemini(
            SecretStr(KEY),
            lambda: local,
            gemini.PRIMARY,
            one_shot=True,
            diagnostics=stats,
            extraction=extraction,
            timeout=gemini.EXTENDED_TIMEOUT,
        ) as provider:
            try:
                return await provider.analyze(DOC)
            except ProcessingError as exc:
                return exc

    result = asyncio.run(run())
    (request,) = local.requests
    return result, stats, json.loads(request.content)


def test_v2_frozen_and_v3_extends_it() -> None:
    assert _digest(PROMPT_V2) == V2_PROMPT_SHA
    assert _digest(generation_schema_v2()) == V2_SCHEMA_SHA
    assert EXTRACTION_V2.schema() == generation_schema_v2()
    # Every v2 amount, date and observation rule is kept verbatim in v3.
    body = PROMPT_V2.split("\n", 1)[1]
    assert body in PROMPT_V3
    assert PROMPT_V3.startswith("ReceiptGuard extraction v3")
    for rule in (
        "List each language at most once",
        "Use UNKNOWN only alone",
        "Myanmar script, including Myanmar digits, is BURMESE",
        "Provide transaction only when document_type is PAYMENT_RECEIPT",
        "provider_name",
        "amount must be greater than zero",
    ):
        assert rule in PROMPT_V3
    for leak in ("Test Kite", "Mock", "Demo", "synthetic", "f0", "modified", "clean"):
        assert leak not in PROMPT_V3
    schema = EXTRACTION_V3.schema()
    assert "PAYMENT_RECEIPT" in schema["properties"]["transaction"]["description"]
    assert "UNKNOWN only alone" in schema["properties"]["languages"]["description"]
    # The v3 hints never relax the contract itself.
    assert schema["properties"]["languages"]["maxItems"] == 3
    assert schema["$defs"]["ExtractedTransaction"]["additionalProperties"] is False


def test_v3_request_uses_extended_timeout() -> None:
    result, _, sent = _invoke(claims())
    assert sent["systemInstruction"]["parts"] == [{"text": PROMPT_V3}]
    assert sent["generationConfig"]["responseJsonSchema"] == EXTRACTION_V3.schema()
    assert result.transaction.provider_name == MY_PROVIDER
    assert gemini.EXTENDED_TIMEOUT.http_ms == 40_000
    assert gemini.EXTENDED_TIMEOUT.deadline_seconds == 45
    assert gemini.STANDARD_TIMEOUT.http_ms == 20_000


@pytest.mark.parametrize(
    "timeout",
    [
        object(),
        gemini.TimeoutPolicy("custom", 600_000, 900),
        gemini.TimeoutPolicy("extended-40s", 1, 1),
    ],
)
def test_unapproved_timeout_rejected(timeout: object) -> None:
    local = Local(httpx2.Response(200, json=envelope()))

    async def run() -> None:
        async with gemini._configured_gemini(
            SecretStr(KEY),
            lambda: local,
            gemini.PRIMARY,
            one_shot=True,
            timeout=timeout,  # type: ignore[arg-type]
        ):
            pytest.fail("composed with an unapproved timeout")

    with pytest.raises(ProcessingError):
        asyncio.run(run())
    assert local.requests == []


@pytest.mark.parametrize(
    ("change", "issue"),
    [
        # Every model-level constraint now has its own value-free code (G5.4-DEV-1 saw only
        # <root>:value_error for two Myanmar receipts).
        ({"languages": ["BURMESE", "BURMESE"]}, ("<root>", "duplicate_language")),
        ({"languages": ["UNKNOWN", "BURMESE"]}, ("<root>", "unknown_language_combined")),
        ({"document_type": "UNKNOWN"}, ("<root>", "transaction_without_receipt")),
        ({"document_type": "OTHER_DOCUMENT"}, ("<root>", "transaction_without_receipt")),
        ({"transaction": {"amount": "0"}}, ("transaction.amount", "non_positive_amount")),
        ({"transaction": {"amount": "၅၀၉၀"}}, ("transaction.amount", "money_format")),
        ({"transaction": {"fee": "-1"}}, ("transaction.fee", "money_format")),
        ({"transaction": {"provider_name": "   "}}, ("transaction.provider_name", "blank_text")),
        (
            {"transaction": {"transaction_time": "10:20+06:30"}},
            ("transaction.transaction_time", "time_offset"),
        ),
        ({"transaction": {"currency": "ကျပ်"}}, ("transaction.currency", "string_pattern_mismatch")),
        (
            {"transaction": {"transaction_date": "၂၀၂၅-၀၄-၁၄"}},
            ("transaction.transaction_date", "date_parsing"),
        ),
        ({"languages": ["BURMESE", "MYANMAR"]}, ("languages[]", "enum")),
    ],
)
def test_specific_codes(change: dict[str, Any], issue: tuple[str, str]) -> None:
    body = claims()
    if "transaction" in change:
        body["transaction"] = {**body["transaction"], **change["transaction"]}
    else:
        body.update(change)
    result, stats, _ = _invoke(body)
    assert isinstance(result, ProcessingError)
    assert result.code is Code.INVALID_PROVIDER_OUTPUT
    assert stats.validation_stage is Stage.SCHEMA
    assert stats.validation_issues == (issue,)
    assert ("<root>", "value_error") not in stats.validation_issues


@pytest.mark.parametrize(
    "change",
    [
        # Digit scripts: Myanmar digits in printed text, ASCII in normalized values.
        {
            "original_amount_text": "၆,၉၇၅.၀၀",  # noqa: RUF001 - intentional Myanmar digits
            "original_amount_line": "၆,၉၇၅.၀၀ ကျပ်",  # noqa: RUF001 - intentional Myanmar digits
            "amount": "6975.00",
        },
        {
            "original_amount_text": "6,975.00",
            "original_amount_line": "6,975.00 ကျပ်",
            "amount": "6975.00",
        },
        # Currency: printed Kyat word kept as text, ISO code normalized, or both null.
        {"currency": None, "original_currency_text": None},
        {"currency": "MMK", "original_currency_text": "Ks"},
        # Nullable fields: every optional value absent.
        {
            k: None
            for k in (
                "provider_name",
                "original_amount_text",
                "original_amount_line",
                "original_currency_text",
                "transaction_date",
                "original_datetime_text",
            )
        },
    ],
)
def test_myanmar_regressions_validate(change: dict[str, Any]) -> None:
    body = claims()
    body["transaction"] = {
        k: v for k, v in {**body["transaction"], **change}.items() if v is not None
    }
    result, stats, _ = _invoke(body)
    assert not isinstance(result, ProcessingError), stats.validation_issues
    assert stats.validation_stage is None


@pytest.mark.parametrize(
    ("languages", "kind", "transaction"),
    [
        (["BURMESE", "ENGLISH"], "PAYMENT_RECEIPT", True),
        (["BURMESE"], "OTHER_DOCUMENT", False),
        (["UNKNOWN"], "UNKNOWN", False),
        (["ENGLISH", "BURMESE", "OTHER"], "PAYMENT_RECEIPT", True),
    ],
)
def test_language_and_classification(languages: list[str], kind: str, transaction: bool) -> None:
    body = claims()
    body.update(languages=languages, document_type=kind)
    if not transaction:
        body["transaction"] = None
    result, _, _ = _invoke(body)
    assert result.document_type is DocumentType(kind)
    assert [lang.value for lang in result.languages] == languages
    assert (result.transaction is not None) is transaction


def test_burmese_visual_observations_validate() -> None:
    body = claims()
    body["observations"] = [
        {
            "category": "VISUAL_INCONSISTENCY",
            "severity": "LOW",
            "indicator": "EDIT_ARTIFACT",
            "description": "ငွေပမာဏ ဘေးတွင် နောက်ခံအရောင် ကွဲပြားသည်။",
            "supporting_excerpt": "၅၀၉၀",
            "page": 1,
        },
        {
            "category": "TEXT_INCONSISTENCY",
            "severity": "INFORMATIONAL",
            "indicator": "FORMATTING_VARIATION",
            "description": "မ" * 512,
        },
    ]
    result, _, _ = _invoke(body)
    assert len(result.observations) == 2
    body["observations"][1]["description"] = "မ" * 513
    rejected, stats, _ = _invoke(body)
    assert isinstance(rejected, ProcessingError)
    assert stats.validation_issues == (("observations[].description", "too_long"),)


def test_root_codes_keep_messages_and_hide_values() -> None:
    data = json.dumps(claims(**{}) | {"languages": ["BURMESE", "BURMESE"]}, ensure_ascii=False)
    with pytest.raises(ValidationError) as caught:
        ProviderAnalysis.model_validate_json(data)
    (error,) = caught.value.errors()
    assert error["type"] == "duplicate_language"
    assert error["msg"] == "duplicate language"
    assert MY_PROVIDER not in str(caught.value)
    assert ReceiptLanguage.BURMESE.value in data
