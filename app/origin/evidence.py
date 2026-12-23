"""Place independent results side by side without combining them."""

from app.schemas.analysis import AnalysisResult
from app.schemas.origin import (
    ClassifierEvidence,
    ExtractionEvidence,
    IndependentEvidence,
    ProvenanceEvidence,
    VisualEvidence,
)


def collect(
    result: AnalysisResult, classifier: ClassifierEvidence, provenance: ProvenanceEvidence
) -> IndependentEvidence:
    """The existing assessment is copied as it stands. Nothing here can change it."""
    return IndependentEvidence(
        extraction=ExtractionEvidence(
            transaction=result.transaction,
            languages=result.languages,
            amount_check=result.amount_check,
            date_check=result.date_check,
        ),
        visual=VisualEvidence(
            status=result.status, policy=result.policy, observations=result.evidence
        ),
        classifier=classifier,
        provenance=provenance,
    )
