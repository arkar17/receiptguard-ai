"""Offline orchestration and application-owned policy for static receipt images.

Four decision policies are available. G4.0-v1 is the historical baseline policy and
stays the default so earlier compositions and reports remain reproducible. G5.4-v2
separates suspicious evidence from missing information and harmless formatting
notes using the extraction-v2 observation indicators and a deterministic amount
check. G5.6-v3 adds evidence-sufficiency gates (see _decision_v3). No policy reads
file names, dataset labels or provider names. G5.9-R4 compares the date with its
printed text for G5.6-v3 and later. That check can withhold a normalized date but never
changes a G5.6-v3 decision. G5.10-v4 is G5.6-v3 plus one gate: an ambiguous, invalid
or conflicting date cannot support "no indicators observed".
"""

from asyncio import Semaphore
from uuid import UUID

from app.config import AppSettings
from app.errors import ProcessingError, ProcessingErrorCode
from app.providers.base import AIProvider
from app.schemas.analysis import AnalysisResult
from app.schemas.document import ReceiptDocument
from app.schemas.enums import (
    AmountCheck,
    AssessmentStatus,
    DateCheck,
    DecisionReason,
    DocumentQuality,
    DocumentType,
    EvidenceSource,
    LocalQuality,
    ObservationCategory,
    ObservationIndicator,
    ObservationSeverity,
)
from app.schemas.observation import AIObservation, Evidence
from app.schemas.provider import ProviderAnalysis
from app.services.amount_text import check_amount
from app.services.document_preparation import prepare_async, run_shielded
from app.services.file_inspection import ReceiptUpload
from app.services.image_inspection import ImageInspection
from app.services.local_quality import QualityScreen, screen_image
from app.services.provider_invocation import ProviderInvocationService
from app.services.receipt_date import (
    DATE_RULES,
    NO_CONVENTIONS,
    Conventions,
    check_date,
    withhold_uncertain,
)

POLICY_VERSION = "G4.0-v1"
POLICY_V2 = "G5.4-v2"
POLICY_V3 = "G5.6-v3"
POLICY_V4 = "G5.10-v4"
POLICIES = (POLICY_VERSION, POLICY_V2, POLICY_V3, POLICY_V4)
_SCREENED = (POLICY_V3, POLICY_V4)
_UNCERTAIN_DATE = (DateCheck.AMBIGUOUS, DateCheck.CONFLICT, DateCheck.INVALID)
_USABLE_AMOUNT = (
    AmountCheck.CONSISTENT,
    AmountCheck.CURRENCY_BOUNDARY,
    AmountCheck.SCALE_DIFFERENCE,
)
_INCONSISTENCIES = (
    ObservationCategory.VISUAL_INCONSISTENCY,
    ObservationCategory.TEXT_INCONSISTENCY,
)
_STRONG = (ObservationSeverity.MEDIUM, ObservationSeverity.HIGH)
_SUSPICIOUS_KINDS = (ObservationIndicator.EDIT_ARTIFACT, ObservationIndicator.CONTENT_CONFLICT)
_REMINDER = "Image analysis cannot establish authenticity or settlement. Verify independently."
_TEXT = {
    DecisionReason.NOT_A_RECEIPT: "Provider did not identify a payment receipt.",
    DecisionReason.NOT_FULLY_READABLE: "Provider did not report a fully readable document.",
    DecisionReason.REQUIRED_FIELDS_MISSING: (
        "Amount, currency and transaction reference are required for review."
    ),
    DecisionReason.PROVIDER_LIMITATIONS: "Reported limitations prevent a reliable assessment.",
    DecisionReason.OBSERVATIONS_OMITTED: "Provider omitted the observation list.",
    DecisionReason.PAGE_CONFLICT: "Reported page conflicts with the single image.",
    DecisionReason.UNCLASSIFIED_CONCERN: (
        "Quality, completeness or unclassified concerns require review."
    ),
    DecisionReason.SUSPICIOUS_INDICATOR: "Reported inconsistency warrants human review.",
    DecisionReason.WEAK_INDICATOR: "Reported inconsistencies are too weak for a suspicion finding.",
    DecisionReason.SEVERITY_CONFLICT: "A benign observation carries a conflicting severity.",
    DecisionReason.EXTRACTION_CONFLICT: "Extracted amount fields disagree with each other.",
    DecisionReason.NO_OBSERVATIONS: "Provider explicitly reported no observations.",
    DecisionReason.LOCAL_QUALITY_INSUFFICIENT: (
        "Local image quality is insufficient to rely on the absence of indicators."
    ),
    DecisionReason.MATERIAL_FIELDS_MISSING: (
        "Provider, date or a checkable amount is missing, so absence of indicators is unreliable."
    ),
    DecisionReason.DATE_UNCERTAIN: (
        "The transaction date is ambiguous, invalid or conflicts with its printed text, so "
        "absence of indicators is unreliable. Not evidence of editing."
    ),
    DecisionReason.BENIGN_NOTES_ONLY: (
        "Only harmless formatting or completeness notes were reported."
    ),
}

