"""Typed, validated application settings.

Settings are loaded from (highest precedence first):

1. Keyword arguments passed to :class:`AppSettings` (used by tests).
2. Process environment variables.
3. A local ``.env`` file in the current working directory (git-ignored).
4. Field defaults defined below.

Nothing in this module instantiates settings at import time, so importing any
``app`` module never requires real credentials. **The supported application
loading path is** :func:`load_settings`: the entry point (introduced in a later
gate) calls it exactly once and passes the resulting ``AppSettings`` to the
components that need it. Constructing ``AppSettings`` directly is reserved for
tests, because its raw errors are not sanitised (see below).

Secret handling
---------------
* Credentials are stored as :class:`pydantic.SecretStr`, which masks the value
  in ``repr()``, ``str()`` and JSON serialisation.
* ``hide_input_in_errors=True`` keeps supplied values out of ``str()``/``repr()``
  of a ``ValidationError``, but ``ValidationError.errors()`` and ``.json()``
  still contain raw input. Never log or expose a raw ``ValidationError``.
* :func:`load_settings` converts expected configuration failures
  (``ValidationError``, ``SettingsError``, ``UnicodeDecodeError`` and ``OSError``
  while reading the env file) into a :class:`ConfigurationError` whose content
  is built only from allow-listed variable names and fixed or schema-derived
  messages. The error is raised *after* the ``except`` block has finished, so
  the underlying exception is not referenced by ``__cause__``/``__context__``
  and is not stored anywhere on the new error. (Merely writing ``raise ... from
  None`` inside the handler would only hide the original from tracebacks; it
  would still be reachable through ``__context__``.)
* Guarantee boundary: if the *caller* invokes ``load_settings()`` while handling
  its own exception, Python sets ``ConfigurationError.__context__`` to that
  caller-owned exception. No settings exception is ever attached. Debuggers,
  profilers or monitoring agents that inspect live frames while the original
  exception is being handled are outside this guarantee.
* Empty or whitespace-only credential values are treated as "not configured"
  (``None``), so the ``.env.example`` placeholders behave the same as an
  absent variable.
* Integrations must obtain credentials through :meth:`AppSettings.require_telegram_bot_token`
  / :meth:`AppSettings.require_gemini_api_key`, which fail fast with a
  :class:`MissingCredentialError` naming only the variable, never a value.

``.env`` parsing caveat
-----------------------
The ``.env`` file is parsed by python-dotenv. Well-formed ``KEY=VALUE`` lines
with an unknown key are rejected (``extra="forbid"``), but malformed lines
(e.g. no ``=``, an unterminated quote) may be skipped by the parser with only a
warning, so a value on such a line is silently not applied.

Immutability caveat
-------------------
``frozen=True`` blocks normal attribute assignment, and the allow-list is an
immutable tuple. It is not a security boundary: ``model_copy(update=...)`` and
``object.__setattr__`` bypass validation/immutability. Authorization (G4.1) must
use the settings returned by :func:`load_settings`, never derived copies or
user-controlled updates.
"""

from __future__ import annotations

import json
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field, SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict, SettingsError

BYTES_PER_MIB = 1024 * 1024
"""MAX_FILE_SIZE_MB is interpreted as mebibytes: 1 MiB = 1,048,576 bytes."""

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]

TelegramUserId = Annotated[int, Field(strict=True, gt=0)]
"""A Telegram user ID: a strictly positive JSON integer (no bools, floats or strings)."""


class AppEnvironment(StrEnum):
    """Supported deployment environments."""

    DEVELOPMENT = "development"
    TEST = "test"
    PRODUCTION = "production"


class MissingCredentialError(RuntimeError):
    """Raised when an integration needs a credential that is not configured.

    The message names the environment variable only; it never contains a value.
    """

    def __init__(self, env_var: str) -> None:
        self.env_var = env_var
        super().__init__(f"Required credential {env_var} is not configured.")


class ConfigurationError(ValueError):
    """Invalid configuration. Lists offending variables, never their values.

    ``problems`` contains only allow-listed variable names (unknown names are
    withheld) and fixed or schema-derived messages. No underlying exception is
    stored on, chained to, or used as the context of this error by
    :func:`load_settings`.
    """

    def __init__(self, problems: list[str]) -> None:
        self.problems = tuple(problems)
        super().__init__("Invalid configuration: " + "; ".join(self.problems))


IMAGE_SIDE_LIMIT = 8192
IMAGE_PIXEL_LIMIT = 20_000_000


