"""Deterministic comparison of printed amount text with the normalized amount (G5.4).

Nothing here alters stored values or fills missing fields. The check only reports
whether the provider's transcription and its normalized Decimal agree, so that a
harmless currency-boundary or digit-script difference is never treated as
evidence of editing, while a genuine value conflict blocks a decisive outcome.
"""

import re
import unicodedata
from decimal import Decimal
from enum import StrEnum

from app.schemas.enums import AmountCheck
from app.schemas.transaction import ExtractedTransaction

_MYANMAR = "".join(chr(0x1040 + n) for n in range(10))
_TO_ASCII = str.maketrans(_MYANMAR, "0123456789")
_DIGIT = "[0-9\u1040-\u1049]"
_NUMBER = re.compile(
    rf"(?P<int>{_DIGIT}{{1,3}}(?:,{_DIGIT}{{3}})+|{_DIGIT}{{1,18}})(?:\.(?P<frac>{_DIGIT}{{1,6}}))?"
)
# Myanmar letter WA (U+101D) is visually identical to Myanmar digit zero.
_LOOKALIKE = "\u101d"


class DigitScript(StrEnum):
    ASCII = "ASCII"
    MYANMAR = "MYANMAR"
    MIXED = "MIXED"
    NONE = "NONE"


def digit_script(text: str) -> DigitScript:
    ascii_digits = any("0" <= c <= "9" for c in text)
    myanmar_digits = any(c in _MYANMAR for c in text)
    if ascii_digits and myanmar_digits:
        return DigitScript.MIXED
    if myanmar_digits:
        return DigitScript.MYANMAR
    return DigitScript.ASCII if ascii_digits else DigitScript.NONE


def _compact(text: str) -> str:
    return "".join(unicodedata.normalize("NFC", text).split())


def read_number(text: str) -> tuple[Decimal, bool] | None:
    """Return (value with printed scale, has_other_text) for exactly one number span."""
    compact = _compact(text)
    if _LOOKALIKE in compact or digit_script(compact) is DigitScript.MIXED:
        return None
    matches = list(_NUMBER.finditer(compact))
    if len(matches) != 1:
        return None
    match = matches[0]
    integer = match.group("int").replace(",", "").translate(_TO_ASCII)
    fraction = (match.group("frac") or "").translate(_TO_ASCII)
    value = Decimal(f"{integer}.{fraction}" if fraction else integer)
    return value, match.span() != (0, len(compact))


def check_amount(tx: ExtractedTransaction | None) -> AmountCheck:
    """Compare number-only text, the full span and the normalized amount."""
    if tx is None or tx.amount is None or tx.original_amount_text is None:
        return AmountCheck.NOT_CHECKED
    if tx.original_amount_line is not None and _compact(tx.original_amount_text) not in _compact(
        tx.original_amount_line
    ):
        return AmountCheck.LINE_CONFLICT
    reading = read_number(tx.original_amount_text)
    if reading is None:
        return AmountCheck.AMBIGUOUS
    value, extra = reading
    if value != tx.amount:
        return AmountCheck.VALUE_CONFLICT
    if value.as_tuple().exponent != tx.amount.as_tuple().exponent:
        return AmountCheck.SCALE_DIFFERENCE
    return AmountCheck.CURRENCY_BOUNDARY if extra else AmountCheck.CONSISTENT
