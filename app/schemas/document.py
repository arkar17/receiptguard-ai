"""Internal in-memory envelope. Format is a declaration only."""

from uuid import uuid4

from pydantic import UUID4, Field, field_validator

from .common import Contract
from .enums import DocumentFormat


class DocumentMetadata(Contract):
    document_id: UUID4
    format: DocumentFormat
    size_bytes: int = Field(gt=0)


class ReceiptDocument(Contract):
    document_id: UUID4 = Field(default_factory=uuid4)
    format: DocumentFormat
    content: bytes = Field(min_length=1, repr=False, exclude=True)

    @field_validator("content", mode="before")
    @classmethod
    def require_bytes(cls, value: object) -> bytes:
        if not isinstance(value, bytes):
            raise ValueError("in-memory bytes required")
        return value

    @property
    def size_bytes(self) -> int:
        return len(self.content)

    def metadata(self) -> DocumentMetadata:
        return DocumentMetadata(
            document_id=self.document_id, format=self.format, size_bytes=self.size_bytes
        )
