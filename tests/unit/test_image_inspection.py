"""All input generated in memory. Tiny limits exercise rejection without large buffers."""

import logging
import warnings
from dataclasses import FrozenInstanceError, asdict
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch
from zlib import crc32

import pytest
from app.config import AppSettings, ConfigurationError, load_settings
from app.errors import ProcessingError, ProcessingErrorCode
from app.schemas.enums import DocumentFormat
from app.services.file_inspection import ReceiptUpload, inspect_upload
from app.services.image_inspection import inspect_image
from app.services.image_structure import MetadataPresence
from PIL import Image, ImageFile, PngImagePlugin

CANARY = "Owner-Private-123"
INVALID = ProcessingErrorCode.INVALID_DOCUMENT
UNSUPPORTED = ProcessingErrorCode.UNSUPPORTED_FILE
LARGE = ProcessingErrorCode.FILE_TOO_LARGE


def sample(fmt: str = "PNG", mode: str = "RGB", **options: object) -> bytes:
    with Image.new(mode, (4, 3)) as image, BytesIO() as stream:
        image.save(stream, fmt, **options)
        return stream.getvalue()


def reject(data: bytes, code: ProcessingErrorCode, settings: AppSettings | None = None) -> None:
    with pytest.raises(ProcessingError) as caught:
        inspect_image(ReceiptUpload(data), settings or AppSettings())
    error = caught.value
    assert error.code is code
    assert error.__context__ is error.__cause__ is None
    assert CANARY not in repr((error, error.public(), vars(error)))


@pytest.mark.parametrize(
    ("fmt", "mode"),
    [("PNG", m) for m in ("1", "P", "L", "LA", "RGB", "RGBA", "I;16")]
    + [("JPEG", m) for m in ("L", "RGB", "CMYK")],
)
def test_original(fmt: str, mode: str, tmp_path: Path) -> None:
    data = sample(fmt, mode)
    digest = sha256(data).hexdigest()
    upload = ReceiptUpload(data, CANARY + "." + fmt.lower())
    settings = AppSettings()
    preliminary = inspect_upload(upload, settings)
    result = inspect_image(upload, settings)
    assert result == inspect_image(upload, settings)
    assert result.format is preliminary.format is DocumentFormat(fmt)
    assert result.mime_type == preliminary.mime_type == f"image/{fmt.lower()}"
    assert (result.width, result.height, result.pixel_count) == (4, 3, 12)
    assert (result.mode, result.frame_count) == (mode, 1)
    assert result.metadata == MetadataPresence(False, False, False, False)
    assert upload.content is data
    assert result.sha256 == preliminary.sha256 == digest == sha256(data).hexdigest()
    assert digest not in repr(result)
    assert CANARY not in repr(result)
    assert not list(tmp_path.iterdir())
    with pytest.raises(FrozenInstanceError):
        setattr(result, "width", 7)  # noqa: B010 - exercise runtime immutability


@pytest.mark.parametrize("fmt", ["PNG", "JPEG"])
def test_private_carriers(fmt: str, caplog: pytest.LogCaptureFixture) -> None:
    exif = Image.Exif()
    exif[315] = CANARY
    exif[274] = 6
    raw = CANARY.encode()
    info = PngImagePlugin.PngInfo()
    info.add_itxt("XML:com.adobe.xmp", CANARY)
    info.add_text("Owner", CANARY, zip=True)
    data = sample(fmt, exif=exif, icc_profile=raw, comment=raw, xmp=raw, pnginfo=info)
    assert raw in data
    result = inspect_image(ReceiptUpload(data), AppSettings())
    assert result.metadata == MetadataPresence(True, True, True, True)
    assert (result.width, result.height) == (4, 3)
    assert CANARY not in repr(asdict(result)) + repr(result) + caplog.text
    assert inspect_image(ReceiptUpload(sample(fmt)), AppSettings()).metadata == MetadataPresence(
        False, False, False, False
    )


