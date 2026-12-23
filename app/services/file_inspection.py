"""Preliminary inspection of one in-memory upload before any document decoding."""

from dataclasses import dataclass, field
from hashlib import sha256

from app.config import AppSettings
from app.errors import ProcessingError, ProcessingErrorCode
from app.schemas.enums import DocumentFormat


@dataclass(frozen=True, slots=True, repr=False)
class ReceiptUpload:
    """Untrusted transport input. Validation occurs in inspect_upload."""

    content: bytes
    filename: str | None = None
    declared_mime: str | None = None


@dataclass(frozen=True, slots=True)
class FileInspection:
    """Local measurements only. A matching header does not establish validity."""

    format: DocumentFormat
    mime_type: str
    size_bytes: int
    sha256: str = field(repr=False)


_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", DocumentFormat.PNG),
    (b"\xff\xd8\xff", DocumentFormat.JPEG),
    *((f"%PDF-1.{minor}".encode("ascii"), DocumentFormat.PDF) for minor in range(8)),
    (b"%PDF-2.0", DocumentFormat.PDF),
)
_MIME = {
    DocumentFormat.PNG: "image/png",
    DocumentFormat.JPEG: "image/jpeg",
    DocumentFormat.PDF: "application/pdf",
}
_EXTENSIONS = {
    DocumentFormat.PNG: ("png",),
    DocumentFormat.JPEG: ("jpg", "jpeg"),
    DocumentFormat.PDF: ("pdf",),
}


def _detect(content: bytes) -> DocumentFormat:
    header = content[:8]
    matches = [fmt for prefix, fmt in _SIGNATURES if header.startswith(prefix)]
    if not matches:
        if any(prefix.startswith(header) for prefix, _ in _SIGNATURES):
            raise ProcessingError(ProcessingErrorCode.INVALID_DOCUMENT)
        raise ProcessingError(ProcessingErrorCode.UNSUPPORTED_FILE)
    if len(matches) != 1:
        raise ProcessingError(ProcessingErrorCode.INVALID_DOCUMENT)
    return matches[0]


def _consistent(upload: ReceiptUpload, detected: DocumentFormat) -> bool:
    name = upload.filename
    if name is not None:
        # Treat this as a label only. No path resolution, decoding or normalization.
        if type(name) is not str or len(name) > 255 or not name.isprintable():
            return False
        stem, _, extension = name.partition(".")
        if not stem or stem != stem.strip() or any(char in name for char in "/\\:"):
            return False
        if extension.lower() not in _EXTENSIONS[detected]:
            return False

    mime = upload.declared_mime
    if mime is None:
        return True
    if type(mime) is not str or len(mime) > 128 or not mime.isascii() or not mime.isprintable():
        return False
    return mime.strip(" ").lower() in ("application/octet-stream", _MIME[detected])


def inspect_upload(upload: ReceiptUpload, settings: AppSettings) -> FileInspection:
    """Use trusted application settings. Never obtain credentials or load a file."""
    if type(upload) is not ReceiptUpload or type(upload.content) is not bytes or not upload.content:
        raise ProcessingError(ProcessingErrorCode.INVALID_DOCUMENT)
    size = len(upload.content)
    if type(settings) is not AppSettings:
        raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)
    if size > settings.max_file_size_bytes:
        raise ProcessingError(ProcessingErrorCode.FILE_TOO_LARGE)
    detected = _detect(upload.content)
    if not _consistent(upload, detected):
        raise ProcessingError(ProcessingErrorCode.INVALID_DOCUMENT)
    return FileInspection(
        format=detected,
        mime_type=_MIME[detected],
        size_bytes=size,
        sha256=sha256(upload.content).hexdigest(),
    )


def has_pdf_signature(data: bytes) -> bool:
    """Recognize deferred PDF even when the transport labels it as an image."""
    return any(data.startswith(prefix) for prefix, fmt in _SIGNATURES if fmt is DocumentFormat.PDF)
