"""Visible text and independently optional normalized fields."""

import re
from datetime import date, time, timedelta, timezone
from decimal import Decimal
from typing import Annotated

from pydantic import BeforeValidator, Field, ValidationInfo, field_validator
from pydantic_core import PydanticCustomError

from .common import Contract, Text

Label = Annotated[Text, Field(max_length=128)]
RawText = Annotated[Text, Field(max_length=256)]
_AMOUNT = r"^(0|[1-9][0-9]{0,17})(\.[0-9]{1,6})?$"
DecimalString = Annotated[str, Field(max_length=25, pattern=_AMOUNT)]


def _money(value: object) -> Decimal:
    if isinstance(value, str) and len(value) <= 25 and re.fullmatch(_AMOUNT, value):
        return Decimal(value)
    if isinstance(value, Decimal) and value.is_finite():
        # Check the exponent before any fixed-point expansion, even for zero.
        exponent = value.as_tuple().exponent
        if (
            isinstance(exponent, int)
            and -6 <= exponent <= 0
            and not value.is_signed()
            and value.adjusted() < 18
        ):
            return value
    raise PydanticCustomError(
        "money_format", "expected unsigned fixed-point money within 18+6 digits"
    )


Money = Annotated[Decimal, BeforeValidator(_money, json_schema_input_type=DecimalString)]


class ExtractedTransaction(Contract):
    provider_name: Label | None = Field(default=None, repr=False)
    sender_name: Label | None = Field(default=None, repr=False)
    recipient_name: Label | None = Field(default=None, repr=False)
    amount: Money | None = Field(default=None, repr=False)
    original_amount_text: RawText | None = Field(default=None, repr=False)
    # Extraction-v2: the complete visible amount span, including any currency marker.
    # Extraction-v1 never offers this field, so v1 output and schemas are unchanged.
    original_amount_line: RawText | None = Field(default=None, repr=False)
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")] | None = Field(default=None, repr=False)
    original_currency_text: Label | None = Field(default=None, repr=False)
    transaction_reference: Label | None = Field(default=None, repr=False)
    transaction_date: date | None = Field(default=None, repr=False)
    transaction_time: time | None = Field(default=None, repr=False)
    original_datetime_text: RawText | None = Field(default=None, repr=False)
    fee: Money | None = Field(default=None, repr=False)

    @field_validator("amount")
    @classmethod
    def positive_payment(cls, value: Decimal | None) -> Decimal | None:
        if value is not None and value.is_zero():
            raise PydanticCustomError("non_positive_amount", "payment must be positive")
        return value

    @field_validator("transaction_time", mode="before")
    @classmethod
    def clock_time(cls, value: object, info: ValidationInfo) -> time | None:
        """Keep the wall clock and explicit fixed offset. Never infer or convert a zone."""
        if value is None:
            return None
        if isinstance(value, str):
            # fromisoformat alone accepts compact forms and normalizes offset minutes >= 60.
            if not re.fullmatch(
                r"[0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]{1,6})?)?"
                r"(?:Z|[+-](?:0[0-9]|1[0-3]):[0-5][0-9]|[+-]14:00)?",
                value,
            ) or value.endswith("-00:00"):
                raise PydanticCustomError("time_format", "invalid clock or offset syntax")
            value = time.fromisoformat(value)
        if isinstance(value, time) and not value.fold:
            if value.tzinfo is None:
                return value
            if isinstance(value.tzinfo, timezone) and info.context != "local_clock_only":
                offset = value.utcoffset()
                if (
                    offset is not None
                    and abs(offset) <= timedelta(hours=14)
                    and offset % timedelta(minutes=1) == timedelta(0)
                ):
                    return value
        raise PydanticCustomError("time_offset", "unsupported clock offset")
