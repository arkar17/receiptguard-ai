"""Tests for app.logging_config."""

from __future__ import annotations

import logging
import os
import re
import time
from collections.abc import Iterator

import pytest
from app.config import AppSettings, LogLevel
from app.logging_config import (
    DATE_FORMAT,
    HANDLER_NAME,
    LOG_FORMAT,
    SUPPORTED_LEVELS,
    URL_LOGGING_LIBRARIES,
    configure_logging,
)

FAKE_TELEGRAM_TOKEN = "123456789:SYNTHETIC-telegram-token-for-tests-only"
FAKE_GEMINI_KEY = "SYNTHETIC-gemini-key-for-tests-only-abcdef"


def _our_handlers() -> list[logging.Handler]:
    return [h for h in logging.getLogger().handlers if h.get_name() == HANDLER_NAME]


@pytest.fixture(autouse=True)
def restore_logging_state() -> Iterator[None]:
    """Undo global logging changes so tests stay independent."""
    root = logging.getLogger()
    original_level = root.level
    original_handlers = list(root.handlers)
    library_levels = {n: logging.getLogger(n).level for n in URL_LOGGING_LIBRARIES}
    yield
    for handler in _our_handlers():
        root.removeHandler(handler)
        handler.close()
    for handler in original_handlers:
        if handler not in root.handlers:
            root.addHandler(handler)
    root.setLevel(original_level)
    for name, level in library_levels.items():
        logging.getLogger(name).setLevel(level)


def test_configure_logging_installs_one_handler() -> None:
    configure_logging()

    handlers = _our_handlers()
    assert len(handlers) == 1
    formatter = handlers[0].formatter
    assert formatter is not None
    assert formatter._fmt == LOG_FORMAT
    assert formatter.datefmt == DATE_FORMAT


@pytest.mark.parametrize("level", ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"])
def test_requested_level_is_applied(level: LogLevel) -> None:
    configure_logging(level)

    assert logging.getLogger().level == logging.getLevelNamesMapping()[level]


def test_level_from_settings_is_applied(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOG_LEVEL", "debug")

    configure_logging(AppSettings().log_level)

    assert logging.getLogger().level == logging.DEBUG


def test_repeated_configuration_does_not_duplicate_handlers() -> None:
    for level in ("INFO", "DEBUG", "WARNING", "INFO"):
        configure_logging(level)

    assert len(_our_handlers()) == 1
    assert logging.getLogger().level == logging.INFO


def _logging_state() -> tuple[list[logging.Handler], int, dict[str, int]]:
    root = logging.getLogger()
    return (
        list(root.handlers),
        root.level,
        {name: logging.getLogger(name).level for name in URL_LOGGING_LIBRARIES},
    )


def test_supported_levels_match_settings() -> None:
    assert frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}) == SUPPORTED_LEVELS


@pytest.mark.parametrize("invalid", ["VERBOSE", "info", "", "10", None, 10])
def test_invalid_level_is_rejected_before_any_mutation(invalid: object) -> None:
    configure_logging("WARNING")
    before = _logging_state()

    with pytest.raises(ValueError, match="Unsupported log level"):
        configure_logging(invalid)  # type: ignore[arg-type]

    after = _logging_state()
    assert after == before
    # Identity check: our handler object was not replaced either.
    assert all(a is b for a, b in zip(after[0], before[0], strict=True))


def test_invalid_level_on_fresh_logging_installs_nothing() -> None:
    before = _logging_state()

    with pytest.raises(ValueError, match="Unsupported log level"):
        configure_logging("TRACE")  # type: ignore[arg-type]

    assert _our_handlers() == []
    assert _logging_state() == before


class _ListHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


