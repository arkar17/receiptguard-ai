"""Regression tests for G1.1-R1 (findings R-01 and R-03).

``load_settings()`` must convert configuration failures into a sanitised
``ConfigurationError`` that does not retain the underlying exception, whose raw
data (e.g. ``ValidationError.errors()``) can contain secrets.

All values are synthetic canaries. Tests marked SIMULATED use a test seam
because no natural trigger exists with the current settings fields.
"""

from __future__ import annotations

import io
import json
import logging
import os
import sys
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import NoReturn

import app.config
import pytest
from app.config import (
    UNRECOGNISED_SETTING,
    AppSettings,
    ConfigurationError,
    MissingCredentialError,
    load_settings,
)
from pydantic import ValidationError
from pydantic_settings import SettingsError

CANARY = "canary-synth-7f3e9a2b"  # synthetic; never a real credential

SENSITIVE_SOURCE_TYPES = (ValidationError, SettingsError, UnicodeDecodeError, OSError)


def _contains_canary(value: object) -> bool:
    # Case-insensitive: some validators upper/lower-case input before failing.
    return CANARY.lower() in str(value).lower()


def _exception_chain(error: BaseException) -> list[BaseException]:
    chain: list[BaseException] = []
    current: BaseException | None = error
    while current is not None and current not in chain:
        chain.append(current)
        current = current.__cause__ or current.__context__
    return chain


def _logged_exception_output(error: BaseException) -> str:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    logger = logging.getLogger("tests.config_error_safety")
    logger.addHandler(handler)
    logger.propagate = False
    try:
        try:
            raise error
        except ConfigurationError:
            logger.exception("Configuration could not be loaded")
    finally:
        logger.removeHandler(handler)
        logger.propagate = True
    return stream.getvalue()


def assert_sanitised(error: ConfigurationError, *, standalone: bool = True) -> None:
    """Assert no canary and no underlying settings exception is reachable."""
    assert error.__cause__ is None
    if standalone:
        assert error.__context__ is None
    # Not relying on `raise ... from None` display suppression.
    assert error.__suppress_context__ is False
    for linked in _exception_chain(error)[1:]:
        assert not isinstance(linked, SENSITIVE_SOURCE_TYPES)
    # The only state stored on the error is the sanitised problem tuple.
    assert set(vars(error)) == {"problems"}
    assert isinstance(error.problems, tuple)
    assert all(isinstance(problem, str) for problem in error.problems)
    for rendered in (
        str(error),
        repr(error),
        repr(error.args),
        repr(error.problems),
        "".join(traceback.format_exception(error)),
        _logged_exception_output(error),
    ):
        assert not _contains_canary(rendered)


# --------------------------------------------------------------------------- R-01


@pytest.mark.parametrize(
    ("env", "dotenv", "expected_label"),
    [
        pytest.param({"MAX_FILE_SIZE_MB": CANARY}, None, "MAX_FILE_SIZE_MB", id="secret-in-int"),
        pytest.param({"APP_ENV": CANARY}, None, "APP_ENV", id="secret-in-app-env"),
        pytest.param({"LOG_LEVEL": CANARY}, None, "LOG_LEVEL", id="secret-in-log-level"),
        pytest.param(
            {"ALLOWED_TELEGRAM_USER_IDS": CANARY},
            None,
            "ALLOWED_TELEGRAM_USER_IDS",
            id="ids-not-json",
        ),
        pytest.param(
            {"ALLOWED_TELEGRAM_USER_IDS": f'["{CANARY}"'},
            None,
            "ALLOWED_TELEGRAM_USER_IDS",
            id="ids-truncated-json",
        ),
        pytest.param(
            {"ALLOWED_TELEGRAM_USER_IDS": json.dumps([123, CANARY])},
            None,
            "ALLOWED_TELEGRAM_USER_IDS[1]",
            id="secret-inside-id-list",
        ),
        pytest.param(
            {}, f"TELEGRAM_BOT_TOKN={CANARY}\n", UNRECOGNISED_SETTING, id="unknown-key-secret-value"
        ),
        pytest.param({}, f"{CANARY}=1\n", UNRECOGNISED_SETTING, id="unknown-key-name-is-secret"),
    ],
)
def test_validation_failures_are_sanitised_and_unchained(
    monkeypatch: pytest.MonkeyPatch,
    isolated_environment: Path,
    env: dict[str, str],
    dotenv: str | None,
    expected_label: str,
) -> None:
    # Valid credentials are also present to prove they never leak alongside.
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", CANARY)
    monkeypatch.setenv("GEMINI_API_KEY", CANARY)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    if dotenv is not None:
        (isolated_environment / ".env").write_text(dotenv, encoding="utf-8")

    with pytest.raises(ConfigurationError) as exc_info:
        load_settings()

    assert_sanitised(exc_info.value)
    assert any(problem.startswith(f"{expected_label}:") for problem in exc_info.value.problems)


