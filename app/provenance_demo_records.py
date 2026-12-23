"""G5.12 demo one-use state for two approved files. Earlier ledgers stay read-only.

Each file must match an earlier owner approval record exactly. Each check writes three
separate private records: the reservation, the provenance result and the review result.
"""

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from app.config import AppSettings
from app.errors import ProcessingErrorCode
from app.gemini_kbzpay import _report
from app.generated_records import APPROVED, PNGPin, observed, outgoing
from app.generated_records import MIME as PNG_MIME
from app.generated_records import NAME as PNG_NAME
from app.kbzpay_records import MIME as JPEG_MIME
from app.kbzpay_records import NAME as JPEG_NAME
from app.kbzpay_records import Pin, Records, _read, _serialize, candidate, check_hold, evaluate
from app.providers.gemini import EXTENDED_IMAGE_BYTES, PRIMARY, STANDARD_IMAGE_BYTES
from app.providers.gemini_diagnostics import Failure, ValidationDiagnostics
from app.providers.gemini_schema import EXTRACTION_V4
from app.schemas.analysis import AnalysisResult
from app.schemas.combined import POLICY_V5, CombinedAssessment
from app.schemas.enums import DocumentFormat
from app.schemas.origin import ProvenanceEvidence
from app.schemas.provider import ProviderAnalysis
from app.services.assessment import POLICY_V4
from app.services.file_inspection import ReceiptUpload
from app.services.image_inspection import inspect_image


@dataclass(frozen=True, repr=False)
class Sample:
    key: str
    name: str
    mime: str
    format: DocumentFormat
    pin: Pin
    path: Path
    max_image_bytes: int

    @property
    def neutral_name(self) -> str:
        return "receipt.png" if self.format is DocumentFormat.PNG else "receipt.jpeg"

    def outgoing(self, data: bytes) -> bytes:
        """Bytes for the provider. The PNG loses its credential, pixels stay identical."""
        return outgoing(self.pin, data) if isinstance(self.pin, PNGPin) else data

    def describe(self, claims: ProviderAnalysis, result: AnalysisResult) -> dict[str, object]:
        """Values are kept only for the fictional PNG. The real receipt keeps labels only."""
        if isinstance(self.pin, PNGPin):
            return observed(claims, result)
        return evaluate(claims, result)


