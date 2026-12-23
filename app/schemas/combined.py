"""G5.12 combined assessment. Six evidence dimensions and one headline finding.

There is no classifier score, no authenticity value and no way to mark a payment
as verified.
"""

from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from app.errors import ProcessingErrorCode

from .analysis import AnalysisResult
from .common import Contract
from .enums import AssessmentStatus, DecisionReason
from .origin import (
    AIScope,
    ExtractionEvidence,
    PaymentEvidence,
    ProvenanceEvidence,
    ProvenanceState,
    VisualEvidence,
)

POLICY_V5: Literal["G5.12-v5"] = "G5.12-v5"


class Finding(StrEnum):
    AI_GENERATED_IMAGE = "AI_GENERATED_IMAGE"
    SUSPICIOUS_RECEIPT = "SUSPICIOUS_RECEIPT"
    AI_INVOLVEMENT = "AI_INVOLVEMENT"
    INCONCLUSIVE = "INCONCLUSIVE"
    NO_VISIBLE_IRREGULARITIES = "NO_VISIBLE_IRREGULARITIES"
    ANALYSIS_UNAVAILABLE = "ANALYSIS_UNAVAILABLE"


class ImageOrigin(StrEnum):
    AI_GENERATED = "AI_GENERATED"
    AI_EDITED = "AI_EDITED"
    CREDENTIAL_WITHOUT_AI_STATEMENT = "CREDENTIAL_WITHOUT_AI_STATEMENT"
    UNKNOWN = "UNKNOWN"
    CHECK_UNAVAILABLE = "CHECK_UNAVAILABLE"


class Recognition(StrEnum):
    RECOGNIZED = "RECOGNIZED"
    NOT_RECOGNIZED = "NOT_RECOGNIZED"
    UNAVAILABLE = "UNAVAILABLE"


def image_origin(evidence: ProvenanceEvidence) -> ImageOrigin:
    """Untrusted, invalid and missing credentials all leave the origin unknown."""
    if evidence.state is ProvenanceState.VERIFIED_AI_ORIGIN:
        if evidence.scope is AIScope.FULLY_GENERATED:
            return ImageOrigin.AI_GENERATED
        return ImageOrigin.AI_EDITED
    if evidence.state is ProvenanceState.VERIFIED_PROVENANCE_OTHER:
        return ImageOrigin.CREDENTIAL_WITHOUT_AI_STATEMENT
    if evidence.state is ProvenanceState.CHECK_UNAVAILABLE:
        return ImageOrigin.CHECK_UNAVAILABLE
    return ImageOrigin.UNKNOWN


def decide_v5(receipt: AnalysisResult | None, provenance: ProvenanceEvidence) -> Finding:
    """G5.12-v5: ordered rules. Provenance can add a finding but never reassure."""
    origin = image_origin(provenance)
    if origin is ImageOrigin.AI_GENERATED:
        return Finding.AI_GENERATED_IMAGE
    if receipt is not None and receipt.status is AssessmentStatus.SUSPICIOUS:
        return Finding.SUSPICIOUS_RECEIPT
    if origin is ImageOrigin.AI_EDITED:
        return Finding.AI_INVOLVEMENT
    if receipt is None:
        return Finding.ANALYSIS_UNAVAILABLE
    if receipt.status is AssessmentStatus.INCONCLUSIVE:
        return Finding.INCONCLUSIVE
    return Finding.NO_VISIBLE_IRREGULARITIES


class CombinedAssessment(Contract):
    policy: Literal["G5.12-v5"] = POLICY_V5
    original_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    finding: Finding
    # The unchanged result of the earlier policy, or the reason there is none.
    receipt: AnalysisResult | None = Field(default=None, repr=False)
    receipt_failure: ProcessingErrorCode | None = None
    provenance: ProvenanceEvidence
    classifier: Literal["DISABLED"] = "DISABLED"
    payment: PaymentEvidence = PaymentEvidence()

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if (self.receipt is None) != (self.receipt_failure is not None):
            raise ValueError("need exactly one of receipt result and failure")
        if self.finding is not decide_v5(self.receipt, self.provenance):
            raise ValueError("finding does not follow from the evidence")
        return self

    @property
    def origin(self) -> ImageOrigin:
        return image_origin(self.provenance)

    @property
    def recognition(self) -> Recognition:
        if self.receipt is None:
            return Recognition.UNAVAILABLE
        if self.receipt.reason is DecisionReason.NOT_A_RECEIPT:
            return Recognition.NOT_RECOGNIZED
        return Recognition.RECOGNIZED

    @property
    def extraction(self) -> ExtractionEvidence | None:
        if self.receipt is None:
            return None
        return ExtractionEvidence(
            transaction=self.receipt.transaction,
            languages=self.receipt.languages,
            amount_check=self.receipt.amount_check,
            date_check=self.receipt.date_check,
        )

    @property
    def visual(self) -> VisualEvidence | None:
        if self.receipt is None:
            return None
        return VisualEvidence(
            status=self.receipt.status,
            policy=self.receipt.policy,
            observations=self.receipt.evidence,
        )