def test_regression_old_pattern_would_have_retained_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Documents R-01: `raise ... from None` inside the handler keeps __context__."""
    monkeypatch.setenv("LOG_LEVEL", CANARY)

    def old_pattern() -> NoReturn:
        try:
            AppSettings()
        except ValidationError:
            raise ConfigurationError(["LOG_LEVEL: invalid"]) from None
        raise AssertionError("unreachable")

    with pytest.raises(ConfigurationError) as old:
        old_pattern()
    with pytest.raises(ConfigurationError) as new:
        load_settings()

    assert isinstance(old.value.__context__, ValidationError)
    assert _contains_canary(old.value.__context__.json())
    assert new.value.__context__ is None


def test_nested_handler_context_is_caller_owned_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAX_PDF_PAGES", CANARY)
    caller_error = RuntimeError("caller-owned failure")

    try:
        raise caller_error
    except RuntimeError:
        with pytest.raises(ConfigurationError) as exc_info:
            load_settings()

    error = exc_info.value
    # Python attaches the exception the *caller* was handling; nothing from settings.
    assert error.__context__ is caller_error
    assert_sanitised(error, standalone=False)


def test_missing_integration_credentials_are_sanitised() -> None:
    settings = load_settings()

    for accessor, name in (
        (settings.require_telegram_bot_token, "TELEGRAM_BOT_TOKEN"),
        (settings.require_gemini_api_key, "GEMINI_API_KEY"),
    ):
        with pytest.raises(MissingCredentialError) as exc_info:
            accessor()
        assert exc_info.value.__cause__ is None
        assert exc_info.value.__context__ is None
        assert str(exc_info.value) == f"Required credential {name} is not configured."


def test_unrecognised_settings_label_never_echoes_key(isolated_environment: Path) -> None:
    (isolated_environment / ".env").write_text("MAX_PDF_PAGES=3\nSOME_TYPO=1\n", encoding="utf-8")

    with pytest.raises(ConfigurationError) as exc_info:
        load_settings()

    assert exc_info.value.problems == (f"{UNRECOGNISED_SETTING}: Extra inputs are not permitted",)


# --------------------------------------------------------------------------- R-03


def test_invalid_utf8_env_file_is_sanitised(isolated_environment: Path) -> None:
    """Naturally reproduced failure (no test seam)."""
    (isolated_environment / ".env").write_bytes(b"GEMINI_API_KEY=" + CANARY.encode() + b"\xff\n")

    with pytest.raises(ConfigurationError) as exc_info:
        load_settings()

    assert exc_info.value.problems == ("Configuration file is not valid UTF-8",)
    assert_sanitised(exc_info.value)


@pytest.mark.skipif(
    sys.platform == "win32" or os.geteuid() == 0,
    reason="file permission bits cannot make a file unreadable for root or on Windows",
)
def test_unreadable_env_file_is_sanitised(isolated_environment: Path) -> None:
    """Naturally reproduced failure: the OS denies reading .env."""
    env_file = isolated_environment / ".env"
    env_file.write_text(f"GEMINI_API_KEY={CANARY}\n", encoding="utf-8")
    env_file.chmod(0)
    try:
        with pytest.raises(ConfigurationError) as exc_info:
            load_settings()
    finally:
        env_file.chmod(0o600)

    assert exc_info.value.problems == ("Configuration file could not be read",)
    assert_sanitised(exc_info.value)
    assert str(isolated_environment) not in str(exc_info.value)


def _raiser(error: BaseException) -> Callable[..., NoReturn]:
    def raise_error(*_args: object, **_kwargs: object) -> NoReturn:
        raise error

    return raise_error


@pytest.mark.parametrize(
    ("simulated", "expected_problem"),
    [
        pytest.param(
            SettingsError(
                f'error parsing value for field "x" from source "EnvSettingsSource" {CANARY}'
            ),
            "Configuration source could not be parsed",
            id="settings-error",
        ),
        pytest.param(
            PermissionError(13, "Permission denied", f"/Users/someone/{CANARY}/.env"),
            "Configuration file could not be read",
            id="os-error-with-path",
        ),
    ],
)
def test_simulated_source_failures_are_sanitised(
    monkeypatch: pytest.MonkeyPatch, simulated: Exception, expected_problem: str
) -> None:
    """SIMULATED: no natural SettingsError trigger exists for the current fields."""
    monkeypatch.setattr(app.config, "AppSettings", _raiser(simulated))

    with pytest.raises(ConfigurationError) as exc_info:
        load_settings()

    assert exc_info.value.problems == (expected_problem,)
    assert_sanitised(exc_info.value)
    assert "/Users/" not in str(exc_info.value)


def test_unexpected_programming_errors_are_not_masked(monkeypatch: pytest.MonkeyPatch) -> None:
    """SIMULATED: a bug must surface as itself, not as a configuration error."""
    monkeypatch.setattr(app.config, "AppSettings", _raiser(TypeError("programming defect")))

    with pytest.raises(TypeError, match="programming defect"):
        load_settings()
