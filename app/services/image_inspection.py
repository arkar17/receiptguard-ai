"""Offline inspection of a single original PNG or JPEG."""

import logging
from contextlib import closing
from dataclasses import dataclass, field
from io import BytesIO

from PIL import Image, ImageFile

from app.config import IMAGE_PIXEL_LIMIT, IMAGE_SIDE_LIMIT, AppSettings
from app.errors import ProcessingError, ProcessingErrorCode
from app.schemas.enums import DocumentFormat
from app.services.file_inspection import FileInspection, ReceiptUpload, inspect_upload
from app.services.image_structure import (
    MetadataPresence,
    check_png_stream,
    inspect_jpeg,
    inspect_png,
)


@dataclass(frozen=True, slots=True)
class ImageInspection:
    format: DocumentFormat
    mime_type: str
    width: int
    height: int
    mode: str
    frame_count: int
    metadata: MetadataPresence
    sha256: str = field(repr=False)

    @property
    def pixel_count(self) -> int:
        return self.width * self.height


def _check_image(image: Image.Image, expected: DocumentFormat, settings: AppSettings) -> None:
    if image.format != expected.value:
        raise ProcessingError(ProcessingErrorCode.INVALID_DOCUMENT)
    width, height = image.size
    if width <= 0 or height <= 0:
        raise ProcessingError(ProcessingErrorCode.INVALID_DOCUMENT)
    pixels = width * height
    # Reject even if the host ignores Pillow's warning category.
    if (
        width > settings.max_image_width
        or height > settings.max_image_height
        or pixels > settings.max_image_pixels
        or (Image.MAX_IMAGE_PIXELS is not None and pixels > Image.MAX_IMAGE_PIXELS)
    ):
        raise ProcessingError(ProcessingErrorCode.FILE_TOO_LARGE)
    if getattr(image, "n_frames", 1) != 1 or getattr(image, "is_animated", False):
        raise ProcessingError(ProcessingErrorCode.UNSUPPORTED_FILE)


def _decode(data: bytes, file: FileInspection, settings: AppSettings) -> ImageInspection:
    metadata = inspect_png(data) if file.format is DocumentFormat.PNG else inspect_jpeg(data)
    # Pillow debug traces may contain profile names or TIFF tag values.
    if (
        ImageFile.LOAD_TRUNCATED_IMAGES
        or Image.MAX_IMAGE_PIXELS is None
        or (metadata.icc and logging.getLogger("PIL.PngImagePlugin").isEnabledFor(logging.DEBUG))
        or (metadata.exif and logging.getLogger("PIL.TiffImagePlugin").isEnabledFor(logging.DEBUG))
    ):
        raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)

    formats = [file.format.value]
    with BytesIO(data) as stream, closing(Image.open(stream, formats=formats)) as header:
        _check_image(header, file.format, settings)
        size = header.size
        header.verify()

    with BytesIO(data) as source, closing(Image.open(source, formats=formats)) as image:
        _check_image(image, file.format, settings)
        if image.size != size:
            raise ProcessingError(ProcessingErrorCode.INVALID_DOCUMENT)
        if file.format is DocumentFormat.PNG:
            check_png_stream(data, *size)
        image.load()
        _check_image(image, file.format, settings)
        if image.size != size:
            raise ProcessingError(ProcessingErrorCode.INVALID_DOCUMENT)
        return ImageInspection(
            file.format,
            file.mime_type,
            image.width,
            image.height,
            image.mode,
            1,
            metadata,
            file.sha256,
        )


def inspect_image(upload: ReceiptUpload, settings: AppSettings) -> ImageInspection:
    """Reinspect the immutable upload. No caller-supplied measurements are accepted."""
    file = inspect_upload(upload, settings)
    return _inspect_checked_image(upload.content, file, settings)


def _inspect_checked_image(
    data: bytes, file: FileInspection, settings: AppSettings
) -> ImageInspection:
    """Internal only. Both entry points pair bytes with their own G3.1 result."""
    if file.format not in (DocumentFormat.PNG, DocumentFormat.JPEG):
        raise ProcessingError(ProcessingErrorCode.UNSUPPORTED_FILE)
    for limit, ceiling in (
        (settings.max_image_width, IMAGE_SIDE_LIMIT),
        (settings.max_image_height, IMAGE_SIDE_LIMIT),
        (settings.max_image_pixels, IMAGE_PIXEL_LIMIT),
    ):
        if type(limit) is not int or not 1 <= limit <= ceiling:
            raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)
    try:
        return _decode(data, file, settings)
    except ProcessingError as exc:
        code = exc.code
    except (Image.DecompressionBombWarning, Image.DecompressionBombError):
        code = ProcessingErrorCode.FILE_TOO_LARGE
    except Exception:
        # Plugin failures have no uniform exception hierarchy. Discard all
        # decoder details and raise outside the handler to detach context.
        code = ProcessingErrorCode.INVALID_DOCUMENT
    raise ProcessingError(code)
