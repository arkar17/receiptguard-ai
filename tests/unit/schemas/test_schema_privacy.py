import json

import pytest
from app.schemas.analysis import AnalysisResult
from app.schemas.document import ReceiptDocument
from app.schemas.enums import (
    AssessmentStatus,
    DocumentFormat,
    DocumentQuality,
    DocumentType,
    EvidenceSource,
    ObservationCategory,
    ObservationSeverity,
    ReceiptLanguage,
)
from app.schemas.observation import AIObservation, Evidence
from app.schemas.provider import ProviderAnalysis
from app.schemas.transaction import ExtractedTransaction
from pydantic import ValidationError

MARK = "SYNTHETIC_CANARY_မြ"


def test_binary_exclusion_and_metadata_allowlist() -> None:
    doc = ReceiptDocument(content=MARK.encode(), format=DocumentFormat.PNG)
    assert "SYNTHETIC" not in repr(doc) + str(doc)
    assert "content" not in doc.model_dump()
    assert "content" not in json.loads(doc.model_dump_json())
    assert json.loads(doc.metadata().model_dump_json()) == {
        "format": "PNG",
        "document_id": str(doc.document_id),
        "size_bytes": len(MARK.encode()),
    }


def test_sensitive_business_serialization_only() -> None:
    tx = ExtractedTransaction(
        sender_name=MARK, transaction_reference=MARK, original_amount_text=MARK
    )
    obs = AIObservation(
        category=ObservationCategory.OTHER,
        severity=ObservationSeverity.LOW,
        description=MARK,
        supporting_excerpt=MARK,
    )
    provider = ProviderAnalysis(
        document_type=DocumentType.PAYMENT_RECEIPT,
        quality=DocumentQuality.READABLE,
        languages=(ReceiptLanguage.BURMESE,),
        transaction=tx,
        observations=(obs,),
        limitations=(MARK,),
    )
    evidence = Evidence(
        source=EvidenceSource.AI_VISUAL_OBSERVATION,
        category=obs.category,
        description=MARK,
        supporting_excerpt=MARK,
    )
    doc = ReceiptDocument(content=b"x", format=DocumentFormat.PNG)
    result = AnalysisResult(
        document_id=doc.document_id,
        status=AssessmentStatus.INCONCLUSIVE,
        transaction=tx,
        evidence=(evidence,),
        limitations=(MARK,),
    )
    for record in (tx, obs, provider, evidence, result):
        assert MARK not in repr(record) + str(record)
        assert MARK in record.model_dump_json()


def test_raw_errors_are_sensitive() -> None:
    with pytest.raises(ValidationError) as caught:
        ExtractedTransaction.model_validate({MARK: "SYNTHETIC_VALUE"})
    assert MARK in str(caught.value)
    assert "SYNTHETIC_VALUE" in caught.value.json()