type Decision = tuple[AssessmentStatus, DecisionReason]


def _decision(claims: ProviderAnalysis) -> Decision:
    """G4.0-v1: ordered rules over validated structured fields only. Frozen."""
    abstain = AssessmentStatus.INCONCLUSIVE
    if claims.document_type is not DocumentType.PAYMENT_RECEIPT:
        return abstain, DecisionReason.NOT_A_RECEIPT
    if claims.quality is not DocumentQuality.READABLE:
        return abstain, DecisionReason.NOT_FULLY_READABLE
    tx = claims.transaction
    if tx is None or tx.amount is None or tx.currency is None or tx.transaction_reference is None:
        return abstain, DecisionReason.REQUIRED_FIELDS_MISSING
    if claims.limitations:
        return abstain, DecisionReason.PROVIDER_LIMITATIONS
    if "observations" not in claims.model_fields_set:
        return abstain, DecisionReason.OBSERVATIONS_OMITTED
    if any(o.page not in (None, 1) for o in claims.observations):
        return abstain, DecisionReason.PAGE_CONFLICT
    if any(o.category not in _INCONSISTENCIES for o in claims.observations):
        return abstain, DecisionReason.UNCLASSIFIED_CONCERN
    if any(o.severity in _STRONG for o in claims.observations):
        return AssessmentStatus.SUSPICIOUS, DecisionReason.SUSPICIOUS_INDICATOR
    if claims.observations:
        return abstain, DecisionReason.WEAK_INDICATOR
    return AssessmentStatus.NO_OBVIOUS_ANOMALIES, DecisionReason.NO_OBSERVATIONS


def _suspicious_kind(o: AIObservation) -> bool:
    """Edit or conflict evidence. Untyped v1-style inconsistencies keep v1 meaning."""
    return o.category in _INCONSISTENCIES and (
        o.indicator is None or o.indicator in _SUSPICIOUS_KINDS
    )


def _blocking(o: AIObservation) -> DecisionReason | None:
    """Classify one non-decisive observation. None means a harmless note."""
    if _suspicious_kind(o):
        return DecisionReason.WEAK_INDICATOR
    if o.indicator is None or o.indicator in _SUSPICIOUS_KINDS:
        # Untyped quality or completeness concern, or contradictory typing.
        return DecisionReason.UNCLASSIFIED_CONCERN
    if o.severity in _STRONG:
        return DecisionReason.SEVERITY_CONFLICT
    if o.indicator is ObservationIndicator.IMAGE_QUALITY and (
        o.severity is not ObservationSeverity.INFORMATIONAL
    ):
        return DecisionReason.NOT_FULLY_READABLE
    return None


_PRIORITY = (
    DecisionReason.UNCLASSIFIED_CONCERN,
    DecisionReason.SEVERITY_CONFLICT,
    DecisionReason.NOT_FULLY_READABLE,
    DecisionReason.WEAK_INDICATOR,
)


