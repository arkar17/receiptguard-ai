"""Independent evidence categories. No field combines them and none is a verdict."""

from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from .common import Contract, Limitations, Text
from .enums import AmountCheck, AssessmentStatus, DateCheck, ReceiptLanguage
from .observation import Evidence
from .transaction import ExtractedTransaction


class ProvenanceState(StrEnum):
    VERIFIED_AI_ORIGIN = "VERIFIED_AI_ORIGIN"
    VERIFIED_PROVENANCE_OTHER = "VERIFIED_PROVENANCE_OTHER"
    UNTRUSTED_PROVENANCE = "UNTRUSTED_PROVENANCE"
    INVALID_PROVENANCE = "INVALID_PROVENANCE"
    NO_PROVENANCE = "NO_PROVENANCE"
    CHECK_UNAVAILABLE = "CHECK_UNAVAILABLE"


class AIScope(StrEnum):
    """What the signed statement covers."""

    FULLY_GENERATED = "FULLY_GENERATED"
    AI_EDITED = "AI_EDITED"


class LocalFailure(StrEnum):
    """Sanitized diagnostics. No paths, library messages or image content."""

    ARTIFACT_MISSING = "ARTIFACT_MISSING"
    ARTIFACT_MISMATCH = "ARTIFACT_MISMATCH"
    RUNTIME_MISSING = "RUNTIME_MISSING"
    ISOLATION_UNAVAILABLE = "ISOLATION_UNAVAILABLE"
    TIMEOUT = "TIMEOUT"
    OUTPUT_LIMIT = "OUTPUT_LIMIT"
    MALFORMED_OUTPUT = "MALFORMED_OUTPUT"
    PROCESS_FAILED = "PROCESS_FAILED"
    IMAGE_REJECTED = "IMAGE_REJECTED"
    RUNTIME_ERROR = "RUNTIME_ERROR"
    INVALID_MODEL_OUTPUT = "INVALID_MODEL_OUTPUT"
    REMOTE_MANIFEST_NOT_FETCHED = "REMOTE_MANIFEST_NOT_FETCHED"
    INCONSISTENT_RESULT = "INCONSISTENT_RESULT"


class ExperimentalSignal(StrEnum):
    """Position against the publisher's threshold, which is not validated for receipts."""

    AT_OR_ABOVE_PUBLISHER_THRESHOLD = "AT_OR_ABOVE_PUBLISHER_THRESHOLD"
    BELOW_PUBLISHER_THRESHOLD = "BELOW_PUBLISHER_THRESHOLD"
    NOT_ASSESSED = "NOT_ASSESSED"


Milliseconds = Annotated[float, Field(ge=0, allow_inf_nan=False)]
Score = Annotated[float, Field(allow_inf_nan=False)]


class ProvenanceEvidence(Contract):
    """Category D. Only a verified state says anything about origin."""

    state: ProvenanceState
    verifier: Text
    scope: AIScope | None = None
    signer: Annotated[Text, Field(max_length=128)] | None = None
    failure: LocalFailure | None = None
    duration_ms: Milliseconds
    limitations: Limitations

    @model_validator(mode="after")
    def consistent(self) -> Self:
        states = ProvenanceState
        if (self.scope is not None) != (self.state is states.VERIFIED_AI_ORIGIN):
            raise ValueError("scope needs a verified AI origin")
        if (self.failure is not None) != (self.state is states.CHECK_UNAVAILABLE):
            raise ValueError("failure needs an unavailable check")
        verified = (states.VERIFIED_AI_ORIGIN, states.VERIFIED_PROVENANCE_OTHER)
        if self.signer is not None and self.state not in verified:
            raise ValueError("signer needs verified provenance")
        return self


class ClassifierEvidence(Contract):
    """Category C. The raw score is an uncalibrated logit, never a probability."""

    model: Text
    revision: Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]
    available: bool
    raw_score: Score | None = None
    score_orientation: Literal["HIGHER_IS_MORE_AI_LIKE"] = "HIGHER_IS_MORE_AI_LIKE"
    publisher_threshold: Score
    signal: ExperimentalSignal
    experimental: Literal[True] = True
    failure: LocalFailure | None = None
    inference_ms: Milliseconds | None = None
    duration_ms: Milliseconds
    limitations: Limitations

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.available:
            if self.raw_score is None or self.inference_ms is None or self.failure is not None:
                raise ValueError("incomplete result")
            expected = (
                ExperimentalSignal.AT_OR_ABOVE_PUBLISHER_THRESHOLD
                if self.raw_score >= self.publisher_threshold
                else ExperimentalSignal.BELOW_PUBLISHER_THRESHOLD
            )
        else:
            if self.raw_score is not None or self.inference_ms is not None or not self.failure:
                raise ValueError("unavailable result carries a score")
            expected = ExperimentalSignal.NOT_ASSESSED
        if self.signal is not expected:
            raise ValueError("signal does not match score")
        return self


class ExtractionEvidence(Contract):
    """Category A. Values read by the extraction provider."""

    transaction: ExtractedTransaction | None = Field(default=None, repr=False)
    languages: tuple[ReceiptLanguage, ...] = Field(default=(), max_length=3)
    amount_check: AmountCheck | None = None
    date_check: DateCheck | None = None


class VisualEvidence(Contract):
    """Category B. The existing policy result, copied without change."""

    status: AssessmentStatus
    policy: str | None = Field(default=None, max_length=32)
    observations: tuple[Evidence, ...] = Field(default=(), max_length=64, repr=False)


class PaymentEvidence(Contract):
    """Category E. No image check can fill this in."""

    status: Literal["NOT_PERFORMED"] = "NOT_PERFORMED"
    independent_verification_required: Literal[True] = True


class IndependentEvidence(Contract):
    extraction: ExtractionEvidence
    visual: VisualEvidence
    classifier: ClassifierEvidence
    provenance: ProvenanceEvidence
    payment: PaymentEvidence = PaymentEvidence()
