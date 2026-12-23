from enum import StrEnum

import pytest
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


@pytest.mark.parametrize(
    ("kind", "values"),
    [
        (DocumentFormat, "PNG JPEG PDF"),
        (DocumentType, "PAYMENT_RECEIPT OTHER_DOCUMENT UNKNOWN"),
        (ReceiptLanguage, "BURMESE ENGLISH OTHER UNKNOWN"),
        (AssessmentStatus, "NO_OBVIOUS_ANOMALIES SUSPICIOUS INCONCLUSIVE"),
        (ObservationSeverity, "INFORMATIONAL LOW MEDIUM HIGH"),
        (
            EvidenceSource,
            "AI_VISUAL_OBSERVATION AI_EXTRACTED_CONTENT LOCAL_FILE_METADATA DETERMINISTIC_RULE",
        ),
        (
            ObservationCategory,
            "VISUAL_INCONSISTENCY TEXT_INCONSISTENCY MISSING_INFORMATION "
            "UNREADABLE_INFORMATION DOCUMENT_QUALITY OTHER",
        ),
        (DocumentQuality, "READABLE PARTIALLY_READABLE UNREADABLE UNKNOWN"),
    ],
)
def test_wire_vocabulary(kind: type[StrEnum], values: str) -> None:
    assert {member.value for member in kind} == set(values.split())
    with pytest.raises(ValueError, match="not a valid"):
        kind("VERIFIED")


def test_no_extension_or_status_alias() -> None:
    with pytest.raises(ValueError, match="not a valid"):
        DocumentFormat("JPG")
    with pytest.raises(ValueError, match="not a valid"):
        AssessmentStatus(DocumentType.PAYMENT_RECEIPT)