def _decision_v2(claims: ProviderAnalysis, amount: AmountCheck) -> Decision:
    """G5.4-v2: suspicious evidence first, then completeness, then harmless notes."""
    abstain = AssessmentStatus.INCONCLUSIVE
    if claims.document_type is not DocumentType.PAYMENT_RECEIPT:
        return abstain, DecisionReason.NOT_A_RECEIPT
    if "observations" not in claims.model_fields_set:
        return abstain, DecisionReason.OBSERVATIONS_OMITTED
    if any(o.page not in (None, 1) for o in claims.observations):
        return abstain, DecisionReason.PAGE_CONFLICT
    # A clear edit or contradiction is reviewable even when other details are missing,
    # but never on an image the provider could not read.
    if claims.quality in (DocumentQuality.READABLE, DocumentQuality.PARTIALLY_READABLE) and any(
        _suspicious_kind(o) and o.severity in _STRONG for o in claims.observations
    ):
        return AssessmentStatus.SUSPICIOUS, DecisionReason.SUSPICIOUS_INDICATOR
    if claims.quality is not DocumentQuality.READABLE:
        return abstain, DecisionReason.NOT_FULLY_READABLE
    tx = claims.transaction
    if tx is None or tx.amount is None or tx.currency is None or tx.transaction_reference is None:
        return abstain, DecisionReason.REQUIRED_FIELDS_MISSING
    if claims.limitations:
        return abstain, DecisionReason.PROVIDER_LIMITATIONS
    blocking = {_blocking(o) for o in claims.observations} - {None}
    for reason in _PRIORITY:
        if reason in blocking:
            return abstain, reason
    if amount in (AmountCheck.VALUE_CONFLICT, AmountCheck.LINE_CONFLICT):
        return abstain, DecisionReason.EXTRACTION_CONFLICT
    if claims.observations:
        return AssessmentStatus.NO_OBVIOUS_ANOMALIES, DecisionReason.BENIGN_NOTES_ONLY
    return AssessmentStatus.NO_OBVIOUS_ANOMALIES, DecisionReason.NO_OBSERVATIONS


def _decision_v3(claims: ProviderAnalysis, amount: AmountCheck, local: LocalQuality) -> Decision:
    """G5.6-v3: v2, plus evidence-sufficiency gates before "no indicators observed".

    The absence of AI observations is weak evidence. It counts only when the image
    passed the local quality screen and the material details were extracted and
    are checkable. Every gate can only abstain; none can create suspicion.
    """
    status, code = _decision_v2(claims, amount)
    if status is not AssessmentStatus.NO_OBVIOUS_ANOMALIES:
        return status, code
    abstain = AssessmentStatus.INCONCLUSIVE
    if local is not LocalQuality.ADEQUATE:
        return abstain, DecisionReason.LOCAL_QUALITY_INSUFFICIENT
    tx = claims.transaction
    if (
        tx is None
        or tx.provider_name is None
        or (tx.transaction_date is None and tx.original_datetime_text is None)
        or amount not in _USABLE_AMOUNT
    ):
        return abstain, DecisionReason.MATERIAL_FIELDS_MISSING
    return status, code


def _decision_v4(
    claims: ProviderAnalysis, amount: AmountCheck, local: LocalQuality, dated: DateCheck
) -> Decision:
    """G5.10-v4: v3, then abstain rather than reassure on an uncertain date (E-05)."""
    status, code = _decision_v3(claims, amount, local)
    if status is AssessmentStatus.NO_OBVIOUS_ANOMALIES and dated in _UNCERTAIN_DATE:
        return AssessmentStatus.INCONCLUSIVE, DecisionReason.DATE_UNCERTAIN
    return status, code


