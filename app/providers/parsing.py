"""Bounded validation of raw adapter output before any lossy JSON decoding."""

import json
from collections.abc import Callable
from typing import Never

from pydantic import ValidationError

from app.errors import ProcessingError, ProcessingErrorCode
from app.providers.validation_diagnostics import Stage, issues
from app.schemas.provider import ProviderAnalysis

type Sink = Callable[[Stage, tuple[tuple[str, str], ...]], None]

MAX_RESPONSE_BYTES = 128 * 1024
MAX_JSON_DEPTH = 16


def _check_depth(text: str) -> None:
    """Count open containers outside strings. Leave syntax checks to json.loads."""
    depth = 0
    quoted = escaped = False
    for char in text:
        if escaped:
            escaped = False
        elif quoted and char == "\\":
            escaped = True
        elif char == '"':
            quoted = not quoted
        elif not quoted:
            if char in "[{":
                depth += 1
                if depth > MAX_JSON_DEPTH:
                    raise ValueError("Excessive JSON depth")
            elif char in "]}":
                depth -= 1


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    obj: dict[str, object] = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("Duplicate JSON key")
        obj[key] = value
    return obj


def _reject_constant(_token: str) -> Never:
    raise ValueError("Invalid JSON constant")


def checked_json_object(text: str) -> dict[str, object]:
    """Check an already byte-bounded JSON envelope without collapsing duplicate keys."""
    _check_depth(text)
    obj = json.loads(text, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
    if not isinstance(obj, dict):
        raise ValueError("Expected JSON object")
    return obj


def _parse(raw: str | bytes, sink: Sink | None, local_clock_only: bool) -> ProviderAnalysis:
    if type(raw) not in (str, bytes) or not raw:
        raise ValueError("Invalid response type or length")
    # Each Unicode code point costs at least one UTF-8 byte. Bound encoding work first.
    if len(raw) > MAX_RESPONSE_BYTES or (
        isinstance(raw, str) and not raw.isascii() and len(raw.encode("utf-8")) > MAX_RESPONSE_BYTES
    ):
        if sink is not None:
            sink(Stage.SIZE, ())
        raise ProcessingError(ProcessingErrorCode.PROVIDER_RESPONSE_TOO_LARGE)
    stage = Stage.JSON
    try:
        text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
        checked_json_object(text)
        stage = Stage.SCHEMA
        # Preserve strict JSON forms for enums, tuples, dates and decimal strings.
        return ProviderAnalysis.model_validate_json(
            text, context="local_clock_only" if local_clock_only else None
        )
    except ValidationError as error:
        if sink is not None:
            # Invalid JSON detected by Pydantic is still a schema-stage rejection here.
            sink(stage, issues(error))
        raise
    except (ValueError, RecursionError):
        if sink is not None:
            sink(stage, ())
        raise


def parse_provider_response(
    raw: str | bytes, sink: Sink | None = None, *, local_clock_only: bool = False
) -> ProviderAnalysis:
    """Validate one complete JSON object and detach sensitive decoder exceptions.

    The optional sink receives only a fixed stage and value-free (path, kind) pairs.
    It never changes the outcome: rejected output stays INVALID_PROVIDER_OUTPUT.
    """
    try:
        return _parse(raw, sink, local_clock_only)
    except ProcessingError as error:
        code = error.code
    except (ValueError, RecursionError):
        # Includes UnicodeError, JSONDecodeError and Pydantic ValidationError.
        code = ProcessingErrorCode.INVALID_PROVIDER_OUTPUT
    raise ProcessingError(code)
