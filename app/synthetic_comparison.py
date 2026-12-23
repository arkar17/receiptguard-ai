"""Diagnostics for the pinned English sample. Never format arbitrary model prose."""

from dataclasses import dataclass, field
from datetime import date, time
from decimal import Decimal
from enum import StrEnum

from app.schemas.enums import DocumentQuality, DocumentType
from app.schemas.provider import ProviderAnalysis

type Value = str | Decimal | date | time | tuple[str, ...] | None
AMOUNT = Decimal("1250.00")


class Kind(StrEnum):
    CLASSIFICATION = "CLASSIFICATION"
    LANGUAGES = "LANGUAGES"
    READABILITY = "READABILITY"
    NUMERIC = "NUMERIC"
    TRANSCRIPTION = "TRANSCRIPTION"
    CURRENCY = "CURRENCY"
    REFERENCE = "REFERENCE"
    DATE = "DATE"
    ABSENCE = "ABSENCE"


@dataclass(frozen=True, slots=True)
class Comparison:
    name: str
    kind: Kind
    expected: Value
    actual: Value = field(repr=False)

    @property
    def reason(self) -> str | None:
        if self.actual is None:
            return None if self.expected is None else "MISSING_EXPECTED"
        if self.expected is None:
            return "UNEXPECTED_POPULATED"
        if isinstance(self.expected, tuple) and isinstance(self.actual, tuple):
            matches = set(self.actual) == set(self.expected)
        else:
            matches = self.actual == self.expected
        return None if matches else f"{self.kind}_MISMATCH"

    def render(self) -> dict[str, object]:
        # Permit typed values and a finite set of sample spellings. No free text.
        value = self.actual
        if value is not None and (
            self.kind == Kind.ABSENCE
            or (
                isinstance(value, str)
                and not isinstance(value, (DocumentType, DocumentQuality))
                and value not in _SPELLINGS.get(self.name, ())
            )
        ):
            value = "[WITHHELD]"
        expected = self.expected
        if isinstance(expected, (Decimal, date, time)):
            expected = str(expected)
        if isinstance(value, (Decimal, date, time)):
            value = str(value)
        return {
            "field": self.name,
            "comparison": self.kind,
            "expected": expected,
            "actual": value,
            "match": self.reason is None,
            "reason": self.reason,
        }


_SPELLINGS = {
    "original_amount_text": ("1,250.00", "1250.00", "1,250", "1250", "1,250.00 MMK"),
    "original_currency_text": ("MMK", "mmk", "Ks"),
    "currency": ("MMK",),
    "transaction_reference": ("000TEST42", "00TEST42", "0TEST42", "TEST42"),
}


def legacy_outcome(result: ProviderAnalysis) -> str:
    """Frozen G2.1-R comparison, independent of the diagnostic totals."""
    tx = result.transaction
    matches = (
        result.document_type == "PAYMENT_RECEIPT"
        and result.languages == ("ENGLISH",)
        and result.quality == "READABLE"
        and tx is not None
        and tx.original_amount_text == "1,250.00"
        and str(tx.amount) == "1250.00"
        and tx.original_currency_text == tx.currency == "MMK"
        and tx.transaction_reference == "000TEST42"
        and str(tx.transaction_date) == "2026-01-15"
    )
    return "SAMPLE_FIELDS_MATCH" if matches else "SAMPLE_FIELDS_DIFFER"


def compare_sample(result: ProviderAnalysis) -> dict[str, object]:
    tx = result.transaction
    amount = tx.amount if tx else None
    fields = (
        Comparison("document_type", Kind.CLASSIFICATION, "PAYMENT_RECEIPT", result.document_type),
        Comparison("languages", Kind.LANGUAGES, ("ENGLISH",), result.languages),
        Comparison("quality", Kind.READABILITY, "READABLE", result.quality),
        Comparison("amount", Kind.NUMERIC, AMOUNT, amount),
        Comparison(
            "original_amount_text",
            Kind.TRANSCRIPTION,
            "1,250.00",
            tx.original_amount_text if tx else None,
        ),
        Comparison(
            "original_currency_text",
            Kind.TRANSCRIPTION,
            "MMK",
            tx.original_currency_text if tx else None,
        ),
        Comparison("currency", Kind.CURRENCY, "MMK", tx.currency if tx else None),
        Comparison(
            "transaction_reference",
            Kind.REFERENCE,
            "000TEST42",
            tx.transaction_reference if tx else None,
        ),
        Comparison(
            "transaction_date", Kind.DATE, date(2026, 1, 15), tx.transaction_date if tx else None
        ),
        Comparison("provider_name", Kind.ABSENCE, None, tx.provider_name if tx else None),
        Comparison("sender_name", Kind.ABSENCE, None, tx.sender_name if tx else None),
        Comparison("recipient_name", Kind.ABSENCE, None, tx.recipient_name if tx else None),
        Comparison("transaction_time", Kind.ABSENCE, None, tx.transaction_time if tx else None),
        Comparison("fee", Kind.ABSENCE, None, tx.fee if tx else None),
    )
    results = {item.name: item.reason is None for item in fields}
    mismatches = [item for item in fields if not results[item.name]]
    missing = [item.name for item in mismatches if item.actual is None]
    unexpected = [item.name for item in mismatches if item.expected is None]
    return {
        "fields": [item.render() for item in fields],
        "total": len(fields),
        "matched": len(fields) - len(mismatches),
        "mismatched": len(mismatches),
        "missing": missing,
        "unexpected": unexpected,
        "classification_match": results["document_type"],
        "language_match": results["languages"],
        "readability_match": results["quality"],
        "presence_match": not missing and not unexpected,
        "numeric_match": amount == AMOUNT,
        "scale_match": amount.as_tuple().exponent == AMOUNT.as_tuple().exponent
        if amount is not None
        else None,
        "representation_match": str(amount) == str(AMOUNT),
        "transcription_match": all(
            item.reason is None for item in fields if item.kind == Kind.TRANSCRIPTION
        ),
        "original_comparison": legacy_outcome(result),
    }
