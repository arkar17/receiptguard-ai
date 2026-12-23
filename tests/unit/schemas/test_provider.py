import json

import pytest
from app.schemas.provider import ProviderAnalysis
from pydantic import ValidationError

BASE: dict[str, object] = {
    "document_type": "PAYMENT_RECEIPT",
    "quality": "READABLE",
    "languages": ["ENGLISH"],
}


@pytest.mark.parametrize(
    ("languages", "name"),
    [
        (["ENGLISH"], "Test A"),
        (["BURMESE"], "မောင်မောင်"),
        (["BURMESE", "ENGLISH"], "မမ Test"),
    ],
)
def test_receipt_round_trip(languages: list[str], name: str) -> None:
    data = BASE | {
        "languages": languages,
        "transaction": {"sender_name": name, "amount": "100.0100"},
    }
    result = ProviderAnalysis.model_validate_json(json.dumps(data))
    assert result.transaction
    assert result.transaction.currency is None
    wire = result.model_dump_json(exclude_unset=True)
    assert json.loads(wire) == data
    assert ProviderAnalysis.model_validate_json(wire) == result


@pytest.mark.parametrize("kind", ["PAYMENT_RECEIPT", "UNKNOWN", "OTHER_DOCUMENT"])
def test_no_invented_transaction(kind: str) -> None:
    data = {"document_type": kind, "languages": ["UNKNOWN"], "quality": "UNREADABLE"}
    assert ProviderAnalysis.model_validate_json(json.dumps(data)).transaction is None


@pytest.mark.parametrize(
    "change",
    [
        {"languages": []},
        {"languages": ["UNKNOWN", "ENGLISH"]},
        {"languages": ["OTHER", "OTHER"]},
        {"languages": ["BURMESE", "ENGLISH", "UNKNOWN", "OTHER"]},
        {"languages": ["MIXED"]},
        {"quality": "PERFECT"},
        {"document_type": "SUSPICIOUS"},
        {"document_type": "UNKNOWN", "transaction": {}},
        {"document_type": "OTHER_DOCUMENT", "transaction": {"amount": "1"}},
        {"transaction": {"amount": "1.1234567"}},
        {"limitations": ["x"] * 13},
        {"limitations": ["x" * 513]},
        {"observations": [{"category": "OTHER", "severity": "HIGH", "description": "x"}] * 33},
    ],
)
def test_inconsistent_or_unbounded(change: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        ProviderAnalysis.model_validate_json(json.dumps(BASE | change))


@pytest.mark.parametrize(
    "attack",
    [
        {"payment_verified": True},
        {"payment_approved": True},
        {"authenticity_verified": True},
        {"fraud_confirmed": True},
        {"assessment_status": "SUSPICIOUS"},
        {"status": "INCONCLUSIVE"},
        {"confidence": 98},
        {"local_metadata": {"size_bytes": 7}},
        {"deterministic_rule_results": []},
        {"evidence": [{"source": "LOCAL_FILE_METADATA"}]},
        {"transaction": {"payment_verified": True}},
        {
            "observations": [
                {
                    "category": "OTHER",
                    "severity": "HIGH",
                    "description": "x",
                    "source": "DETERMINISTIC_RULE",
                }
            ]
        },
    ],
)
def test_forbidden_authority(attack: dict[str, object]) -> None:
    with pytest.raises(ValidationError) as caught:
        ProviderAnalysis.model_validate_json(json.dumps(BASE | attack))
    assert [e["type"] for e in caught.value.errors()] == ["extra_forbidden"]


def test_schema_is_closed_and_provider_only() -> None:
    schema = ProviderAnalysis.model_json_schema()
    assert set(schema["required"]) == {"document_type", "languages", "quality"}
    assert schema["additionalProperties"] is False
    definitions = schema["$defs"]
    assert set(definitions) == {
        "DocumentType",
        "ReceiptLanguage",
        "DocumentQuality",
        "ExtractedTransaction",
        "AIObservation",
        "ObservationCategory",
        "ObservationSeverity",
        "ObservationIndicator",
    }
    for name in ("ExtractedTransaction", "AIObservation"):
        assert definitions[name]["additionalProperties"] is False
    assert (
        definitions["ExtractedTransaction"]["properties"]["amount"]["anyOf"][0]["type"] == "string"
    )


def test_python_requires_typed_enums_and_tuples() -> None:
    with pytest.raises(ValidationError) as caught:
        ProviderAnalysis.model_validate(BASE)
    assert {e["loc"] for e in caught.value.errors()} == {
        ("document_type",),
        ("languages",),
        ("quality",),
    }
