"""Operational logging only. Suppress Gemini and Telegram diagnostics before root dispatch.

Foreign instrumentation and arbitrary application messages remain outside this
boundary. Configure suppression before constructing any vendor objects.
"""

from __future__ import annotations

import logging
import sys
import time
from typing import get_args

from app.config import LogLevel

LOG_FORMAT = "%(asctime)s %(levelname)-8s %(name)s: %(message)s"
DATE_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
HANDLER_NAME = "receiptguard-console"

# Third-party loggers whose INFO/DEBUG output can contain full request URLs.
URL_LOGGING_LIBRARIES: tuple[str, ...] = ("httpx", "httpcore", "urllib3")

SUPPORTED_LEVELS: frozenset[str] = frozenset(get_args(LogLevel))

logger = logging.getLogger(__name__)


TELEGRAM_LOGGERS = ("telegram", "httpx", "httpcore")

PROVIDER_LOGGERS = (
    *TELEGRAM_LOGGERS,
    "google_genai",
    "google.genai",
    "google.auth",
    "httpx2",
    "httpcore2",
    "requests",
    "urllib3",
)


def _allow_record(record: logging.LogRecord) -> bool:
    return not any(
        record.name == name or record.name.startswith(name + ".") for name in PROVIDER_LOGGERS
    )


def suppress_provider_logs(names: tuple[str, ...] = PROVIDER_LOGGERS) -> None:
    """Stop child records too. A sink prevents logging.lastResort writing to stderr."""
    for name in names:
        vendor = logging.getLogger(name)
        vendor.propagate = False
        # A handler attached below the propagation boundary runs before it.
        pending = [vendor]
        while pending:
            node = pending.pop()
            pending.extend(node.getChildren())
            for handler in node.handlers:
                handler.addFilter(_allow_record)
        if not any(isinstance(h, logging.NullHandler) for h in vendor.handlers):
            vendor.addHandler(logging.NullHandler())


def configure_logging(level: LogLevel = "INFO") -> None:
    """Configure root logging. Safe to call repeatedly (idempotent).

    The level is validated before any logging state is changed, so an invalid
    level raises ``ValueError`` and leaves handlers and levels untouched.
    """
    if not isinstance(level, str) or level not in SUPPORTED_LEVELS:
        raise ValueError(f"Unsupported log level; expected one of {sorted(SUPPORTED_LEVELS)}")

    root = logging.getLogger()

    # Replace only our own handler so repeated calls never duplicate output and
    # handlers installed by others (e.g. pytest's caplog) are left alone.
    for existing in list(root.handlers):
        if existing.get_name() == HANDLER_NAME:
            root.removeHandler(existing)
            existing.close()

    handler = logging.StreamHandler(sys.stderr)
    handler.set_name(HANDLER_NAME)
    formatter = logging.Formatter(fmt=LOG_FORMAT, datefmt=DATE_FORMAT)
    formatter.converter = time.gmtime  # timestamps are UTC, hence the "Z" suffix
    handler.setFormatter(formatter)
    root.addHandler(handler)
    root.setLevel(level)

    suppress_provider_logs()
    # Pillow debug records can include ICC profile names and EXIF values.
    logging.getLogger("PIL").setLevel(logging.WARNING)
    for name in URL_LOGGING_LIBRARIES:
        logging.getLogger(name).setLevel(logging.WARNING)

    logger.info("Logging configured at level %s", level)
