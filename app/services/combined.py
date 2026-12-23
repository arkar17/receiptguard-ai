"""G5.12 orchestration: provenance on the original bytes first, then the receipt review.

The two checks are independent. The provider receives only the document that the
earlier service prepares, never the provenance result. A provider failure cannot
remove a provenance finding, and a provenance failure cannot stop the review.
The experimental classifier is not imported here.
"""

from dataclasses import dataclass
from hashlib import sha256

from app.config import AppSettings
from app.errors import ProcessingError, ProcessingErrorCode
from app.origin.provenance import C2PAInspector, ProvenanceInspector, unavailable
from app.providers.base import AIProvider
from app.schemas.analysis import AnalysisResult
from app.schemas.combined import CombinedAssessment, decide_v5
from app.schemas.enums import DocumentFormat
from app.schemas.origin import LocalFailure, ProvenanceEvidence, ProvenanceState
from app.services.assessment import POLICY_V4, ReceiptAssessmentService
from app.services.document_preparation import run_shielded
from app.services.file_inspection import ReceiptUpload, inspect_upload

# The file itself was refused. Without a verified finding the caller explains why.
_REFUSED = (
    ProcessingErrorCode.UNSUPPORTED_FILE,
    ProcessingErrorCode.PDF_UNAVAILABLE,
    ProcessingErrorCode.FILE_TOO_LARGE,
    ProcessingErrorCode.INVALID_DOCUMENT,
)


@dataclass(frozen=True, slots=True)
class OriginCheck:
    """Provenance evidence bound to the exact bytes that were inspected."""

    sha256: str
    evidence: ProvenanceEvidence


class CombinedAssessmentService:
    def __init__(
        self,
        provider: AIProvider,
        settings: AppSettings,
        inspector: ProvenanceInspector | None = None,
    ) -> None:
        self._receipts = ReceiptAssessmentService(provider, settings, POLICY_V4)
        self._settings = settings
        self._inspector = inspector if inspector is not None else C2PAInspector()

    async def inspect_origin(self, upload: ReceiptUpload) -> OriginCheck:
        """Run before any preparation. Only the container signature is read first."""
        fmt = inspect_upload(upload, self._settings).format
        return await run_shielded(self._inspect, upload.content, fmt)

    def _inspect(self, original: bytes, fmt: DocumentFormat) -> OriginCheck:
        try:
            evidence = self._inspector.inspect(original, fmt)
        except Exception:
            # Library details are discarded. The state stays visibly unavailable.
            evidence = unavailable(LocalFailure.RUNTIME_ERROR, 0.0)
        return OriginCheck(sha256(original).hexdigest(), evidence)

    async def complete(self, upload: ReceiptUpload, origin: OriginCheck) -> CombinedAssessment:
        if sha256(upload.content).hexdigest() != origin.sha256:
            raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)
        receipt: AnalysisResult | None = None
        failure: ProcessingErrorCode | None = None
        try:
            receipt = await self._receipts.assess(upload)
        except ProcessingError as error:
            verified = origin.evidence.state is ProvenanceState.VERIFIED_AI_ORIGIN
            if error.code in _REFUSED and not verified:
                raise
            failure = error.code
        return CombinedAssessment(
            original_sha256=origin.sha256,
            finding=decide_v5(receipt, origin.evidence),
            receipt=receipt,
            receipt_failure=failure,
            provenance=origin.evidence,
        )

    async def assess(self, upload: ReceiptUpload) -> CombinedAssessment:
        return await self.complete(upload, await self.inspect_origin(upload))
