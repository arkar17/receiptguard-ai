"""Bounded, value-free descriptions of rejected provider output (G5.4).

Only fixed vocabularies leave this module: an envelope reason, the provider's
finish reason from an allowlist, a validation stage and at most eight
(schema path, error kind) pairs. Paths use declared field names only. Unknown
keys, values, messages and indexes are never retained.
"""

from collections.abc import Iterable
from enum import StrEnum
from typing import Any, get_args

from pydantic import BaseModel, ValidationError

from app.schemas.provider import ProviderAnalysis

MAX_ISSUES = 8


class EnvelopeReason(StrEnum):
    EMPTY_BODY = "EMPTY_BODY"
    MALFORMED_ENVELOPE = "MALFORMED_ENVELOPE"
    PROMPT_BLOCKED = "PROMPT_BLOCKED"
    CANDIDATE_COUNT = "CANDIDATE_COUNT"
    CANDIDATE_BLOCKED = "CANDIDATE_BLOCKED"
    FINISH_NOT_STOP = "FINISH_NOT_STOP"
    CONTENT_SHAPE = "CONTENT_SHAPE"
    PART_SHAPE = "PART_SHAPE"


class Stage(StrEnum):
    ENVELOPE = "ENVELOPE"
    SIZE = "SIZE"
    JSON = "JSON"
    SCHEMA = "SCHEMA"


_FINISH = frozenset(
    {
        "STOP",
        "MAX_TOKENS",
        "SAFETY",
        "RECITATION",
        "LANGUAGE",
        "OTHER",
        "BLOCKLIST",
        "PROHIBITED_CONTENT",
        "SPII",
        "MALFORMED_FUNCTION_CALL",
        "IMAGE_SAFETY",
        "UNEXPECTED_TOOL_CALL",
        "FINISH_REASON_UNSPECIFIED",
    }
)

_KINDS = frozenset(
    {
        "missing",
        "extra_forbidden",
        "string_type",
        "string_pattern_mismatch",
        "string_too_long",
        "string_too_short",
        "enum",
        "literal_error",
        "value_error",
        "date_parsing",
        "date_from_datetime_parsing",
        "date_type",
        "time_parsing",
        "time_type",
        "int_type",
        "int_parsing",
        "int_from_float",
        "greater_than_equal",
        "less_than_equal",
        "bool_type",
        "tuple_type",
        "too_long",
        "too_short",
        "model_type",
        "model_attributes_type",
        "dict_type",
        "json_invalid",
        "json_type",
        "decimal_type",
        "decimal_parsing",
        "none_required",
        # G5.6: stable codes for ReceiptGuard's own constraints (no values).
        "duplicate_language",
        "unknown_language_combined",
        "transaction_without_receipt",
        "blank_text",
        "money_format",
        "non_positive_amount",
        "time_offset",
        "time_format",
    }
)


def finish_label(value: object) -> str | None:
    """Return an allowlisted finish reason, OTHER_VALUE or None."""
    if value is None:
        return None
    return value if isinstance(value, str) and value in _FINISH else "OTHER_VALUE"


def _fields(model: type[BaseModel]) -> dict[str, Any]:
    return dict(model.model_fields)


def _child_model(annotation: Any) -> type[BaseModel] | None:
    """Find a nested contract in Optional[...], tuple[...] or Annotated[...]."""
    stack = [annotation]
    while stack:
        item = stack.pop()
        if isinstance(item, type) and issubclass(item, BaseModel):
            return item
        stack.extend(get_args(item))
    return None


def safe_path(location: Iterable[object], root: type[BaseModel] = ProviderAnalysis) -> str:
    """Rebuild a dotted path from declared names. Indexes collapse to []."""
    parts: list[str] = []
    model: type[BaseModel] | None = root
    for item in location:
        if isinstance(item, int):
            if parts and not parts[-1].endswith("[]"):
                parts[-1] += "[]"
            continue
        fields = _fields(model) if model is not None else {}
        if not isinstance(item, str) or item not in fields:
            # Unknown keys or validator tags: never echo model-generated names.
            if model is not None and isinstance(item, str) and item not in fields:
                parts.append("<unknown>")
            break
        parts.append(item)
        model = _child_model(fields[item].annotation)
    return ".".join(parts) or "<root>"


def issues(error: ValidationError) -> tuple[tuple[str, str], ...]:
    """At most MAX_ISSUES unique (path, kind) pairs in Pydantic's order."""
    found: list[tuple[str, str]] = []
    for detail in error.errors(include_url=False, include_input=False, include_context=False):
        kind = detail.get("type")
        pair = (
            safe_path(detail.get("loc", ())),
            kind if isinstance(kind, str) and kind in _KINDS else "other",
        )
        if pair not in found:
            found.append(pair)
        if len(found) == MAX_ISSUES:
            break
    return tuple(found)
