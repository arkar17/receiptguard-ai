"""Synthetic byte samples only. None of these tests decodes a document."""

import hashlib
import logging
import traceback
from dataclasses import FrozenInstanceError, fields
from pathlib import Path
from typing import cast
from unittest.mock import patch

import pytest
from app.config import AppSettings
from app.errors import ProcessingError
from app.errors import ProcessingErrorCode as Code
from app.schemas.enums import DocumentFormat
from app.services import file_inspection
from app.services.file_inspection import ReceiptUpload, inspect_upload

PNG = b"\x89PNG\r\n\x1a\n"
JPEG = b"\xff\xd8\xff"
PDF = b"%PDF-1.7"


@pytest.fixture
def settings() -> AppSettings:
    return AppSettings(_env_file=None, max_file_size_mb=1)


@pytest.mark.parametrize(
    ("header", "name", "mime", "expected", "canonical"),
    [
        (PNG, "receipt.png", "image/png", DocumentFormat.PNG, "image/png"),
        (PNG, "ပြေစာ.PNG", None, DocumentFormat.PNG, "image/png"),
        (JPEG, "sample.JPG", "IMAGE/JPEG", DocumentFormat.JPEG, "image/jpeg"),
        (JPEG, "sample.jpg", None, DocumentFormat.JPEG, "image/jpeg"),
        (JPEG, "sample.JpEg", "application/octet-stream", DocumentFormat.JPEG, "image/jpeg"),
        (JPEG, "sample.jpeg", "image/jpeg", DocumentFormat.JPEG, "image/jpeg"),
        (b"%PDF-1.0", None, " Application/PDF ", DocumentFormat.PDF, "application/pdf"),
        (PDF, "scan.PDF", "APPLICATION/OCTET-STREAM", DocumentFormat.PDF, "application/pdf"),
        (b"%PDF-2.0", None, None, DocumentFormat.PDF, "application/pdf"),
    ],
)
def test_signature_and_metadata(
    settings: AppSettings,
    header: bytes,
    name: str | None,
    mime: str | None,
    expected: DocumentFormat,
    canonical: str,
) -> None:
    # These deliberately broken bodies show the limit of signature recognition.
    data = header + b"not a complete document"
    result = inspect_upload(ReceiptUpload(data, name, mime), settings)
    assert result.format is expected
    assert result.mime_type == canonical
    assert result.size_bytes == len(data)
    assert result.sha256 == hashlib.sha256(data).hexdigest()


@pytest.mark.parametrize("header", [PNG, JPEG, PDF, b"%PDF-2.0"])
def test_all_truncated_prefixes(settings: AppSettings, header: bytes) -> None:
    for end in range(len(header)):
        with pytest.raises(ProcessingError) as caught:
            inspect_upload(ReceiptUpload(header[:end]), settings)
        assert caught.value.code is Code.INVALID_DOCUMENT


@pytest.mark.parametrize(
    "data",
    [
        b"GIF89a",
        b"\x00" + PNG,
        b"junk" + JPEG,
        b" " + PDF,
        b"%PDF-1.8",
        b"%PDF-2.1",
        b"\x89PNG\r\n\x1aX",
        b"\xff\xd8\x00",
    ],
)
def test_unknown_or_embedded_header(settings: AppSettings, data: bytes) -> None:
    with (
        patch.object(file_inspection, "sha256") as digest,
        pytest.raises(ProcessingError) as caught,
    ):
        inspect_upload(ReceiptUpload(data, "sample.png", "image/png"), settings)
    assert caught.value.code is Code.UNSUPPORTED_FILE
    digest.assert_not_called()