class AppSettings(BaseSettings):
    """Application configuration for ReceiptGuard AI."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        # Unknown keys in .env (e.g. a misspelt variable) are rejected rather
        # than silently ignored. Unrelated process environment variables are
        # never considered "extra" by pydantic-settings.
        extra="forbid",
        # Keep supplied values out of str()/repr() of validation errors. This is
        # not sufficient on its own: use load_settings() (see module docstring).
        hide_input_in_errors=True,
        validate_default=True,
        frozen=True,
    )

    app_env: AppEnvironment = AppEnvironment.DEVELOPMENT
    log_level: LogLevel = "INFO"

    telegram_bot_token: SecretStr | None = None
    gemini_api_key: SecretStr | None = None

    # NoDecode: parse the JSON ourselves so that malformed input produces a
    # normal (value-redacted) ValidationError instead of a SettingsError.
    allowed_telegram_user_ids: Annotated[tuple[TelegramUserId, ...], NoDecode] = ()

    # Upper bounds are conservative guard rails against misconfiguration and
    # can be revisited when the corresponding processing gates are built.
    max_file_size_mb: int = Field(default=10, gt=0, le=20)
    max_image_width: int = Field(default=IMAGE_SIDE_LIMIT, gt=0, le=IMAGE_SIDE_LIMIT)
    max_image_height: int = Field(default=IMAGE_SIDE_LIMIT, gt=0, le=IMAGE_SIDE_LIMIT)
    max_image_pixels: int = Field(default=IMAGE_PIXEL_LIMIT, gt=0, le=IMAGE_PIXEL_LIMIT)
    max_pdf_pages: int = Field(default=5, gt=0, le=20)
    max_concurrent_analyses: int = Field(default=3, gt=0, le=10)

    # ------------------------------------------------------------------ validators

    @field_validator("max_image_width", "max_image_height", "max_image_pixels", mode="before")
    @classmethod
    def _image_limit(cls, value: object) -> object:
        if type(value) is int or (isinstance(value, str) and value.isascii() and value.isdecimal()):
            return value
        raise ValueError("Expected an integer pixel limit")

    @field_validator("app_env", mode="before")
    @classmethod
    def _normalise_app_env(cls, value: Any) -> Any:
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalise_log_level(cls, value: Any) -> Any:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("telegram_bot_token", "gemini_api_key", mode="before")
    @classmethod
    def _empty_secret_is_absent(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("allowed_telegram_user_ids", mode="before")
    @classmethod
    def _parse_user_ids(cls, value: Any) -> Any:
        """Parse a JSON array such as ``[123, 456]``; empty means "nobody"."""
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return ()
            try:
                value = json.loads(text)
            except json.JSONDecodeError:
                # Deliberately not chaining the decode error: it quotes the input.
                raise ValueError(
                    "ALLOWED_TELEGRAM_USER_IDS must be a JSON array of positive integers"
                ) from None
        if not isinstance(value, list | tuple):
            raise ValueError("ALLOWED_TELEGRAM_USER_IDS must be a JSON array of positive integers")
        return value

    @field_validator("allowed_telegram_user_ids", mode="after")
    @classmethod
    def _reject_duplicate_user_ids(cls, value: tuple[int, ...]) -> tuple[int, ...]:
        if len(set(value)) != len(value):
            raise ValueError("ALLOWED_TELEGRAM_USER_IDS contains duplicate IDs")
        return value

    # ------------------------------------------------------------------ helpers

    @property
    def max_file_size_bytes(self) -> int:
        """Maximum upload size in bytes (MiB-based)."""
        return self.max_file_size_mb * BYTES_PER_MIB

    def require_telegram_bot_token(self) -> SecretStr:
        """Return the Telegram token or raise if it is not configured."""
        if self.telegram_bot_token is None:
            raise MissingCredentialError("TELEGRAM_BOT_TOKEN")
        return self.telegram_bot_token

    def require_gemini_api_key(self) -> SecretStr:
        """Return the Gemini API key or raise if it is not configured."""
        if self.gemini_api_key is None:
            raise MissingCredentialError("GEMINI_API_KEY")
        return self.gemini_api_key


UNRECOGNISED_SETTING = "<unrecognised setting; name withheld>"


def _setting_label(loc: tuple[int | str, ...]) -> str:
    """Map a pydantic error location to an allow-listed variable name.

    Unknown keys (e.g. a misspelt variable, or a secret pasted as a key) are
    never echoed, because the key itself may be sensitive. List indices are
    kept since they are integers produced by the parser, not user input.
    """
    if not loc or not isinstance(loc[0], str) or loc[0] not in AppSettings.model_fields:
        return UNRECOGNISED_SETTING
    label = loc[0].upper()
    for part in loc[1:]:
        if not isinstance(part, int):
            return label
        label += f"[{part}]"
    return label


def load_settings(env_file: str | Path | None = ".env") -> AppSettings:
    """Load settings; the supported application configuration path.

    Raises :class:`ConfigurationError` for invalid values or an unreadable /
    undecodable env file. The original exception is discarded before raising,
    so it is not reachable through ``__cause__`` or ``__context__``.
    Unexpected exceptions (programming errors) are deliberately not caught.

    ``env_file`` defaults to ``.env`` in the current working directory; pass
    ``None`` to read only the process environment.
    """
    problems: list[str]
    try:
        return AppSettings(_env_file=env_file)
    except ValidationError as exc:
        # Messages come from the schema (types, bounds, allowed literals) or from
        # this module's validators; include_input/include_context are disabled.
        problems = [
            f"{_setting_label(error['loc'])}: {error['msg']}"
            for error in exc.errors(include_url=False, include_input=False, include_context=False)
        ]
    except SettingsError:
        problems = ["Configuration source could not be parsed"]
    except UnicodeDecodeError:
        problems = ["Configuration file is not valid UTF-8"]
    except OSError:
        # The OS message may include file paths; only a generic message is kept.
        problems = ["Configuration file could not be read"]
    # Raised outside the handlers: the caught exception is no longer "being
    # handled", so Python does not attach it as __context__.
    raise ConfigurationError(problems)
