"""G5.4 extraction versioning, Myanmar reliability and bounded validation diagnostics."""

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
    EXTRACTION_POLICIES,
    EXTRACTION_V1,
    EXTRACTION_V2,
    PROMPT,
    PROMPT_V2,
    ExtractionPolicy,
    generation_schema,
    generation_schema_v2,
)
from app.providers.parsing import parse_provider_response
from app.providers.validation_diagnostics import (
    MAX_ISSUES,
    EnvelopeReason,
    Stage,
    finish_label,
    safe_path,
)
from app.schemas.enums import ObservationIndicator, ReceiptLanguage
from pydantic import SecretStr

from tests.unit.test_gemini import DOC, KEY, MARKER, Local, envelope

# Digests of the frozen extraction-v1 prompt and projected schema used by G5.3.2.
V1_PROMPT_SHA = "6c5cdd21f97984d8e754f35dbe9b80446d33a4ff3a5a7ece78e659699fb01718"
V1_SCHEMA_SHA = "70459d57c049ed196c5ef002f8b68ba342788adaa0d18064efac5874908f713d"
MY_PROVIDER = "နမူနာ ငွေလွှဲဝန်ဆောင်မှု (က)"


def _digest(value: object) -> str:
    text = value if isinstance(value, str) else json.dumps(value, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def claims(**transaction: object) -> dict[str, Any]:
    return {
        "document_type": "PAYMENT_RECEIPT",
        "languages": ["BURMESE"],
        "quality": "READABLE",
        "transaction": {
            "provider_name": MY_PROVIDER,
            "amount": "5090",
            "original_amount_text": "၅၀၉၀",
            "original_amount_line": "၅၀၉၀ ကျပ်",
            "currency": "MMK",
            "original_currency_text": "ကျပ်",
            "transaction_reference": "00040003",
            "transaction_date": "2025-04-14",
            "original_datetime_text": "၂၀၂၅-၀၄-၁၄",
            **transaction,
        },
        "observations": [],
    }


def test_v1_is_frozen() -> None:
    # Key order matters on the wire, so the digest uses insertion order.
    assert _digest(PROMPT) == V1_PROMPT_SHA
    assert _digest(generation_schema()) == V1_SCHEMA_SHA
    assert EXTRACTION_V1.prompt is PROMPT
    assert EXTRACTION_V1.max_output_tokens == 2048
    assert EXTRACTION_V1.schema() == generation_schema()
    assert "original_amount_line" not in json.dumps(generation_schema())
    assert "indicator" not in json.dumps(generation_schema())


def test_v2_contract() -> None:
    schema = generation_schema_v2()
    transaction = schema["$defs"]["ExtractedTransaction"]["properties"]
    observation = schema["$defs"]["AIObservation"]["properties"]
    assert "original_amount_line" in transaction
    assert schema["$defs"]["ObservationIndicator"]["enum"] == [
        i.value for i in ObservationIndicator
    ]
    assert "indicator" in observation
    assert EXTRACTION_V2.schema() == schema
    assert EXTRACTION_V2.max_output_tokens == 4096
    assert set(EXTRACTION_POLICIES) == {
        "extraction-v1",
        "extraction-v2",
        "extraction-v3",
        "extraction-v4",
    }
    for phrase in (
        "ReceiptGuard extraction v2",
        "untrusted",
        "without any currency",
        "including the currency",
        "Convert Myanmar digits to ASCII",
        "keep every printed decimal place",
        "Never invent",
        "EDIT_ARTIFACT",
        "FORMATTING_VARIATION",
        "Never approve payment",
    ):
        assert phrase in PROMPT_V2
    # No dataset labels, sample names or synthetic provider names in the instructions.
    for leak in ("Test Kite", "Mock", "Demo", "synthetic", "f0", "modified", "clean"):
        assert leak not in PROMPT_V2
    # Schema validation is not weakened: the contract still rejects non-ASCII amounts.
    assert transaction["amount"]["anyOf"][0]["type"] == "string"


def _invoke(body: dict[str, Any], extraction: Any = EXTRACTION_V2) -> tuple[Any, Any, Any]:
    local = Local(httpx2.Response(200, json=body))
    stats = ValidationDiagnostics()

    async def run() -> Any:
        async with gemini._configured_gemini(
            SecretStr(KEY),
            lambda: local,
            gemini.PRIMARY,
            one_shot=True,
            diagnostics=stats,
            extraction=extraction,
        ) as provider:
            try:
                return await provider.analyze(DOC)
            except ProcessingError as exc:
                return exc

    result = asyncio.run(run())
    (request,) = local.requests
    return result, stats, json.loads(request.content)


def test_v2_request_and_myanmar_response() -> None:
    result, stats, sent = _invoke(envelope(json.dumps(claims(), ensure_ascii=False)))
    assert sent["systemInstruction"]["parts"] == [{"text": PROMPT_V2}]
    assert sent["generationConfig"]["maxOutputTokens"] == 4096
    assert sent["generationConfig"]["responseJsonSchema"] == generation_schema_v2()
    tx = result.transaction
    assert tx.provider_name == MY_PROVIDER
    assert tx.original_amount_text == "၅၀၉၀"
    assert tx.original_amount_line == "၅၀၉၀ ကျပ်"
    assert tx.original_datetime_text == "၂၀၂၅-၀၄-၁၄"
    assert str(tx.amount) == "5090"
    assert stats.analysis_validated
    assert stats.validation_stage is None


def test_v1_request_unchanged() -> None:
    body = envelope(
        '{"document_type":"OTHER_DOCUMENT","languages":["ENGLISH"],"quality":"READABLE"}'
    )
    _, _, sent = _invoke(body, EXTRACTION_V1)
    assert sent["systemInstruction"]["parts"] == [{"text": PROMPT}]
    assert sent["generationConfig"]["maxOutputTokens"] == 2048
    assert sent["generationConfig"]["responseJsonSchema"] == generation_schema()


@pytest.mark.parametrize(
    "policy",
    [
        object(),
        ExtractionPolicy("extraction-v9", PROMPT_V2, 4096),
        ExtractionPolicy("extraction-v1", PROMPT_V2, 2048),
    ],
)
def test_unknown_extraction_rejected(policy: object) -> None:
    local = Local(httpx2.Response(200, json=envelope()))

    async def run() -> None:
        async with gemini._configured_gemini(
            SecretStr(KEY),
            lambda: local,
            gemini.PRIMARY,
            one_shot=True,
            extraction=policy,  # type: ignore[arg-type]
        ):
            pytest.fail("composed with an unapproved extraction policy")

    with pytest.raises(ProcessingError):
        asyncio.run(run())
    assert local.requests == []


@pytest.mark.parametrize(
    ("transaction", "issues"),
    [
        # Plausible f04-clean failure modes. None is confirmed by the sanitized evidence.
        ({"amount": "၅၀၉၀"}, [("transaction.amount", "money_format")]),
        ({"amount": "5,090"}, [("transaction.amount", "money_format")]),
        ({"currency": "ကျပ်"}, [("transaction.currency", "string_pattern_mismatch")]),
        ({"transaction_date": "၂၀၂၅-၀၄-၁၄"}, [("transaction.transaction_date", "date_parsing")]),
        ({"provider_name": "က" * 129}, [("transaction.provider_name", "too_long")]),
        (
            {"original_amount_text": "၅၀၉၀\u2028"},
            [("transaction.original_amount_text", "string_pattern_mismatch")],
        ),
        ({MARKER: "x"}, [("transaction.<unknown>", "extra_forbidden")]),
    ],
)
def test_myanmar_rejections_are_diagnosed(
    transaction: dict[str, object], issues: list[tuple[str, str]]
) -> None:
    body = claims(**transaction)
    result, stats, _ = _invoke(envelope(json.dumps(body, ensure_ascii=False)))
    assert isinstance(result, ProcessingError)
    assert result.code is Code.INVALID_PROVIDER_OUTPUT
    assert stats.validation_stage is Stage.SCHEMA
    assert list(stats.validation_issues) == issues
    assert stats.envelope_reason is None
    rendered = repr(stats)
    for value in (MARKER, "၅၀၉၀", "ကျပ်", "5,090", "က" * 20):
        assert value not in rendered


def test_observation_and_root_rejections() -> None:
    body = claims()
    body["languages"] = ["BURMESE", "BURMESE"]
    body["observations"] = [
        {"category": "TEXT_INCONSISTENCY", "severity": "LOW", "description": "မ" * 513},
        {"category": "OTHER", "severity": "LOW", "description": "x", "indicator": "VERDICT"},
    ]
    result, stats, _ = _invoke(envelope(json.dumps(body, ensure_ascii=False)))
    assert isinstance(result, ProcessingError)
    assert ("observations[].description", "too_long") in stats.validation_issues
    assert ("observations[].indicator", "enum") in stats.validation_issues
    assert "VERDICT" not in repr(stats)


def test_issue_limit_and_paths() -> None:
    body = claims(**{f"k{n}": n for n in range(20)})
    result, stats, _ = _invoke(envelope(json.dumps(body)))
    assert isinstance(result, ProcessingError)
    assert len(stats.validation_issues) <= MAX_ISSUES
    assert all(not path.startswith("transaction.k") for path, _ in stats.validation_issues)
    assert safe_path(()) == "<root>"
    assert safe_path(("observations", 3, "page")) == "observations[].page"
    assert safe_path(("transaction", MARKER)) == "transaction.<unknown>"


def test_json_stage() -> None:
    result, stats, _ = _invoke(envelope('{"document_type": '))
    assert isinstance(result, ProcessingError)
    assert stats.validation_stage in (Stage.JSON, Stage.SCHEMA)
    assert stats.envelope_reason is None


@pytest.mark.parametrize(
    ("mutate", "reason"),
    [
        (
            lambda b: b["candidates"][0].update(finishReason="MAX_TOKENS"),
            EnvelopeReason.FINISH_NOT_STOP,
        ),
        (
            lambda b: b["candidates"][0].update(finishReason="SAFETY"),
            EnvelopeReason.FINISH_NOT_STOP,
        ),
        (
            lambda b: b.update(promptFeedback={"blockReason": "OTHER"}),
            EnvelopeReason.PROMPT_BLOCKED,
        ),
        (lambda b: b["candidates"].append(b["candidates"][0]), EnvelopeReason.CANDIDATE_COUNT),
        (
            lambda b: b["candidates"][0]["content"]["parts"].append({"text": "x"}),
            EnvelopeReason.PART_SHAPE,
        ),
        (lambda b: b["candidates"][0]["content"].update(role="user"), EnvelopeReason.CONTENT_SHAPE),
        (
            lambda b: b["candidates"][0].update(safetyRatings=[{"blocked": True}]),
            EnvelopeReason.CANDIDATE_BLOCKED,
        ),
    ],
)
def test_envelope_reasons_and_usage(mutate: Any, reason: EnvelopeReason) -> None:
    body = envelope(json.dumps(claims(), ensure_ascii=False))
    body["usageMetadata"] = {
        "promptTokenCount": 1300,
        "candidatesTokenCount": 2048,
        "totalTokenCount": 3348,
    }
    mutate(body)
    result, stats, _ = _invoke(body)
    assert isinstance(result, ProcessingError)
    assert result.code is Code.INVALID_PROVIDER_OUTPUT
    assert stats.validation_stage is Stage.ENVELOPE
    assert stats.envelope_reason is reason
    # Usage is retained for budget accounting even when the candidate is rejected.
    assert stats.total_tokens == 3348
    if reason is EnvelopeReason.FINISH_NOT_STOP:
        assert stats.finish_reason in ("MAX_TOKENS", "SAFETY")


def test_finish_label_allowlist() -> None:
    assert finish_label("MAX_TOKENS") == "MAX_TOKENS"
    assert finish_label(MARKER) == "OTHER_VALUE"
    assert finish_label(7) == "OTHER_VALUE"
    assert finish_label(None) is None


def test_mixed_language_and_lookalike_text_validate() -> None:
    body = claims(
        provider_name="Test Pebble",
        original_amount_text="3,170.00",
        original_amount_line="3,170.00 ကျပ်",
        amount="3170.00",
        transaction_reference="ဝ၀၇",  # Myanmar letter WA before a digit zero: kept as printed.
        sender_name="မောင်‌မောင်",
    )
    body["languages"] = ["BURMESE", "ENGLISH"]
    result, _, _ = _invoke(envelope(json.dumps(body, ensure_ascii=False)))
    assert set(result.languages) == {ReceiptLanguage.BURMESE, ReceiptLanguage.ENGLISH}
    assert result.transaction.transaction_reference == "ဝ၀၇"
    assert result.transaction.sender_name == "မောင်‌မောင်"
    assert str(result.transaction.amount) == "3170.00"


def test_parse_sink_never_changes_outcome() -> None:
    seen: list[tuple[Stage, tuple[tuple[str, str], ...]]] = []
    text = json.dumps(claims(amount="၅၀၉၀"), ensure_ascii=False)
    with pytest.raises(ProcessingError) as caught:
        parse_provider_response(text, lambda stage, found: seen.append((stage, found)))
    assert caught.value.code is Code.INVALID_PROVIDER_OUTPUT
    assert seen == [(Stage.SCHEMA, (("transaction.amount", "money_format"),))]
    with pytest.raises(ProcessingError) as caught:
        parse_provider_response(text)
    assert caught.value.code is Code.INVALID_PROVIDER_OUTPUT
    big = "x" * (128 * 1024 + 1)
    with pytest.raises(ProcessingError) as caught:
        parse_provider_response(big, lambda stage, found: seen.append((stage, found)))
    assert caught.value.code is Code.PROVIDER_RESPONSE_TOO_LARGE
    assert seen[-1] == (Stage.SIZE, ())
