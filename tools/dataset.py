"""G5.1 source recipes and closed, model-independent annotation contract."""

from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal, Self

from app.schemas.common import Contract
from app.schemas.enums import DocumentType
from app.schemas.transaction import ExtractedTransaction
from pydantic import Field, model_validator

ROOT = Path(__file__).resolve().parents[1]
V1_MANIFEST = ROOT / "evaluations/g5.1.json"
V1_OUTPUT = ROOT / "evaluations/generated-g5.1"
MANIFEST = ROOT / "evaluations/g5.1-r1.json"
OUTPUT = ROOT / "evaluations/generated-g5.1-r1"
Language = Literal["en", "my", "mixed"]
Category = Literal["clean", "modified", "low_quality", "non_receipt"]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
MYANMAR = str.maketrans("0123456789", "၀၁၂၃၄၅၆၇၈၉")
LANGUAGES: tuple[Language, ...] = (
    "en",
    "en",
    "en",
    "my",
    "my",
    "my",
    "mixed",
    "mixed",
    "en",
    "en",
    "my",
    "my",
)
HELD_OUT = frozenset({3, 6, 8, 10, 12})
DEGRADED = frozenset({1, 3, 4, 8})
PINNED = "1caa0cbfb9e78f87a279cd47d7bdac3be447e369c37f4b15679f4255de65b3d7"
# The frozen G5.1 annotation fields. Later optional transaction fields (such as the
# extraction-v2 original_amount_line) are deliberately not part of the design.
FIELDS_V1 = (
    "provider_name",
    "sender_name",
    "recipient_name",
    "amount",
    "original_amount_text",
    "currency",
    "original_currency_text",
    "transaction_reference",
    "transaction_date",
    "transaction_time",
    "original_datetime_text",
    "fee",
)
PROVIDERS = (
    "Test Kite",
    "Mock Lilac",
    "Demo Finch",
    "နမူနာ ငွေလွှဲဝန်ဆောင်မှု (က)",
    "နမူနာ ငွေလွှဲဝန်ဆောင်မှု (ခ)",
    "စမ်းသပ်ပန်း",
    "Test Pebble",
    "Demo Clover",
)


class Label(Contract):
    sample_id: str
    family: str
    parent: str | None
    partition: Literal["development", "held_out"]
    category: Category
    language: Language
    document_type: DocumentType
    provenance: Literal["programmatic"]
    quality: Literal["clear", "downsampled_blurred"]
    modification: Literal["amount_patch", "reference_patch"] | None
    transaction: ExtractedTransaction | None
    missing_fields: tuple[str, ...]
    amount_line: str | None
    limitations: tuple[str, ...]


class Sample(Label):
    sha256: Digest
    original_sha256: Digest


def transaction(family: int, modified: bool) -> ExtractedTransaction:
    # Synthetic recipe values are fixed before any rendering or inference.
    amount = (1460, 3825, 21400, 5090, 6975, 8230, 3170, 9250)[family - 1]
    if modified and family % 2:
        amount += 400
    numeral = str(amount).translate(MYANMAR) if family in (4, 6, 8) else f"{amount:,}.00"
    reference = f"00{family:02}000{8 if modified and not family % 2 else 3}"
    # Freeze development dates in the past. Held-out metadata stays at v1.
    when = date(2032 if family in HELD_OUT else 2025, family, family + 10)
    return ExtractedTransaction(
        provider_name=PROVIDERS[family - 1],
        original_amount_text=numeral,
        amount=Decimal(str(amount) if family in (4, 6, 8) else f"{amount}.00"),
        original_currency_text="ကျပ်" if family in (4, 5, 6, 7, 8) else "MMK",
        currency="MMK",
        transaction_reference=None if family == 7 else reference,
        transaction_date=None if family == 2 else when,
        original_datetime_text=None if family == 2 else when.isoformat(),
    )


def recipes() -> Iterator[Label]:
    for number, language in enumerate(LANGUAGES, 1):
        family = f"f{number:02}"
        categories: list[Category] = ["non_receipt"] if number > 8 else ["clean", "modified"]
        if number in DEGRADED:
            categories.append("low_quality")
        for category in categories:
            modified = category == "modified"
            tx = transaction(number, modified) if number <= 8 else None
            line = None
            if tx:
                value, unit = tx.original_amount_text, tx.original_currency_text
                line = f"{unit} {value}" if number in (2, 3) else f"{value} {unit}"
            notes = ["Synthetic layout only. No authenticity or settlement label."]
            if language != "en":
                notes.append("Myanmar language and shaping require human review.")
            if category == "low_quality":
                notes.append("Source values retained. Human readability ungraded.")
            yield Label(
                sample_id=f"{family}-{category}",
                family=family,
                provenance="programmatic",
                partition="held_out" if number in HELD_OUT else "development",
                parent=f"{family}-clean" if modified or category == "low_quality" else None,
                category=category,
                language=language,
                document_type=DocumentType.PAYMENT_RECEIPT if tx else DocumentType.OTHER_DOCUMENT,
                transaction=tx,
                amount_line=line,
                missing_fields=tuple(k for k in FIELDS_V1 if tx is None or getattr(tx, k) is None),
                modification=("amount_patch" if number % 2 else "reference_patch")
                if modified
                else None,
                quality="downsampled_blurred" if category == "low_quality" else "clear",
                limitations=tuple(notes),
            )


class Dataset(Contract):
    version: Literal["G5.1-R1"]
    samples: tuple[Sample, ...]

    @model_validator(mode="after")
    def verify(self) -> Self:
        # Equality with the complete ordered design fixes IDs, split, absences
        # and raw strings. JSON preserves Decimal scale as well as value.
        seen: dict[str, str] = {}
        for sample, expected in zip(self.samples, recipes(), strict=True):
            if sample.model_dump(
                mode="json", exclude={"sha256", "original_sha256"}
            ) != expected.model_dump(mode="json"):
                raise ValueError("annotation differs from frozen design")
            if sample.sha256 in seen.values() or sample.sha256 == PINNED:
                raise ValueError("reused image")
            seen[sample.sample_id] = sample.sha256
            if sample.original_sha256 != seen[sample.parent or sample.sample_id]:
                raise ValueError("source digest mismatch")
        return self

    def verify_files(self, images: dict[str, bytes]) -> None:
        self._verify(self.samples, images)

    def verify_development(self, images: dict[str, bytes]) -> None:
        self._verify(tuple(s for s in self.samples if s.partition == "development"), images)

    @staticmethod
    def _verify(samples: tuple[Sample, ...], images: dict[str, bytes]) -> None:
        if set(images) != {s.sample_id for s in samples}:
            raise ValueError("unexpected image set")
        for s in samples:
            if sha256(images[s.sample_id]).hexdigest() != s.sha256:
                raise ValueError(f"image digest mismatch for {s.sample_id}")


def load() -> Dataset:
    return Dataset.model_validate_json(MANIFEST.read_bytes())