def test_debug_profile_trace_blocked(caplog: pytest.LogCaptureFixture) -> None:
    data = sample(icc_profile=CANARY.encode())
    caplog.set_level(logging.DEBUG, logger="PIL.PngImagePlugin")
    with patch("PIL.Image.open") as opened:
        reject(data, ProcessingErrorCode.INTERNAL_ERROR)
    opened.assert_not_called()


@pytest.mark.parametrize("data", [b"%PDF-1.7", b"GIF89a", b"RIFFxxxxWEBP"])
def test_never_open_other_formats(data: bytes) -> None:
    with patch("PIL.Image.open") as opened:
        reject(data, UNSUPPORTED)
    opened.assert_not_called()


def test_preliminary_metadata_enforced() -> None:
    with pytest.raises(ProcessingError) as caught:
        inspect_image(ReceiptUpload(sample(), "wrong.jpg"), AppSettings())
    assert caught.value.code is INVALID


@pytest.mark.parametrize("fmt", ["PNG", "JPEG"])
def test_broken_body(fmt: str) -> None:
    data = sample(fmt)
    for broken in (data[:10], data[:-1], data[:18] + b"\xff" * 16 + data[34:], data + data):
        assert inspect_upload(ReceiptUpload(broken), AppSettings()).format.value == fmt
        reject(broken, INVALID)


def chunk(tag: bytes, body: bytes) -> bytes:
    return len(body).to_bytes(4) + tag + body + crc32(tag + body).to_bytes(4)


def test_png_integrity() -> None:
    data = sample()
    reject(data[:-1] + b"\0", INVALID)
    reject(data[:8] + chunk(b"IHDR", b"\0" * 4 + data[20:29]) + data[33:], INVALID)
    reject(data[:33] + chunk(b"zTXt", b"k\0\0") * 9 + data[33:], INVALID)
    reject(data[:33] + chunk(b"IDAT", b"corrupted") + data[-12:], INVALID)


def test_animation() -> None:
    with Image.new("RGB", (4, 3), "red") as frame:
        reject(sample(save_all=True, append_images=[frame]), UNSUPPORTED)
    jpeg = sample("JPEG")
    reject(jpeg[:2] + b"\xff\xe2\0\x06MPF\0" + jpeg[2:], UNSUPPORTED)
    assert (
        inspect_image(ReceiptUpload(sample("JPEG", progressive=True)), AppSettings()).frame_count
        == 1
    )


@pytest.mark.parametrize(("name", "boundary"), [("width", 4), ("height", 3), ("pixels", 12)])
def test_limits(name: str, boundary: int, monkeypatch: pytest.MonkeyPatch) -> None:
    key = "MAX_IMAGE_" + name.upper()
    monkeypatch.setenv(key, str(boundary))
    data = sample()
    assert inspect_image(ReceiptUpload(data), AppSettings()).pixel_count == 12
    monkeypatch.setenv(key, str(boundary - 1))
    with patch.object(PngImagePlugin.PngImageFile, "load") as load:
        reject(data, LARGE)
    load.assert_not_called()


@pytest.mark.parametrize("limit", [10, 5])
def test_bomb(monkeypatch: pytest.MonkeyPatch, limit: int) -> None:
    data = sample()
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", limit)
    before = list(warnings.filters)
    reject(data, LARGE)
    assert before == warnings.filters
    assert limit == Image.MAX_IMAGE_PIXELS
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", Image.DecompressionBombWarning)
        reject(data, LARGE)


@pytest.mark.parametrize("name", ["WIDTH", "HEIGHT", "PIXELS"])
@pytest.mark.parametrize("value", ["0", "-1", "1.0", "99999999", CANARY])
def test_invalid_config(name: str, value: str, monkeypatch: pytest.MonkeyPatch) -> None:
    key = "MAX_IMAGE_" + name
    monkeypatch.setenv(key, value)
    with pytest.raises(ConfigurationError) as caught:
        load_settings(None)
    assert key in str(caught.value)
    assert CANARY not in repr(caught.value)
    assert caught.value.__context__ is caught.value.__cause__ is None