def test_ambiguous_rules_fail_closed(
    settings: AppSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Current headers are disjoint. Simulate an overlapping future rule.
    monkeypatch.setattr(
        file_inspection,
        "_SIGNATURES",
        (*file_inspection._SIGNATURES, (PNG[:4], DocumentFormat.JPEG)),
    )
    with pytest.raises(ProcessingError) as caught:
        inspect_upload(ReceiptUpload(PNG, "sample.png", "image/png"), settings)
    assert caught.value.code is Code.INVALID_DOCUMENT


@pytest.mark.parametrize(
    ("name", "mime"),
    [
        ("wrong.jpg", "image/png"),
        ("right.png", "application/pdf"),
        ("wrong.pdf", "application/octet-stream"),
        ("receipt.pdf.png", None),
        ("receipt.png.exe", None),
        ("receipt.exe.png", None),
        ("../secret.png", None),
        ("path/receipt.png", None),
        (r"C:\user\receipt.png", None),
        ("file:stream.png", None),
        ("receipt\x00.png", None),
        ("evil\u202e.png", None),
        ("line\n.png", None),
        (".png", None),
        ("name", None),
        ("", None),
        ("x" * 252 + ".png", None),
        (None, ""),
        (None, "text/plain"),
        (None, "image/png; charset=utf-8"),
        (None, "image/png\r\n"),
        (None, " " * 120 + "image/png"),
        (None, "image/pñg"),
    ],
)
def test_untrusted_metadata(settings: AppSettings, name: str | None, mime: str | None) -> None:
    with (
        patch.object(file_inspection, "sha256") as digest,
        pytest.raises(ProcessingError) as caught,
    ):
        inspect_upload(ReceiptUpload(PNG, name, mime), settings)
    assert caught.value.code is Code.INVALID_DOCUMENT
    digest.assert_not_called()


def test_metadata_limits_inclusive(settings: AppSettings) -> None:
    upload = ReceiptUpload(PNG, "x" * 251 + ".png", " " * 119 + "image/png")
    assert inspect_upload(upload, settings).format is DocumentFormat.PNG


def test_invalid_contract_never_coerces_input(settings: AppSettings) -> None:
    class Hostile(str):
        def lower(self) -> str:
            raise RuntimeError("CANARY_PRIVATE")

    for invalid in (
        None,
        PNG,
        ReceiptUpload(cast(bytes, bytearray(PNG))),
        ReceiptUpload(cast(bytes, "fake.png")),
        ReceiptUpload(PNG, cast(str, 17)),
        ReceiptUpload(PNG, None, Hostile("image/png")),
    ):
        with pytest.raises(ProcessingError) as caught:
            inspect_upload(cast(ReceiptUpload, invalid), settings)
        assert caught.value.code is Code.INVALID_DOCUMENT
        assert caught.value.__context__ is None
    with pytest.raises(ProcessingError) as bad_settings:
        inspect_upload(ReceiptUpload(PNG), cast(AppSettings, None))
    assert bad_settings.value.code is Code.INTERNAL_ERROR


def test_configured_size_precedes_all_inspection(settings: AppSettings) -> None:
    exact = PNG.ljust(settings.max_file_size_bytes, b"x")
    assert inspect_upload(ReceiptUpload(exact), settings).size_bytes == len(exact)
    oversized = ReceiptUpload(exact + b"x")
    with (
        patch.object(file_inspection, "_detect") as detect,
        patch.object(file_inspection, "sha256") as digest,
        pytest.raises(ProcessingError) as caught,
    ):
        inspect_upload(oversized, settings)
    assert caught.value.code is Code.FILE_TOO_LARGE
    detect.assert_not_called()
    digest.assert_not_called()
    larger = AppSettings(_env_file=None, max_file_size_mb=2)
    assert inspect_upload(oversized, larger).size_bytes == len(exact) + 1


def test_original_bytes_and_minimal_result(settings: AppSettings) -> None:
    path = Path(__file__).resolve().parents[1] / "fixtures/gemini_test_only.png"
    data = path.read_bytes()
    upload = ReceiptUpload(data, "sample.png")
    result = inspect_upload(upload, settings)
    assert result.sha256 == "1caa0cbfb9e78f87a279cd47d7bdac3be447e369c37f4b15679f4255de65b3d7"
    assert upload.content is data
    assert data == path.read_bytes()
    assert inspect_upload(ReceiptUpload(data), settings) == result
    changed = data[:-1] + bytes([data[-1] ^ 1])
    assert inspect_upload(ReceiptUpload(changed), settings).sha256 != result.sha256
    assert {f.name for f in fields(result)} == {"format", "mime_type", "size_bytes", "sha256"}
    assert result.sha256 not in repr(result)
    with pytest.raises(FrozenInstanceError):
        setattr(result, "size_bytes", 0)  # noqa: B010


def test_private_and_offline(
    settings: AppSettings, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    caplog.set_level(logging.DEBUG)
    payload = PNG + b"CANARY_TRANSACTION"
    filename = "CANARY_FILENAME.png"
    valid = ReceiptUpload(payload, filename)
    invalid = ReceiptUpload(payload, "../" + filename, "CANARY_CREDENTIAL")
    with (
        patch("builtins.open") as builtin_open,
        patch("io.open") as io_open,
        patch("os.open") as os_open,
        patch("socket.socket") as socket,
        patch("socket.getaddrinfo") as dns,
    ):
        result = inspect_upload(valid, settings)
        with pytest.raises(ProcessingError) as caught:
            inspect_upload(invalid, settings)
    for operation in (builtin_open, io_open, os_open, socket, dns):
        operation.assert_not_called()
    error = caught.value
    assert error.public() == ProcessingError(Code.INVALID_DOCUMENT).public()
    assert error.__context__ is error.__cause__ is None
    output = capsys.readouterr()
    rendered = repr((valid, invalid, result, error, error.args, vars(error), error.public()))
    rendered += "".join(traceback.format_exception(error)) + caplog.text + output.out + output.err
    assert "CANARY_" not in rendered
    assert result.sha256 not in rendered