@dataclass(frozen=True)
class DemoRecords(Records):
    png: PNGPin = APPROVED
    stats: dict[str, ValidationDiagnostics] = field(default_factory=dict)

    @property
    def run(self) -> str:
        return "G5.12-DEMO-1"

    @property
    def folder(self) -> Path:
        return self.root / self.run.lower()

    def check_history(self) -> None:
        """Nothing precedes DEMO-1."""

    def samples(self) -> tuple[Sample, Sample]:
        """Resolve both files from the earlier approval records. Opens no image."""
        check_hold(self.root)
        # The spent G5.10 reservation holds the exact approved PNG identity.
        saved = _read(self.root / "g5.10-generated" / "reserved.json", 2048)
        if saved != _serialize(self.png.record()):
            raise ValueError
        jpeg = Records(self.root).approved_pin()
        return (
            Sample(
                "generated-png",
                PNG_NAME,
                PNG_MIME,
                DocumentFormat.PNG,
                self.png,
                self.root / "g5.10-input" / PNG_NAME,
                EXTENDED_IMAGE_BYTES,
            ),
            Sample(
                "kbzpay-jpeg",
                JPEG_NAME,
                JPEG_MIME,
                DocumentFormat.JPEG,
                jpeg,
                self.root / "g5.9-input" / JPEG_NAME,
                STANDARD_IMAGE_BYTES,
            ),
        )

    def spent(self) -> frozenset[str]:
        if not os.path.lexists(self.folder):
            return frozenset()
        info = self.folder.lstat()
        if self.folder.is_symlink() or info.st_mode & 0o077 or info.st_uid != os.getuid():
            raise ValueError
        return frozenset(
            sample.key
            for sample in self.samples()
            if os.path.lexists(self.folder / f"{sample.key}.reserved.json")
        )

    def verified_input(self, sample: Sample, settings: AppSettings | None = None) -> bytes:
        """Read one approved file and recheck its size, digest and image structure."""
        check_hold(self.root)
        bounds = settings if settings is not None else AppSettings.model_construct()
        if sample.path.is_symlink() or sample.path.parent.is_symlink():
            raise ValueError
        if sample.format is DocumentFormat.JPEG and candidate(self.root, settings) != sample.pin:
            raise ValueError  # Also requires a metadata-free, private file.
        if sample.path.stat().st_size != sample.pin.size:
            raise ValueError
        data = sample.path.read_bytes()
        if not sample.pin.matches(data):
            raise ValueError
        upload = ReceiptUpload(data, sample.name, sample.mime)
        if inspect_image(upload, bounds).format is not sample.format:
            raise ValueError
        sample.outgoing(data)
        return data

    def _reservation_for(self, sample: Sample) -> dict[str, object]:
        return {
            "run": self.run,
            "sample": sample.key,
            "name": sample.name,
            "mime": sample.mime,
            "size": sample.pin.size,
            "sha256": sample.pin.digest,
            "model": PRIMARY,
            "extraction": EXTRACTION_V4.version,
            "policy": POLICY_V5,
            "limit": 1,
        }

    def reserve_sample(self, sample: Sample) -> None:
        """Exclusive creation spends the attempt for good. FileExistsError means spent."""
        check_hold(self.root)
        try:
            self.folder.mkdir(mode=0o700)
        except FileExistsError:
            self.spent()  # Checks owner, mode and type.
        else:
            parent = os.open(self.root, os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(parent)
            finally:
                os.close(parent)
        self._write(f"{sample.key}.reserved.json", self._reservation_for(sample))
        self.stats[sample.key] = ValidationDiagnostics()

    def require_sample(self, sample: Sample) -> None:
        check_hold(self.root)
        path = self.folder / f"{sample.key}.reserved.json"
        if self.folder.is_symlink() or _read(path, 2048) != _serialize(
            self._reservation_for(sample)
        ):
            raise ValueError

    def save_origin(self, sample: Sample, digest: str, evidence: ProvenanceEvidence) -> None:
        """Written before the provider request, so a later failure cannot lose it."""
        self._write(
            f"{sample.key}.provenance.json",
            {
                "run": self.run,
                "sample": sample.key,
                "original_sha256": digest,
                "provenance": json.loads(evidence.model_dump_json()),
            },
        )

    def save_review(
        self,
        sample: Sample,
        combined: CombinedAssessment | None,
        observed_result: dict[str, object] | None,
    ) -> None:
        stats = self.stats[sample.key]
        if combined is None:
            stats.failure = Failure.CANCELLED
        elif combined.receipt_failure is not None:
            stats.fail(ProcessingErrorCode(combined.receipt_failure))
        else:
            stats.service_revalidated = True
        report = _report(stats, observed_result)
        report.update(
            run=self.run,
            sample=sample.key,
            extraction=EXTRACTION_V4.version,
            policy=POLICY_V5,
            receipt_policy=POLICY_V4,
            finding=combined.finding if combined else None,
            image_origin=combined.origin if combined else None,
        )
        self._write(f"{sample.key}.review.json", report)


@dataclass(frozen=True)
class Demo2Records(DemoRecords):
    """Same files and rules in a separate ledger. DEMO-1 is read, never written."""

    @property
    def run(self) -> str:
        return "G5.12-DEMO-2"

    def check_history(self) -> None:
        """DEMO-1 must be complete, with both of its reservations intact."""
        first = DemoRecords(self.root, png=self.png)
        for sample in first.samples():
            first.require_sample(sample)
