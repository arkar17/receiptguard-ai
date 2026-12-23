"""Provider observations have no authority to choose evidence sources."""

from uuid import uuid4

from pydantic import UUID4, Field

from .common import Contract, Description
from .enums import EvidenceSource, ObservationCategory, ObservationIndicator, ObservationSeverity


class AIObservation(Contract):
    category: ObservationCategory
    severity: ObservationSeverity
    description: Description = Field(repr=False)
    supporting_excerpt: Description | None = Field(default=None, repr=False)
    page: int | None = Field(default=None, ge=1, le=9999)
    # Extraction-v2 only. The v1 generation schema never offers this field.
    indicator: ObservationIndicator | None = None


class Evidence(Contract):
    """Only application code may assign provenance."""

    evidence_id: UUID4 = Field(default_factory=uuid4)
    source: EvidenceSource
    category: ObservationCategory
    description: Description = Field(repr=False)
    supporting_excerpt: Description | None = Field(default=None, repr=False)
    page: int | None = Field(default=None, ge=1, le=9999)
    # Structured labels for controlled presentation. Never provider prose.
    severity: ObservationSeverity | None = None
    indicator: ObservationIndicator | None = None
