"""Synthetic receipts exercise the public preparation route without external services."""

from dataclasses import FrozenInstanceError
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import pytest
from app.config import AppSettings
from app.errors import ProcessingError, ProcessingErrorCode
from app.schemas.enums import DocumentFormat
from app.services.document_preparation import prepare_document
from app.services.file_inspection import ReceiptUpload
from app.services.image_inspection import inspect_image
from PIL import Image, PngImagePlugin

CANARY = "PRIVATE-RECEIPT-987"


def sample(fmt: str = "PNG") -> bytes:
    with Image.new("RGB", (7, 5)) as image, BytesIO() as stream:
        exif = Image.Exif()
        exif[315] = CANARY
        image.save(stream, fmt, exif=exif)
        return stream.getvalue()


@pytest.mark.parametrize("fmt", ["PNG", "JPEG"])
def test_prepares_original(fmt: str, caplog: pytest.LogCaptureFixture) -> None:
    data = sample(fmt)
    digest = sha256(data).hexdigest()
    upload = ReceiptUpload(data, CANARY + "." + fmt.lower())
    settings = AppSettings()
    result = prepare_document(upload, settings)
    assert result == prepare_document(upload, settings)
    assert result.content is data
    assert result.size_bytes == len(data)
    assert result.provenance == "original"
    assert result.image == inspect_image(upload, settings)
    assert result.image.format is DocumentFormat(fmt)
    assert result.image.sha256 == digest == sha256(data).hexdigest()
    assert result.image.pixel_count == 35
    assert result.image.metadata.exif
    assert CANARY.encode() in data
    for value in (CANARY, digest, repr(data)):
        assert value not in repr(result) + caplog.text
    with pytest.raises(FrozenInstanceError):
        setattr(result, "content", b"")  # noqa: B010 - exercise runtime immutability


def test_single_inspection_and_pixel_decode() -> None:
    data = sample()
    load = PngImagePlugin.PngImageFile.load
    with (
        patch("app.services.file_inspection.sha256", wraps=sha256) as hash_bytes,
        patch.object(
            PngImagePlugin.PngImageFile, "load", autospec=True, side_effect=load
        ) as decode,
    ):
        prepare_document(ReceiptUpload(data), AppSettings())
    hash_bytes.assert_called_once_with(data)
    decode.assert_called_once()


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (b"", ProcessingErrorCode.INVALID_DOCUMENT),
        (b"GIF89a", ProcessingErrorCode.UNSUPPORTED_FILE),
        (b"%PDF-", ProcessingErrorCode.INVALID_DOCUMENT),
        (b"\xff\xd8\xffbroken", ProcessingErrorCode.INVALID_DOCUMENT),
        (b"\x89PNG\r\n\x1a\nbroken", ProcessingErrorCode.INVALID_DOCUMENT),
    ],
)
def test_rejected_input(data: bytes, code: ProcessingErrorCode) -> None:
    with pytest.raises(ProcessingError) as caught:
        prepare_document(ReceiptUpload(data), AppSettings())
    assert caught.value.code is code
    assert caught.value.__cause__ is caught.value.__context__ is None


def test_preliminary_and_image_limits() -> None:
    data = sample()
    with patch("PIL.Image.open") as opened:
        for upload, code in (
            (ReceiptUpload(data + bytes(1024**2)), ProcessingErrorCode.FILE_TOO_LARGE),
            (ReceiptUpload(data, "fake.pdf"), ProcessingErrorCode.INVALID_DOCUMENT),
            (ReceiptUpload(b"%PDF-1.7", "fake.png"), ProcessingErrorCode.INVALID_DOCUMENT),
        ):
            with pytest.raises(ProcessingError) as caught:
                prepare_document(upload, AppSettings(max_file_size_mb=1))
            assert caught.value.code is code
    opened.assert_not_called()
    with pytest.raises(ProcessingError) as caught:
        prepare_document(ReceiptUpload(data), AppSettings(max_image_pixels=34))
    assert caught.value.code is ProcessingErrorCode.FILE_TOO_LARGE


@pytest.mark.parametrize("version", ["1.0", "1.7", "2.0"])
def test_pdf_unavailable(version: str, caplog: pytest.LogCaptureFixture) -> None:
    upload = ReceiptUpload(f"%PDF-{version} {CANARY}".encode(), CANARY + ".pdf")
    with (
        patch("app.services.document_preparation._inspect_checked_image") as inspect,
        patch("PIL.Image.open") as opened,
        patch("app.services.provider_invocation.ProviderInvocationService.analyze") as provider,
        pytest.raises(ProcessingError) as caught,
    ):
        prepare_document(upload, AppSettings())
    for operation in (inspect, opened, provider):
        operation.assert_not_called()
    assert caught.value.public() == {
        "code": "PDF_UNAVAILABLE",
        "message": "PDF processing is temporarily unavailable.",
    }
    assert CANARY not in repr(caught.value) + caplog.text


def test_offline_boundary(tmp_path: Path) -> None:
    upload = ReceiptUpload(sample())
    settings = AppSettings()
    with (
        patch("builtins.open") as disk,
        patch("io.open") as path_open,
        patch("socket.create_connection") as network,
        patch.object(AppSettings, "require_gemini_api_key") as gemini,
        patch.object(AppSettings, "require_telegram_bot_token") as telegram,
        patch("app.services.provider_invocation.ProviderInvocationService.analyze") as provider,
    ):
        prepare_document(upload, settings)
        with pytest.raises(ProcessingError) as caught:
            prepare_document(ReceiptUpload(b"%PDF-1.7"), settings)
        assert caught.value.code is ProcessingErrorCode.PDF_UNAVAILABLE
    for call in (disk, path_open, network, gemini, telegram, provider):
        call.assert_not_called()
    assert not list(tmp_path.iterdir())