def test_unsafe_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    data = sample()
    reject(
        data,
        ProcessingErrorCode.INTERNAL_ERROR,
        AppSettings().model_copy(update={"max_image_pixels": True}),
    )
    monkeypatch.setattr(ImageFile, "LOAD_TRUNCATED_IMAGES", True)
    reject(data, ProcessingErrorCode.INTERNAL_ERROR)


@pytest.mark.parametrize("failure", ["none", "open", "verify", "format", "frames", "size", "load"])
def test_lifecycle(failure: str) -> None:
    data = sample()
    streams: list[BytesIO] = []
    images: list[Mock] = []

    def fake_open(stream: BytesIO, *, formats: list[str]) -> Mock:
        assert stream.getvalue() == data
        assert formats == ["PNG"]
        streams.append(stream)
        if failure == "open":
            raise OSError(CANARY)
        image = Mock(
            format="PNG", size=(4, 3), width=4, height=3, n_frames=1, is_animated=False, mode="RGB"
        )
        images.append(image)
        if failure == "verify":
            image.verify.side_effect = ValueError(CANARY)
        if len(images) == 2:
            if failure == "format":
                image.format = "JPEG"
            if failure == "frames":
                image.n_frames = 2
            if failure == "size":
                image.size = (8193, 3)
            if failure == "load":
                image.load.side_effect = RuntimeError(CANARY)
        return image

    with patch("PIL.Image.open", side_effect=fake_open):
        if failure == "none":
            inspect_image(ReceiptUpload(data), AppSettings())
        else:
            reject(data, {"frames": UNSUPPORTED, "size": LARGE}.get(failure, INVALID))
    assert streams
    assert all(stream.closed for stream in streams)
    for image in images:
        image.close.assert_called_once()
    if len(images) == 2:
        images[0].verify.assert_called_once()
        images[0].load.assert_not_called()
        assert images[1].load.call_count == int(failure in ("none", "load"))


def test_png_missing_zlib_trailer_with_repaired_crc() -> None:
    data = sample()
    start = data.index(b"IDAT") + 4
    reject(data[: start - 8] + chunk(b"IDAT", data[start:-20]) + data[-12:], INVALID)


def test_large_stream_in_small_blocks() -> None:
    with Image.new("RGBA", (500, 500)) as image, BytesIO() as stream:
        image.save(stream, "PNG")
        assert inspect_image(ReceiptUpload(stream.getvalue()), AppSettings()).pixel_count == 250000


def test_debug_logging_integration(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from app.logging_config import configure_logging

    root = logging.RootLogger(logging.WARNING)
    manager = logging.Manager(root)
    monkeypatch.setattr(
        logging, "getLogger", lambda name=None: manager.getLogger(name) if name else root
    )
    configure_logging("DEBUG")
    assert logging.getLogger("PIL").level == logging.WARNING
    assert inspect_image(
        ReceiptUpload(sample(icc_profile=CANARY.encode())), AppSettings()
    ).metadata.icc
    assert CANARY not in capsys.readouterr().err


def test_no_external_side_effects(tmp_path: Path) -> None:
    data = sample()
    settings = AppSettings()
    with (
        patch("builtins.open") as disk,
        patch("io.open") as path_open,
        patch.object(AppSettings, "require_gemini_api_key") as gemini,
        patch.object(AppSettings, "require_telegram_bot_token") as telegram,
        patch("socket.create_connection") as connection,
    ):
        inspect_image(ReceiptUpload(data), settings)
        reject(data[:-1], INVALID, settings)
    for forbidden in (disk, path_open, gemini, telegram, connection):
        forbidden.assert_not_called()
    assert not list(tmp_path.iterdir())


def test_carrier_scope_and_budget() -> None:
    data = sample()
    text = chunk(b"tEXt", b"note\0text")
    result = inspect_image(ReceiptUpload(data[:-12] + text + data[-12:]), AppSettings())
    assert result.metadata == MetadataPresence(False, False, False, True)
    reject(data[:33] + text * 4096 + data[33:], INVALID)
    reject(data[:33] + chunk(b"tEXt", b"k\0" + bytes(2**21)) + data[33:], INVALID)
