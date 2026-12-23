import json
from uuid import uuid4

import pytest
from app.schemas.analysis import AnalysisResult
from app.schemas.enums import AssessmentStatus, EvidenceSource, ObservationCategory
from app.schemas.observation import Evidence
from pydantic import ValidationError


@pytest.mark.parametrize("status", list(AssessmentStatus))
def test_completed_result(status: AssessmentStatus) -> None:
    evidence = tuple(
        Evidence(source=s, category=ObservationCategory.OTHER, description="Synthetic")
        for s in EvidenceSource
    )
    result = AnalysisResult(document_id=uuid4(), status=status, evidence=evidence)
    wire = result.model_dump_json()
    data = json.loads(wire)
    assert data["payment_verified"] is False
    assert data["independent_verification_required"] is True
    assert data["status"] == status.value
    assert AnalysisResult.model_validate_json(wire) == result


@pytest.mark.parametrize(
    "change",
    [
        {"payment_verified": True},
        {"payment_verified": 0},
        {"payment_verified": "false"},
        {"independent_verification_required": False},
        {"independent_verification_required": 1},
        {"independent_verification_required": "true"},
        {"payment_approved": False},
        {"authenticity_probability": 0.5},
        {"status": "VERIFIED"},
        {"status": "PROCESSING_ERROR"},
        {"evidence": [{"source": "UNTRUSTED", "category": "OTHER", "description": "x"}]},
        {
            "evidence": [
                {"source": "AI_EXTRACTED_CONTENT", "category": "OTHER", "description": "x"}
            ]
            * 65
        },
    ],
)
def test_invalid_result(change: dict[str, object]) -> None:
    data = {"document_id": str(uuid4()), "status": "INCONCLUSIVE", **change}
    with pytest.raises(ValidationError):
        AnalysisResult.model_validate_json(json.dumps(data))


def test_revalidate_unchecked_copy() -> None:
    valid = AnalysisResult(document_id=uuid4(), status=AssessmentStatus.INCONCLUSIVE)
    unchecked = valid.model_copy(update={"payment_verified": True})
    with pytest.raises(ValidationError, match="payment_verified"):
        AnalysisResult.model_validate(unchecked)
