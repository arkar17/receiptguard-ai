"""Tests for app.config.AppSettings.

All credentials below are synthetic and exist only to prove they are masked.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from app.config import (
    BYTES_PER_MIB,
    AppEnvironment,
    AppSettings,
    MissingCredentialError,
    load_settings,
)
from pydantic import SecretStr, ValidationError

FAKE_TELEGRAM_TOKEN = "123456789:SYNTHETIC-telegram-token-for-tests-only"
FAKE_GEMINI_KEY = "SYNTHETIC-gemini-key-for-tests-only-abcdef"
CONFIG_ENV_VARS = frozenset(name.upper() for name in AppSettings.model_fields)


def load(**kwargs: object) -> AppSettings:
    """Construct settings with an explicit (possibly missing) .env file."""
    return AppSettings(**kwargs)  # type: ignore[arg-type]


# --------------------------------------------------------------------------- defaults


def test_defaults_without_any_configuration() -> None:
    settings = AppSettings()

    assert settings.app_env is AppEnvironment.DEVELOPMENT
    assert settings.log_level == "INFO"
    assert settings.telegram_bot_token is None
    assert settings.gemini_api_key is None
    assert settings.allowed_telegram_user_ids == ()
    assert settings.max_file_size_mb == 10
    assert settings.max_pdf_pages == 5
    assert settings.max_concurrent_analyses == 3


def test_max_file_size_bytes_uses_mebibytes() -> None:
    assert BYTES_PER_MIB == 1_048_576
    assert AppSettings().max_file_size_bytes == 10 * 1_048_576


def test_settings_are_immutable() -> None:
    settings = AppSettings()
    with pytest.raises(ValidationError):
        settings.max_pdf_pages = 99  # type: ignore[misc]


# --------------------------------------------------------------------------- sources


def test_environment_variables_override_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("LOG_LEVEL", "warning")
    monkeypatch.setenv("ALLOWED_TELEGRAM_USER_IDS", "[111, 222]")
    monkeypatch.setenv("MAX_FILE_SIZE_MB", "15")
    monkeypatch.setenv("MAX_PDF_PAGES", "2")
    monkeypatch.setenv("MAX_CONCURRENT_ANALYSES", "1")

    settings = AppSettings()

    assert settings.app_env is AppEnvironment.PRODUCTION
    assert settings.log_level == "WARNING"
    assert settings.allowed_telegram_user_ids == (111, 222)
    assert settings.max_file_size_mb == 15
    assert settings.max_pdf_pages == 2
    assert settings.max_concurrent_analyses == 1


def test_dotenv_file_is_loaded_from_working_directory(isolated_environment: Path) -> None:
    (isolated_environment / ".env").write_text(
        f"APP_ENV=test\nMAX_PDF_PAGES=3\nTELEGRAM_BOT_TOKEN={FAKE_TELEGRAM_TOKEN}\n",
        encoding="utf-8",
    )

    settings = AppSettings()

    assert settings.app_env is AppEnvironment.TEST
    assert settings.max_pdf_pages == 3
    assert settings.telegram_bot_token is not None
    assert settings.telegram_bot_token.get_secret_value() == FAKE_TELEGRAM_TOKEN


def test_explicit_env_file_path(tmp_path: Path) -> None:
    custom = tmp_path / "custom.env"
    custom.write_text("MAX_CONCURRENT_ANALYSES=7\n", encoding="utf-8")

    assert load(_env_file=custom).max_concurrent_analyses == 7


def test_environment_variable_takes_precedence_over_dotenv(
    isolated_environment: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (isolated_environment / ".env").write_text("MAX_PDF_PAGES=3\n", encoding="utf-8")
    monkeypatch.setenv("MAX_PDF_PAGES", "4")

    assert AppSettings().max_pdf_pages == 4


def test_dotenv_can_be_disabled(isolated_environment: Path) -> None:
    (isolated_environment / ".env").write_text("MAX_PDF_PAGES=3\n", encoding="utf-8")

    assert load(_env_file=None).max_pdf_pages == 5


def test_unknown_key_in_dotenv_is_rejected(isolated_environment: Path) -> None:
    (isolated_environment / ".env").write_text(
        f"TELEGRAM_BOT_TOKN={FAKE_TELEGRAM_TOKEN}\n", encoding="utf-8"
    )

    with pytest.raises(ValidationError) as exc_info:
        AppSettings()

    assert FAKE_TELEGRAM_TOKEN not in str(exc_info.value)


def test_unrelated_process_environment_variables_are_ignored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SOME_UNRELATED_VARIABLE", "value")

    assert AppSettings().app_env is AppEnvironment.DEVELOPMENT


# --------------------------------------------------------------------------- APP_ENV


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("development", AppEnvironment.DEVELOPMENT),
        ("test", AppEnvironment.TEST),
        ("production", AppEnvironment.PRODUCTION),
        (" Production ", AppEnvironment.PRODUCTION),
    ],
)
def test_valid_app_env(monkeypatch: pytest.MonkeyPatch, raw: str, expected: AppEnvironment) -> None:
    monkeypatch.setenv("APP_ENV", raw)
    assert AppSettings().app_env is expected


@pytest.mark.parametrize("raw", ["prod", "staging", "", "dev"])
def test_invalid_app_env_is_rejected(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv("APP_ENV", raw)
    with pytest.raises(ValidationError, match="app_env"):
        AppSettings()


# --------------------------------------------------------------------------- LOG_LEVEL


@pytest.mark.parametrize("raw", ["DEBUG", "info", "Warning", "ERROR", "critical"])
def test_valid_log_level(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv("LOG_LEVEL", raw)
    assert AppSettings().log_level == raw.upper()


@pytest.mark.parametrize("raw", ["VERBOSE", "TRACE", "", "10", "WARN"])
def test_invalid_log_level_is_rejected(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv("LOG_LEVEL", raw)
    with pytest.raises(ValidationError, match="log_level"):
        AppSettings()


# --------------------------------------------------------------------------- limits


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("MAX_FILE_SIZE_MB", "1"),
        ("MAX_FILE_SIZE_MB", "20"),
        ("MAX_PDF_PAGES", "1"),
        ("MAX_PDF_PAGES", "20"),
        ("MAX_CONCURRENT_ANALYSES", "1"),
        ("MAX_CONCURRENT_ANALYSES", "10"),
    ],
)
def test_valid_resource_limits(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    monkeypatch.setenv(name, value)
    assert getattr(AppSettings(), name.lower()) == int(value)


@pytest.mark.parametrize("name", ["MAX_FILE_SIZE_MB", "MAX_PDF_PAGES", "MAX_CONCURRENT_ANALYSES"])
@pytest.mark.parametrize("value", ["0", "-1", "-100"])
def test_zero_and_negative_limits_are_rejected(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError, match=name.lower()):
        AppSettings()


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("MAX_FILE_SIZE_MB", "21"),
        ("MAX_PDF_PAGES", "21"),
        ("MAX_CONCURRENT_ANALYSES", "11"),
        ("MAX_FILE_SIZE_MB", "10.5"),
        ("MAX_PDF_PAGES", "five"),
        ("MAX_CONCURRENT_ANALYSES", ""),
    ],
)
def test_out_of_range_or_non_integer_limits_are_rejected(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError, match=name.lower()):
        AppSettings()


# --------------------------------------------------------------------------- user IDs


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("[]", ()),
        ("", ()),
        ("   ", ()),
        ("[123456789]", (123456789,)),
        ("[1, 2, 3]", (1, 2, 3)),
        (" [ 5000000000 ] ", (5000000000,)),
    ],
)
def test_valid_allowed_user_ids(
    monkeypatch: pytest.MonkeyPatch, raw: str, expected: tuple[int, ...]
) -> None:
    monkeypatch.setenv("ALLOWED_TELEGRAM_USER_IDS", raw)
    assert AppSettings().allowed_telegram_user_ids == expected


def test_empty_allow_list_by_default_authorizes_nobody() -> None:
    settings = AppSettings()
    assert settings.allowed_telegram_user_ids == ()
    assert 123456789 not in settings.allowed_telegram_user_ids


@pytest.mark.parametrize(
    "raw",
    [
        "123456789",  # bare integer, not an array
        "123,456",  # comma-separated, not JSON
        "[123,",  # malformed JSON
        '["123"]',  # string instead of integer
        "[1.5]",  # float
        "[true]",  # boolean
        "[0]",  # not positive
        "[-42]",  # negative
        "[null]",  # null
        '{"id": 1}',  # object
        "[1, 1]",  # duplicate
    ],
)
def test_malformed_allowed_user_ids_are_rejected(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv("ALLOWED_TELEGRAM_USER_IDS", raw)
    with pytest.raises(ValidationError, match="allowed_telegram_user_ids"):
        AppSettings()


# --------------------------------------------------------------------------- credentials


def test_missing_credentials_are_allowed_during_foundation() -> None:
    settings = AppSettings()
    assert settings.telegram_bot_token is None
    assert settings.gemini_api_key is None


@pytest.mark.parametrize("placeholder", ["", "   ", "\t"])
def test_empty_credential_placeholders_are_treated_as_absent(
    monkeypatch: pytest.MonkeyPatch, placeholder: str
) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", placeholder)
    monkeypatch.setenv("GEMINI_API_KEY", placeholder)

    settings = AppSettings()

    assert settings.telegram_bot_token is None
    assert settings.gemini_api_key is None


def test_env_example_placeholders_load_as_defaults() -> None:
    example = Path(__file__).resolve().parents[2] / ".env.example"

    settings = load(_env_file=example)

    assert settings == load(_env_file=None)


def test_require_credentials_raise_without_values() -> None:
    settings = AppSettings()

    with pytest.raises(MissingCredentialError, match="TELEGRAM_BOT_TOKEN") as tg:
        settings.require_telegram_bot_token()
    with pytest.raises(MissingCredentialError, match="GEMINI_API_KEY") as gm:
        settings.require_gemini_api_key()

    assert tg.value.env_var == "TELEGRAM_BOT_TOKEN"
    assert gm.value.env_var == "GEMINI_API_KEY"


def test_require_credentials_return_secret_when_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", FAKE_TELEGRAM_TOKEN)
    monkeypatch.setenv("GEMINI_API_KEY", FAKE_GEMINI_KEY)

    settings = AppSettings()
    token = settings.require_telegram_bot_token()
    key = settings.require_gemini_api_key()

    assert isinstance(token, SecretStr)
    assert isinstance(key, SecretStr)
    assert token.get_secret_value() == FAKE_TELEGRAM_TOKEN
    assert key.get_secret_value() == FAKE_GEMINI_KEY


# --------------------------------------------------------------------------- masking


@pytest.fixture
def configured_settings(monkeypatch: pytest.MonkeyPatch) -> AppSettings:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", FAKE_TELEGRAM_TOKEN)
    monkeypatch.setenv("GEMINI_API_KEY", FAKE_GEMINI_KEY)
    return AppSettings()


def _assert_no_secret(text: str) -> None:
    # Case-insensitive: some validators upper/lower-case input before failing.
    assert FAKE_TELEGRAM_TOKEN.lower() not in text.lower()
    assert FAKE_GEMINI_KEY.lower() not in text.lower()


def test_secrets_are_masked_in_representations(configured_settings: AppSettings) -> None:
    for rendered in (
        repr(configured_settings),
        str(configured_settings),
        repr(configured_settings.telegram_bot_token),
        str(configured_settings.gemini_api_key),
        configured_settings.model_dump_json(),
        str(configured_settings.model_dump()),
        f"{configured_settings}",
    ):
        _assert_no_secret(rendered)
    assert "**********" in configured_settings.model_dump_json()


def test_missing_credential_error_does_not_contain_values(
    configured_settings: AppSettings,
) -> None:
    error = MissingCredentialError("GEMINI_API_KEY")
    _assert_no_secret(str(error))
    _assert_no_secret(repr(error))


_SECRET_LEAK_CASES = [
    ("MAX_FILE_SIZE_MB", "not-a-number"),
    ("APP_ENV", "invalid"),
    # A secret accidentally pasted into the wrong variable must not be echoed.
    ("ALLOWED_TELEGRAM_USER_IDS", FAKE_TELEGRAM_TOKEN),
    ("ALLOWED_TELEGRAM_USER_IDS", json.dumps([FAKE_GEMINI_KEY])),
    ("LOG_LEVEL", FAKE_GEMINI_KEY),
    ("MAX_PDF_PAGES", FAKE_TELEGRAM_TOKEN),
]


@pytest.mark.parametrize(("bad_var", "bad_value"), _SECRET_LEAK_CASES)
def test_raw_validation_error_text_does_not_expose_secrets(
    monkeypatch: pytest.MonkeyPatch, bad_var: str, bad_value: str
) -> None:
    """hide_input_in_errors masks str()/repr() of the pydantic error."""
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", FAKE_TELEGRAM_TOKEN)
    monkeypatch.setenv("GEMINI_API_KEY", FAKE_GEMINI_KEY)
    monkeypatch.setenv(bad_var, bad_value)

    with pytest.raises(ValidationError) as exc_info:
        AppSettings()

    _assert_no_secret(str(exc_info.value))
    _assert_no_secret(repr(exc_info.value))


def test_load_settings_success_and_env_file_selection(isolated_environment: Path) -> None:
    (isolated_environment / ".env").write_text("MAX_PDF_PAGES=3\n", encoding="utf-8")

    assert load_settings().max_pdf_pages == 3
    assert load_settings(env_file=None).max_pdf_pages == 5


def test_raw_validation_error_details_can_still_hold_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Documents the pydantic behaviour that motivates load_settings().

    Even with hide_input_in_errors=True, errors raised by custom validators keep
    the raw input in ValidationError.errors() and .json(). Never log those.
    load_settings() safety is covered in test_config_error_safety.py.
    """
    monkeypatch.setenv("ALLOWED_TELEGRAM_USER_IDS", FAKE_TELEGRAM_TOKEN)

    with pytest.raises(ValidationError) as exc_info:
        AppSettings()

    assert FAKE_TELEGRAM_TOKEN in exc_info.value.json()
    assert FAKE_TELEGRAM_TOKEN in str(exc_info.value.errors())
    assert FAKE_TELEGRAM_TOKEN not in str(exc_info.value)


# --------------------------------------------------------------------------- imports


def test_all_app_modules_import_without_credentials(tmp_path: Path) -> None:
    """Import every app module in a fresh interpreter with no credentials set."""
    clean_env = {
        key: value
        for key, value in os.environ.items()
        if key.upper() not in CONFIG_ENV_VARS and key != "PYTHONPATH"
    }
    script = (
        "import importlib, pkgutil, app\n"
        "names = [m.name for m in pkgutil.walk_packages(app.__path__, 'app.')]\n"
        "[importlib.import_module(n) for n in names]\n"
        "print(','.join(sorted(names)))\n"
    )

    result = subprocess.run(  # noqa: S603 - fixed interpreter and script, no shell
        [sys.executable, "-c", script],
        cwd=tmp_path,
        env=clean_env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )

    assert result.returncode == 0, result.stderr
    imported = set(result.stdout.strip().split(","))
    assert {
        "app.api",
        "app.bot",
        "app.config",
        "app.logging_config",
        "app.providers",
        "app.schemas",
        "app.security",
        "app.services",
    } <= imported