def _assess(
    document_id: UUID,
    image: ImageInspection,
    claims: ProviderAnalysis,
    policy: str = POLICY_VERSION,
    screen: QualityScreen | None = None,
    conventions: Conventions = NO_CONVENTIONS,
) -> AnalysisResult:
    amount = check_amount(claims.transaction) if policy != POLICY_VERSION else None
    local = None
    transaction, dated = claims.transaction, None
    if policy in _SCREENED:
        dated = check_date(transaction, conventions)
        transaction = withhold_uncertain(transaction, dated)
        local = (screen or QualityScreen(LocalQuality.NOT_ASSESSED)).quality
    if amount is None:
        status, code = _decision(claims)
    elif local is None:
        status, code = _decision_v2(claims, amount)
    elif policy == POLICY_V4 and dated is not None:
        status, code = _decision_v4(claims, amount, local, dated)
    else:
        status, code = _decision_v3(claims, amount, local)
    reason = _TEXT[code]
    evidence = [
        Evidence(
            source=EvidenceSource.LOCAL_FILE_METADATA,
            category=ObservationCategory.OTHER,
            description=f"Decoded {image.format.value} image, {image.width} x {image.height}.",
        ),
        Evidence(
            source=EvidenceSource.AI_EXTRACTED_CONTENT,
            category=ObservationCategory.DOCUMENT_QUALITY,
            description=(
                f"Provider reported {claims.document_type.value}, quality {claims.quality.value}. "
                "Any transaction fields are unverified provider extractions."
            ),
        ),
    ]
    for observation in claims.observations:
        source = (
            EvidenceSource.AI_EXTRACTED_CONTENT
            if observation.category
            in (ObservationCategory.TEXT_INCONSISTENCY, ObservationCategory.MISSING_INFORMATION)
            else EvidenceSource.AI_VISUAL_OBSERVATION
        )
        evidence.append(
            Evidence(
                source=source,
                category=observation.category,
                description=(
                    f"Provider reported {observation.category.value} "
                    f"with severity {observation.severity.value}."
                ),
                page=1 if observation.page == 1 else None,
                severity=observation.severity,
                indicator=observation.indicator,
            )
        )
    if amount is not None and amount is not AmountCheck.NOT_CHECKED:
        conflict = amount in (AmountCheck.VALUE_CONFLICT, AmountCheck.LINE_CONFLICT)
        evidence.append(
            Evidence(
                source=EvidenceSource.DETERMINISTIC_RULE,
                category=(
                    ObservationCategory.TEXT_INCONSISTENCY
                    if conflict
                    else ObservationCategory.OTHER
                ),
                description=f"Amount text check {amount.value}. Not evidence of editing.",
            )
        )
    if dated is not None and dated is not DateCheck.NOT_CHECKED:
        evidence.append(
            Evidence(
                source=EvidenceSource.DETERMINISTIC_RULE,
                category=(
                    ObservationCategory.TEXT_INCONSISTENCY
                    if dated in (DateCheck.CONFLICT, DateCheck.INVALID)
                    else ObservationCategory.OTHER
                ),
                description=f"{DATE_RULES} {dated.value}. Not evidence of editing.",
            )
        )
    if local is not None:
        counts = f" ({screen.soft_tiles} of {screen.busy_tiles} text tiles soft)" if screen else ""
        evidence.append(
            Evidence(
                source=EvidenceSource.DETERMINISTIC_RULE,
                category=ObservationCategory.DOCUMENT_QUALITY,
                description=(
                    f"Local image quality screen {local.value}{counts}. "
                    "Not evidence of editing or AI generation."
                ),
            )
        )
    evidence.append(
        Evidence(
            source=EvidenceSource.DETERMINISTIC_RULE,
            category=ObservationCategory.OTHER,
            description=f"{policy} — {reason}",
        )
    )
    limitations = [_REMINDER]
    if status is AssessmentStatus.INCONCLUSIVE:
        limitations.append(reason)
    if claims.limitations:
        limitations.append(
            f"Provider reported {len(claims.limitations)} limitations. Details withheld."
        )
    return AnalysisResult(
        document_id=document_id,
        status=status,
        transaction=transaction,
        languages=claims.languages,
        evidence=tuple(evidence),
        limitations=tuple(limitations),
        policy=policy,
        reason=code,
        amount_check=amount,
        local_quality=local,
        date_check=dated,
    )


class ReceiptAssessmentService:
    """Share one instance per event loop. No default provider or live composition."""

    def __init__(
        self,
        provider: AIProvider,
        settings: AppSettings,
        policy: str = POLICY_VERSION,
        *,
        date_conventions: Conventions = NO_CONVENTIONS,
    ) -> None:
        if policy not in POLICIES:
            raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)
        self._invocation = ProviderInvocationService(provider)
        self._settings = settings
        self._slots = Semaphore(settings.max_concurrent_analyses)
        self._policy = policy
        self._conventions = dict(date_conventions)

    @property
    def policy(self) -> str:
        return self._policy

    async def assess(self, upload: ReceiptUpload) -> AnalysisResult:
        async with self._slots:
            prepared = await prepare_async(upload, self._settings)
            document = ReceiptDocument(format=prepared.image.format, content=prepared.content)
            screen = None
            if self._policy in _SCREENED:
                # Local work happens before the provider call and never sends data anywhere.
                screen = await run_shielded(screen_image, prepared.content, prepared.image.format)
            claims = await self._invocation.analyze(document)
            return _assess(
                document.document_id,
                prepared.image,
                claims,
                self._policy,
                screen,
                self._conventions,
            )
