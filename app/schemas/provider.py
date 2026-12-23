"""Validated structure of untrusted AI claims."""

from typing import Annotated, Self

from pydantic import Field, model_validator
from pydantic_core import PydanticCustomError

from .common import Contract, Limitations
from .enums import DocumentQuality, DocumentType, ReceiptLanguage
from .observation import AIObservation
from .transaction import ExtractedTransaction


class ProviderAnalysis(Contract):
    document_type: DocumentType
    languages: Annotated[tuple[ReceiptLanguage, ...], Field(min_length=1, max_length=3)]
    quality: DocumentQuality
    transaction: ExtractedTransaction | None = Field(default=None, repr=False)
    observations: tuple[AIObservation, ...] = Field(default=(), max_length=32, repr=False)
    limitations: Limitations = Field(default=(), repr=False)

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if len(set(self.languages)) != len(self.languages):
            raise PydanticCustomError("duplicate_language", "duplicate language")
        if ReceiptLanguage.UNKNOWN in self.languages and len(self.languages) != 1:
            raise PydanticCustomError(
                "unknown_language_combined", "unknown language must stand alone"
            )
        if self.transaction is not None and self.document_type != DocumentType.PAYMENT_RECEIPT:
            raise PydanticCustomError(
                "transaction_without_receipt", "transaction requires receipt classification"
            )
        return self
