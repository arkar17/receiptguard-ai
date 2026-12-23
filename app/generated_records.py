"""G5.10 one-use state for one pinned fictional PNG. Earlier ledgers are never touched.

Neither the sample's origin nor its expected values appear here or anywhere in app/.
They live only in tools/g510_review.py, which runs offline after the session.
"""

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

from app.config import AppSettings
from app.errors import ProcessingError, ProcessingErrorCode
from app.gemini_kbzpay import _report
from app.kbzpay_r2 import R2Records
from app.kbzpay_records import Pin
from app.providers.gemini import PRIMARY
from app.providers.gemini_schema import EXTRACTION_V4
from app.schemas.analysis import AnalysisResult
from app.schemas.enums import DocumentFormat
from app.schemas.provider import ProviderAnalysis
from app.services.assessment import POLICY_V4
from app.services.file_inspection import ReceiptUpload
from app.services.image_inspection import inspect_image

RUN = "G5.10"
NAME = "ai-generated-01.png"
MIME = "image/png"
_PNG = b"\x89PNG\r\n\x1a\n"


@dataclass(frozen=True, repr=False)
class PNGPin(Pin):
    """The approved file, plus the digest of the same image without its caBX chunk."""

    outgoing_digest: str

    def matches(self, data: bytes) -> bool:
        return (
            len(data) == self.size
            and data.startswith(_PNG)
            and hashlib.sha256(data).hexdigest() == self.digest
        )

    def record(self) -> dict[str, object]:
        return {
            "run": RUN,
            "name": NAME,
            "mime": MIME,
            "size": self.size,
            "sha256": self.digest,
            "model_input_sha256": self.outgoing_digest,
            "model": PRIMARY,
            "extraction": EXTRACTION_V4.version,
            "policy": POLICY_V4,
            "limit": 1,
        }


APPROVED = PNGPin(
    1_077_550,
    "cdcb7883e55636c3adc1864782620b06b709a9c510b9e6159577246941a25a7e",
    "7c994ab64cbbc7520b168698e80825f9b53ea9a6331b327440f7595338f7d0c0",
)


def without_provenance(data: bytes) -> bytes:
    """Drop the C2PA (caBX) chunk from an already validated PNG. Copy all else verbatim.

    The chunk states where an image came from. Removing it keeps that label out of the
    model input. Pixels, visible markings and every other chunk are unchanged.
    """
    kept = [data[:8]]
    pos = 8
    while pos < len(data):
        end = pos + 12 + int.from_bytes(data[pos : pos + 4])
        if data[pos + 4 : pos + 8] != b"caBX":
            kept.append(data[pos:end])
        pos = end
    return b"".join(kept)


def outgoing(pin: PNGPin, data: bytes) -> bytes:
    image = without_provenance(data)
    if hashlib.sha256(image).hexdigest() != pin.outgoing_digest:
        raise ProcessingError(ProcessingErrorCode.INVALID_DOCUMENT)
    return image


@dataclass(frozen=True)
class GeneratedRecords(R2Records):
    """Reuses the G5.9-R2 reservation and diagnostic writes in a separate folder."""

    pin: PNGPin = APPROVED

    @property
    def folder(self) -> Path:
        return self.root / "g5.10-generated"

    def _approved(self) -> Pin:
        return self.pin

    def ready(self, settings: AppSettings | None = None) -> Pin:
        if os.path.lexists(self.folder):
            raise FileExistsError
        path = self.root / "g5.10-input" / NAME
        if path.is_symlink() or path.parent.is_symlink() or path.stat().st_size != self.pin.size:
            raise ValueError
        data = path.read_bytes()
        if not self.pin.matches(data):
            raise ValueError
        # Built-in bounds only for the offline check. Never load the environment here.
        bounds = settings if settings is not None else AppSettings.model_construct()
        if inspect_image(ReceiptUpload(data, NAME, MIME), bounds).format is not DocumentFormat.PNG:
            raise ValueError
        outgoing(self.pin, data)
        return self.pin

    def _reservation(self, pin: Pin) -> dict[str, object]:
        return pin.record()

    def _save(self, result: dict[str, object] | None) -> None:
        report = _report(self.stats, result)
        report.update(run=RUN, extraction=EXTRACTION_V4.version, policy=POLICY_V4)
        self._write("diagnostics.json", report)


def observed(claims: ProviderAnalysis, result: AnalysisResult) -> dict[str, object]:
    """What the model reported and what the policy decided. No expected values, no scoring.

    Values and observation text are kept because every detail on this sample is
    fictional. Do not reuse this record for real receipts.
    """
    tx = claims.transaction
    return {
        "document_type": claims.document_type.value,
        "languages": [lang.value for lang in claims.languages],
        "quality": claims.quality.value,
        "transaction": tx.model_dump(mode="json") if tx else None,
        "observations": [o.model_dump(mode="json") for o in claims.observations],
        "limitations": list(claims.limitations),
        "assessment": result.status.value,
        "reason": result.reason.value if result.reason else None,
        "amount_check": result.amount_check,
        "date_check": result.date_check,
        "local_quality": result.local_quality,
        "payment_verified": False,
    }
