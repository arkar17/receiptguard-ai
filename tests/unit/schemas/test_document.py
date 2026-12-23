from uuid import UUID

import pytest
from app.schemas.document import ReceiptDocument
from app.schemas.enums import DocumentFormat
from pydantic import ValidationError


def test_format_is_only_declared() -> None:
    doc = ReceiptDocument(format=DocumentFormat.PDF, content=b"abc\x00")
    assert doc.document_id.version == 4
    assert doc.size_bytes == doc.metadata().size_bytes == 4
    with pytest.raises(ValidationError, match="frozen_instance"):
        setattr(doc, "content", b"new")  # noqa: B010


@pytest.mark.parametrize(
    "change",
    [
        {"content": b""},
        {"content": "abc"},
        {"content": bytearray(b"abc")},
        {"document_id": "user.pdf"},
        {"document_id": UUID(int=0)},
        {"size_bytes": 2},
        {"format": "JPEG"},
        {"filename": "receipt.jpg"},
    ],
)
def test_invalid_envelope(change: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        ReceiptDocument.model_validate({"content": b"abc", "format": DocumentFormat.JPEG, **change})


def test_no_json_bytes_input() -> None:
    with pytest.raises(ValidationError, match="in-memory bytes"):
        ReceiptDocument.model_validate_json('{"format":"PNG","content":"abc"}')