def test_existing_root_handler_is_kept_and_also_receives_records(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Documented behaviour: a foreign root handler is not removed, so it sees
    every record too. Only ReceiptGuard's own handler is de-duplicated."""
    foreign = _ListHandler()
    logging.getLogger().addHandler(foreign)
    try:
        configure_logging("INFO")
        configure_logging("INFO")
        logging.getLogger("app.example").warning("one event")
    finally:
        logging.getLogger().removeHandler(foreign)

    assert foreign.messages.count("one event") == 1
    assert len(_our_handlers()) == 1
    assert capsys.readouterr().err.count("one event") == 1


def test_foreign_handlers_are_preserved() -> None:
    foreign = logging.NullHandler()
    logging.getLogger().addHandler(foreign)
    try:
        configure_logging()
        configure_logging()
        assert foreign in logging.getLogger().handlers
    finally:
        logging.getLogger().removeHandler(foreign)


def test_http_client_loggers_are_capped_at_warning() -> None:
    configure_logging("DEBUG")

    for name in ("httpx", "httpcore", "urllib3"):
        assert logging.getLogger(name).getEffectiveLevel() == logging.WARNING


def test_configuration_emits_expected_message(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO):
        configure_logging("INFO")

    assert [
        (r.name, r.levelname, r.getMessage())
        for r in caplog.records
        if r.name == "app.logging_config"
    ] == [("app.logging_config", "INFO", "Logging configured at level INFO")]


@pytest.fixture
def yangon_time_zone() -> Iterator[None]:
    """Switch the process to a non-UTC zone (UTC+06:30) and restore it afterwards."""
    original = os.environ.get("TZ")
    os.environ["TZ"] = "Asia/Yangon"
    time.tzset()
    try:
        yield
    finally:
        if original is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = original
        time.tzset()


def test_timestamps_are_utc_not_local_time(yangon_time_zone: None) -> None:
    """Would fail if the formatter used local time (04:43:20 the next day)."""
    created = 1_700_000_000.0  # 2023-11-14T22:13:20Z
    assert time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(created)) == "2023-11-15T04:43:20"

    configure_logging("INFO")
    record = logging.LogRecord(
        "app.example", logging.WARNING, __file__, 1, "Receipt analysis requested", None, None
    )
    record.created = created

    assert _our_handlers()[0].format(record) == (
        "2023-11-14T22:13:20Z WARNING  app.example: Receipt analysis requested"
    )


def test_output_format_is_timestamped(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO")
    logging.getLogger("app.example").warning("Receipt analysis requested")

    lines = capsys.readouterr().err.strip().splitlines()
    assert re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z WARNING  app\.example: Receipt analysis requested",
        lines[-1],
    )


def test_lower_level_messages_are_suppressed(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("WARNING")
    logging.getLogger("app.example").info("should not appear")

    assert "should not appear" not in capsys.readouterr().err


def test_configured_settings_and_logging_do_not_expose_secrets(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", FAKE_TELEGRAM_TOKEN)
    monkeypatch.setenv("GEMINI_API_KEY", FAKE_GEMINI_KEY)
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")
    settings = AppSettings()

    with caplog.at_level(logging.DEBUG):
        configure_logging(settings.log_level)
        # Logging the settings object itself must render masked secrets.
        logging.getLogger("app.example").debug("Loaded settings: %s", settings)
        logging.getLogger("app.example").debug("Settings repr: %r", settings)

    output = capsys.readouterr().err + caplog.text
    assert "Loaded settings" in output
    assert FAKE_TELEGRAM_TOKEN not in output
    assert FAKE_GEMINI_KEY not in output


def test_provider_diagnostics_never_reach_handlers(capsys: pytest.CaptureFixture[str]) -> None:
    import io

    from app.logging_config import PROVIDER_LOGGERS

    output = io.StringIO()
    foreign = logging.StreamHandler(output)
    root = logging.getLogger()
    child = logging.getLogger("google_genai.models.existing")
    root.addHandler(foreign)
    child.addHandler(foreign)
    try:
        configure_logging("DEBUG")
        logging.getLogger("app.example").warning("controlled-event")
        for namespace in PROVIDER_LOGGERS:
            for name in (namespace, namespace + ".models.existing", namespace + ".http11"):
                logger = logging.getLogger(name)
                old = logger.level
                logger.setLevel(logging.DEBUG)
                try:
                    raise RuntimeError(FAKE_GEMINI_KEY)
                except RuntimeError:
                    for level in (10, 20, 30, 40, 50):
                        logger.log(level, "private-receipt %s", FAKE_GEMINI_KEY, exc_info=True)
                finally:
                    logger.setLevel(old)
        for rendered in (output.getvalue(), capsys.readouterr().err):
            assert "controlled-event" in rendered
            assert "private-receipt" not in rendered
            assert FAKE_GEMINI_KEY not in rendered
    finally:
        child.removeHandler(foreign)
        root.removeHandler(foreign)
        foreign.close()
