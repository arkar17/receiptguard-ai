"""Deterministic reading of printed receipt dates (G5.9-R4, date-check-v1).

The printed text is the evidence and the provider's normalized date is only a claim.
Nothing here changes printed text, reads or shifts a clock, or picks an order for an
ambiguous numeric date. A day/month convention applies only when the caller
configured one explicitly for that provider.
"""

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from types import MappingProxyType

from app.schemas.enums import DateCheck
from app.schemas.transaction import ExtractedTransaction
from app.services.amount_text import _TO_ASCII, DigitScript, digit_script

DATE_RULES = "date-check-v1"


class DateConvention(StrEnum):
    DMY = "DD/MM/YYYY"
    MDY = "MM/DD/YYYY"


class DateOutcome(StrEnum):
    RESOLVED = "RESOLVED"
    AMBIGUOUS = "AMBIGUOUS"
    INVALID = "INVALID"
    NOT_FOUND = "NOT_FOUND"  # No text, or no date in a supported form.


@dataclass(frozen=True, slots=True)
class DateReading:
    outcome: DateOutcome
    value: date | None = None


type Conventions = Mapping[str, DateConvention]
# Deliberately empty: one owner-confirmed sample does not establish a provider's format.
NO_CONVENTIONS: Conventions = MappingProxyType({})

_NAMES = [
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
]
_MONTHS = {
    **{name: n for n, name in enumerate(_NAMES, 1)},
    **{name[:3]: n for n, name in enumerate(_NAMES, 1)},
    "sept": 9,
}
_MONTH = "(?P<name>" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")\.?"
_DAY = "(?P<day>[0-9]{1,2})(?:st|nd|rd|th)?"
_YEAR = "(?P<year>[0-9]{4})"
_SEP = r" ?(?P<sep>[-/.]) ?"
_START = r"(?<!\w)(?<![0-9][-/.])"
_END = r"(?!\w)(?![-/.][0-9])"
_ISO_END = rf"(?:(?=T[0-9])|{_END})"


def _pattern(body: str, end: str = _END) -> re.Pattern[str]:
    return re.compile(_START + body + end, re.IGNORECASE)


_YEAR_FIRST = _pattern(
    rf"{_YEAR}{_SEP}(?P<month>[0-9]{{1,2}}) ?(?P=sep) ?(?P<day>[0-9]{{1,2}})", _ISO_END
)
_NAMED = (
    _pattern(rf"{_DAY}[ ,./-]{{0,3}}{_MONTH}[ ,./-]{{0,3}}{_YEAR}"),
    _pattern(rf"{_MONTH}[ ./-]{{0,3}}{_DAY}[ ,./-]{{1,3}}{_YEAR}"),
    _pattern(rf"{_YEAR}[ ,./-]{{0,3}}{_MONTH}[ ./-]{{0,3}}{_DAY}"),
)
_NUMERIC = _pattern(rf"(?P<a>[0-9]{{1,2}}){_SEP}(?P<b>[0-9]{{1,2}}) ?(?P=sep) ?{_YEAR}")
_SHORT_YEAR = _pattern(
    rf"(?P<a>[0-9]{{1,2}}){_SEP}(?P<b>[0-9]{{1,2}}) ?(?P=sep) ?(?P<year>[0-9]{{2}})"
)


def _calendar(year: int, month: int, day: int) -> set[date]:
    try:
        return {date(year, month, day)}
    except ValueError:
        return set()


def _orders(match: re.Match[str], convention: DateConvention | None) -> set[date]:
    year, a, b = int(match["year"]), int(match["a"]), int(match["b"])
    found: set[date] = set()
    if convention is not DateConvention.MDY:
        found |= _calendar(year, b, a)
    if convention is not DateConvention.DMY:
        found |= _calendar(year, a, b)
    return found


def read_date(text: str | None, convention: DateConvention | None = None) -> DateReading:
    """Read one printed date. Numeric day/month order is never guessed."""
    if not text:
        return DateReading(DateOutcome.NOT_FOUND)
    source = " ".join(unicodedata.normalize("NFC", text).split())
    ascii_text = source.translate(_TO_ASCII)  # One-to-one, so match spans fit source too.
    readings: list[tuple[re.Match[str], set[date]]] = [
        (m, _calendar(int(m["year"]), int(m["month"]), int(m["day"])))
        for m in _YEAR_FIRST.finditer(ascii_text)
    ]
    for pattern in _NAMED:
        readings += [
            (m, _calendar(int(m["year"]), _MONTHS[m["name"].lower()], int(m["day"])))
            for m in pattern.finditer(ascii_text)
        ]
    readings += [(m, _orders(m, convention)) for m in _NUMERIC.finditer(ascii_text)]
    if not readings:
        # Neither the century nor, usually, the order is printed.
        short = any(_orders(m, None) for m in _SHORT_YEAR.finditer(ascii_text))
        return DateReading(DateOutcome.AMBIGUOUS if short else DateOutcome.NOT_FOUND)
    if any(digit_script(source[slice(*m.span())]) is DigitScript.MIXED for m, _ in readings):
        return DateReading(DateOutcome.AMBIGUOUS)
    if any(not dates for _, dates in readings):
        return DateReading(DateOutcome.INVALID)
    values = set().union(*(dates for _, dates in readings))
    if len(values) != 1:
        return DateReading(DateOutcome.AMBIGUOUS)
    return DateReading(DateOutcome.RESOLVED, values.pop())


def _key(provider: str) -> str:
    return "".join(provider.casefold().split())


def convention_for(provider: str | None, conventions: Conventions) -> DateConvention | None:
    """Exact provider match, ignoring case and spacing. No partial or fuzzy matching."""
    if provider is None:
        return None
    return {_key(name): order for name, order in conventions.items()}.get(_key(provider))


def check_date(
    tx: ExtractedTransaction | None, conventions: Conventions = NO_CONVENTIONS
) -> DateCheck:
    """Compare the printed date with the provider's normalized date."""
    if tx is None:
        return DateCheck.NOT_CHECKED
    reading = read_date(tx.original_datetime_text, convention_for(tx.provider_name, conventions))
    if reading.outcome is DateOutcome.AMBIGUOUS:
        return DateCheck.AMBIGUOUS
    if reading.outcome is DateOutcome.INVALID:
        return DateCheck.INVALID
    if tx.transaction_date is None:
        return DateCheck.NOT_CHECKED
    if reading.outcome is DateOutcome.NOT_FOUND:
        return DateCheck.UNCONFIRMED
    return DateCheck.CONSISTENT if reading.value == tx.transaction_date else DateCheck.CONFLICT


def withhold_uncertain(
    tx: ExtractedTransaction | None, check: DateCheck
) -> ExtractedTransaction | None:
    """Drop a normalized date that the printed text contradicts or cannot settle.

    The original text and clock, including any explicit offset, stay untouched. The
    date is never replaced with a locally computed one.
    """
    if tx is None or check not in (DateCheck.AMBIGUOUS, DateCheck.CONFLICT, DateCheck.INVALID):
        return tx
    return tx.model_copy(update={"transaction_date": None})
