"""Completed assessment constructed by the application only."""

from typing import Literal
from uuid import uuid4

from pydantic import UUID4, Field, field_validator

from .common import Contract, Limitations
from .enums import (
    AmountCheck,
    AssessmentStatus,
    DateCheck,
    DecisionReason,
    LocalQuality,
    ReceiptLanguage,
)
from .observation import Evidence
from .transaction import ExtractedTransaction


class AnalysisResult(Contract):
    analysis_id: UUID4 = Field(default_factory=uuid4)
    document_id: UUID4
    status: AssessmentStatus
    languages: tuple[ReceiptLanguage, ...] = Field(default=(), max_length=3)
    transaction: ExtractedTransaction | None = Field(default=None, repr=False)
    evidence: tuple[Evidence, ...] = Field(default=(), max_length=64, repr=False)
    limitations: Limitations = Field(default=(), repr=False)
    policy: str | None = Field(default=None, max_length=32, pattern=r"^[A-Za-z0-9.-]+$")
    reason: DecisionReason | None = None
    amount_check: AmountCheck | None = None
    local_quality: LocalQuality | None = None
    date_check: DateCheck | None = None
    payment_verified: Literal[False] = False
    independent_verification_required: Literal[True] = True

    @field_validator("payment_verified", "independent_verification_required", mode="before")
    @classmethod
    def require_boolean(cls, value: object) -> bool:
        if not isinstance(value, bool):
            raise ValueError("expected boolean")
        return value
