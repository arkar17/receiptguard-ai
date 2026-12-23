"""G5.9 private local records. No runtime settings sources, image copies or transaction values."""

import fcntl
import hashlib
import json
import os
import re
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from app.config import AppSettings
from app.providers.gemini import PRIMARY
from app.providers.gemini_schema import EXTRACTION_V3
from app.schemas.analysis import AnalysisResult
from app.schemas.enums import DocumentFormat, DocumentType, ReceiptLanguage
from app.schemas.provider import ProviderAnalysis
from app.services.assessment import POLICY_V3
from app.services.file_inspection import ReceiptUpload
from app.services.image_inspection import inspect_image

NAME = "kbzpay-redacted.jpeg"
MIME = "image/jpeg"
ROOT = Path(__file__).resolve().parents[1] / "evaluations"
_STATE = "g5.9-kbzpay"
_FIELDS = (
    "amount",
    "currency",
    "transaction_reference",
    "transaction_date",
    "transaction_time",
    "fee",
    "original_amount_line",
    "original_datetime_text",
)


def _read(path: Path, limit: int) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_mode & 0o077
            or info.st_uid != os.getuid()
            or not 0 < info.st_size <= limit
        ):
            raise ValueError
        data = source.read(limit + 1)
        if len(data) != info.st_size:
            raise ValueError
        return data


@dataclass(frozen=True, repr=False)
class Pin:
    size: int
    digest: str

    def matches(self, data: bytes) -> bool:
        return (
            len(data) == self.size
            and data.startswith(b"\xff\xd8\xff")
            and hashlib.sha256(data).hexdigest() == self.digest
        )

    def record(self) -> dict[str, object]:
        return {
            "run": "G5.9",
            "owner_privacy_and_eligibility_confirmed": True,
            "name": NAME,
            "mime": MIME,
            "size": self.size,
            "sha256": self.digest,
            "model": PRIMARY,
            "extraction": EXTRACTION_V3.version,
            "policy": POLICY_V3,
        }


class PrivacyHoldError(PermissionError):
    """Owner approval is absent or withdrawn. Do not open the input."""


def check_hold(root: Path) -> None:
    if root.is_symlink() or (root / _STATE).is_symlink():
        raise PrivacyHoldError
    try:
        (root / _STATE / "privacy-withdrawn").lstat()
    except FileNotFoundError:
        return
    raise PrivacyHoldError


def candidate(root: Path, settings: AppSettings | None = None) -> Pin:
    check_hold(root)
    folder = root / "g5.9-input"
    if folder.is_symlink():
        raise ValueError
    # Only trusted, built-in size defaults for offline inspection. Never load env or dotenv.
    bounds = settings if settings is not None else AppSettings.model_construct()
    data = _read(folder / NAME, bounds.max_file_size_bytes)
    image = inspect_image(ReceiptUpload(data, NAME, MIME), bounds)
    meta = image.metadata
    if (
        image.format is not DocumentFormat.JPEG
        or image.mime_type != MIME
        or meta.exif
        or meta.xmp
        or meta.icc
        or meta.text
    ):
        raise ValueError
    return Pin(len(data), image.sha256)


def _serialize(record: dict[str, object]) -> bytes:
    return (json.dumps(record, sort_keys=True) + "\n").encode()


@dataclass(frozen=True)
class Records:
    root: Path

    @property
    def folder(self) -> Path:
        return self.root / _STATE

    @contextmanager
    def locked(self, *, create: bool = False) -> Iterator[None]:
        check_hold(self.root)
        if create:
            self.folder.mkdir(mode=0o700)
        fd = os.open(self.folder, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            info = os.fstat(fd)
            if info.st_mode & 0o077 or info.st_uid != os.getuid():
                raise ValueError
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield
        finally:
            os.close(fd)

    def _write(self, name: str, record: dict[str, object]) -> None:
        fd = os.open(
            self.folder / name, os.O_WRONLY | os.O_NOFOLLOW | os.O_CREAT | os.O_EXCL, 0o600
        )
        with os.fdopen(fd, "wb") as target:
            target.write(_serialize(record))
            target.flush()
            os.fsync(target.fileno())
        directory = os.open(self.folder, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)

    def confirm(
        self, reviewed_digest: str, *, owner_confirmed_privacy_and_eligibility: bool
    ) -> None:
        if owner_confirmed_privacy_and_eligibility is not True:
            raise PermissionError
        check_hold(self.root)
        if self.folder.exists():
            raise FileExistsError
        pin = candidate(self.root)
        if reviewed_digest != pin.digest:
            raise ValueError
        with self.locked(create=True):
            self._write("pin.json", pin.record())

    def ready(self, settings: AppSettings | None = None) -> Pin:
        # Check consent and spent state before touching the input, even for --check.
        check_hold(self.root)
        path = self.folder / "pin.json"
        if set(self.folder.iterdir()) != {path}:
            raise PrivacyHoldError
        pin = self.approved_pin()
        if candidate(self.root, settings) != pin:
            raise ValueError
        return pin

    def approved_pin(self) -> Pin:
        """Read only the approval. Each experiment must separately check its attempt state."""
        check_hold(self.root)
        path = self.folder / "pin.json"
        raw = _read(path, 2048)
        saved = json.loads(raw)
        if not isinstance(saved, dict):
            raise PrivacyHoldError
        size, digest = saved.get("size"), saved.get("sha256")
        if (
            type(size) is not int
            or size <= 0
            or type(digest) is not str
            or not re.fullmatch("[0-9a-f]{64}", digest)
        ):
            raise PrivacyHoldError
        pin = Pin(size, digest)
        if raw != _serialize(pin.record()):
            raise PrivacyHoldError
        return pin

    def reserve(self, pin: Pin) -> None:
        if self.ready() != pin:
            raise ValueError
        self._write("reserved.json", pin.record())

    def require_reservation(self, pin: Pin) -> None:
        check_hold(self.root)
        paths = {self.folder / name for name in ("pin.json", "reserved.json")}
        if set(self.folder.iterdir()) != paths or any(
            _read(path, 2048) != _serialize(pin.record()) for path in paths
        ):
            raise PrivacyHoldError

    def outcome(self, record: dict[str, object]) -> None:
        self._write("outcome.json", record)


def evaluate(claims: ProviderAnalysis, result: AnalysisResult) -> dict[str, object]:
    """Only structured labels and availability. Visible-value accuracy needs owner review."""
    tx = claims.transaction
    name = tx.provider_name if tx else None
    provider = "missing"
    if name:
        provider = "match" if "".join(name.casefold().split()) == "kbzpay" else "different"
    return {
        "provider": provider,
        "document_type": claims.document_type.value,
        "receipt_recognized": claims.document_type is DocumentType.PAYMENT_RECEIPT,
        "languages": [lang.value for lang in claims.languages],
        "english_only": claims.languages == (ReceiptLanguage.ENGLISH,),
        "quality": claims.quality.value,
        "extracted": {f: getattr(tx, f, None) is not None for f in _FIELDS},
        "assessment": result.status.value,
        "reason": result.reason.value if result.reason else None,
        "payment_verified": False,
    }
