"""G5.9-R2 private one-use state. Both predecessor ledgers remain read-only."""

import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path

from app.config import AppSettings
from app.errors import ProcessingErrorCode
from app.gemini_kbzpay import _prior, _report
from app.kbzpay_records import Pin, Records, _read, _serialize, candidate
from app.providers.gemini_diagnostics import Failure, ValidationDiagnostics
from app.providers.gemini_schema import EXTRACTION_V4

# Value-free R1 report with the single transaction_time / time_offset issue.
_R1_REPORT = "1bd2068fbff99a180ee2351fcbbdc3dc7a3cf9fe8c9d9ff7eca4046b2235096e"
_RUN = "G5.9-R2"


@dataclass(frozen=True)
class R2Records(Records):
    stats: ValidationDiagnostics = field(default_factory=ValidationDiagnostics)

    @property
    def folder(self) -> Path:
        return self.root / "g5.9-r2"

    def _approved(self) -> Pin:
        original = Records(self.root)
        pin = original.approved_pin()
        _prior(original, pin)
        prior = self.root / "g5.9-r1"
        if (
            prior.is_symlink()
            or prior.stat().st_mode & 0o077
            or prior.stat().st_uid != os.getuid()
            or {p.name for p in prior.iterdir()} != {"reserved.json", "diagnostics.json"}
            or _read(prior / "reserved.json", 256) != _serialize({"run": "G5.9-R1", "limit": 1})
            or hashlib.sha256(_read(prior / "diagnostics.json", 2048)).hexdigest() != _R1_REPORT
        ):
            raise ValueError
        return pin

    def ready(self, settings: AppSettings | None = None) -> Pin:
        if os.path.lexists(self.folder):
            raise FileExistsError
        pin = self._approved()
        if candidate(self.root, settings) != pin:
            raise ValueError
        return pin

    def _reservation(self, pin: Pin) -> dict[str, object]:
        return {**pin.record(), "run": _RUN, "extraction": EXTRACTION_V4.version, "limit": 1}

    def reserve(self, pin: Pin) -> None:
        if self.ready() != pin:
            raise ValueError
        # Caller holds the original ledger lock. Exclusive mkdir consumes only R2.
        with self.locked(create=True):
            self._write("reserved.json", self._reservation(pin))
            parent = os.open(self.root, os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(parent)
            finally:
                os.close(parent)

    def require_reservation(self, pin: Pin) -> None:
        path = self.folder / "reserved.json"
        if (
            self._approved() != pin
            or self.folder.is_symlink()
            or set(self.folder.iterdir()) != {path}
            or _read(path, 2048) != _serialize(self._reservation(pin))
        ):
            raise ValueError

    def outcome(self, record: dict[str, object]) -> None:
        if "error" in record:
            self.stats.fail(ProcessingErrorCode(str(record["error"])))
            self._save(None)
        else:
            self.stats.service_revalidated = True
            self._save(record)

    def interrupted(self) -> None:
        if not os.path.lexists(self.folder / "diagnostics.json"):
            self.stats.failure = Failure.CANCELLED
            self._save(None)

    def _save(self, result: dict[str, object] | None) -> None:
        report = _report(self.stats, result)
        report.update(run=_RUN, extraction=EXTRACTION_V4.version)
        self._write("diagnostics.json", report)
