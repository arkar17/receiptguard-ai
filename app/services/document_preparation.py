"""Offline routing for original receipt uploads. No provider or PDF parser."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from typing import Literal

from app.config import AppSettings
from app.errors import ProcessingError, ProcessingErrorCode
from app.schemas.enums import DocumentFormat
from app.services.file_inspection import ReceiptUpload, inspect_upload
from app.services.image_inspection import ImageInspection, _inspect_checked_image


@dataclass(frozen=True, slots=True)
class PreparedImage:
    """The caller's original bytes and their validated technical measurements."""

    content: bytes = field(repr=False)
    image: ImageInspection
    provenance: Literal["original"] = field(default="original", init=False)

    @property
    def size_bytes(self) -> int:
        return len(self.content)


def prepare_document(upload: ReceiptUpload, settings: AppSettings) -> PreparedImage:
    """Inspect once and dispatch only by the detected format."""
    source = inspect_upload(upload, settings)
    if source.format is DocumentFormat.PDF:
        raise ProcessingError(ProcessingErrorCode.PDF_UNAVAILABLE)
    if source.format not in (DocumentFormat.PNG, DocumentFormat.JPEG):
        raise ProcessingError(ProcessingErrorCode.UNSUPPORTED_FILE)

    image = _inspect_checked_image(upload.content, source, settings)
    return PreparedImage(content=upload.content, image=image)


async def prepare_async(upload: ReceiptUpload, settings: AppSettings) -> PreparedImage:
    """Keep the admission slot through native work, including repeated cancellation."""
    return await run_shielded(prepare_document, upload, settings)


async def run_shielded[**P, T](function: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
    """Run native work in the executor and never abandon it on cancellation."""
    worker = asyncio.get_running_loop().run_in_executor(None, partial(function, *args, **kwargs))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        while not worker.done():
            try:
                await asyncio.shield(worker)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        if not worker.cancelled():
            worker.exception()  # Consume a failure without replacing cancellation.
        raise
