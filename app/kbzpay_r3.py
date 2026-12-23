"""One separately authorized Telegram recovery for the recorded G5.9-R2 HTTP 503."""

import hashlib
import os
from pathlib import Path

from app.gemini_kbzpay import _report
from app.kbzpay_r2 import R2Records
from app.kbzpay_records import Pin, _read, _serialize
from app.providers.gemini_schema import EXTRACTION_V4

_R2_503 = "4c05128027a49b5435f850f26726f887228a3bf189b7a399bdf9a0da15181f29"


class R3Records(R2Records):
    @property
    def folder(self) -> Path:
        return self.root / "g5.9-r3"

    def _approved(self) -> Pin:
        pin = super()._approved()
        prior = self.root / "g5.9-r2"
        info = prior.lstat()
        if (
            prior.is_symlink()
            or info.st_mode & 0o077
            or info.st_uid != os.getuid()
            or {p.name for p in prior.iterdir()} != {"reserved.json", "diagnostics.json"}
            or _read(prior / "reserved.json", 2048) != _serialize(super()._reservation(pin))
            or hashlib.sha256(_read(prior / "diagnostics.json", 2048)).hexdigest() != _R2_503
        ):
            raise ValueError
        return pin

    def _reservation(self, pin: Pin) -> dict[str, object]:
        return {**super()._reservation(pin), "run": "G5.9-R3"}

    def _save(self, result: dict[str, object] | None) -> None:
        report = _report(self.stats, result)
        report.update(run="G5.9-R3", extraction=EXTRACTION_V4.version)
        self._write("diagnostics.json", report)
