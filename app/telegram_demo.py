"""G5.8 restricted Telegram demonstration session. No settings or clients at import time.

    uv run --locked --offline python -m app.telegram_demo --check
    uv run --locked --offline python -m app.telegram_demo --authorize-g5-8-restricted-telegram-demo

The second command makes live Telegram and Gemini requests and needs separate,
explicit owner authorization. Without the exact flag the module prints DISABLED.
"""

import asyncio
import hashlib
import json
import logging
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from pathlib import Path

import httpx
import httpx2
from telegram.request import BaseRequest

from app.bot.demo import MANIFEST_SHA, MAX_PER_SESSION, PINS, AttemptLedger, PinnedDemo
from app.config import AppSettings
from app.errors import ProcessingError, ProcessingErrorCode
from app.gemini_experiment import _network_transport
from app.logging_config import suppress_provider_logs
from app.providers.base import AIProvider
from app.providers.gemini import EXTENDED_TIMEOUT, PRIMARY, _configured_gemini
from app.providers.gemini_diagnostics import Diagnostics
from app.providers.gemini_schema import EXTRACTION_V3
from app.telegram_experiment import _https, _request
from app.telegram_restricted import restricted_settings, run_telegram

_AUTHORIZATION = "--authorize-g5-8-restricted-telegram-demo"
_MAX_SECONDS = 600
_ROOT = Path(__file__).resolve().parents[1]
MANIFEST = _ROOT / "evaluations/g5.1-r1.json"
LEDGER = _ROOT / "evaluations/g5.8-telegram-demo"


def check_pins(manifest: Path = MANIFEST) -> None:
    """The pins must be exactly the G5.1-R1 development entries, unchanged."""
    raw = manifest.read_bytes()
    if hashlib.sha256(raw).hexdigest() != MANIFEST_SHA:
        raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)
    samples = {s["sample_id"]: s for s in json.loads(raw)["samples"]}
    for pin in PINS:
        entry = samples.get(pin.sample_id)
        if (
            entry is None
            or entry["partition"] != "development"
            or entry["sha256"] != pin.sha256
            or pin.file_name != f"{pin.sample_id}.png"
        ):
            raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)


def _preflight() -> AppSettings:
    settings = restricted_settings()
    if settings.max_file_size_bytes < max(p.size for p in PINS):
        raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)
    check_pins()
    return settings


async def _session(
    request_factory: Callable[[], BaseRequest],
    file_factory: Callable[[], httpx.AsyncBaseTransport],
    gemini_factory: Callable[[], httpx2.AsyncBaseTransport],
    *,
    seconds: float = _MAX_SECONDS,
    ledger_dir: Path = LEDGER,
) -> int:
    """Return the number of dispatches. Each one owns a fresh one-shot SDK client."""
    if type(seconds) not in (int, float) or not 0 < seconds <= _MAX_SECONDS:
        raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)
    try:
        async with asyncio.timeout(seconds), AsyncExitStack() as stack:
            settings = _preflight()
            ledger = AttemptLedger(ledger_dir)
            stack.enter_context(ledger.locked())
            if len(ledger.spent()) == len(PINS):
                raise ProcessingError(ProcessingErrorCode.UNAUTHORIZED_USER)
            suppress_provider_logs()
            pillow = logging.getLogger("PIL")
            stack.callback(pillow.setLevel, pillow.level)
            pillow.setLevel(logging.WARNING)
            key = settings.require_gemini_api_key()
            stats: list[Diagnostics] = []

            @asynccontextmanager
            async def one_provider() -> AsyncIterator[AIProvider]:
                diagnostics = Diagnostics()
                stats.append(diagnostics)
                async with _configured_gemini(
                    key,
                    gemini_factory,
                    PRIMARY,
                    one_shot=True,
                    diagnostics=diagnostics,
                    extraction=EXTRACTION_V3,
                    timeout=EXTENDED_TIMEOUT,
                ) as provider:
                    yield provider

            factory: Callable[[], AbstractAsyncContextManager[AIProvider]] = one_provider
            demo = PinnedDemo(settings, factory, file_factory, ledger)
            await run_telegram(request_factory, demo, "READY_FOR_DEMONSTRATION")
            sent = sum(s.dispatch_count for s in stats)
            if sent > demo.dispatches or demo.dispatches > MAX_PER_SESSION:
                raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)
        return sent
    except TimeoutError:
        expired = True
    except Exception:
        expired = False
    if expired:
        raise TimeoutError
    raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)


def _check() -> str:
    check_pins()
    spent = sorted(AttemptLedger.peek(LEDGER))
    state = "not started" if not spent else f"spent {', '.join(spent)}"
    return (
        f"READY OFFLINE | G5.8 restricted demonstration | manifest verified | "
        f"{len(PINS)} pinned synthetic PNGs | {state} | at most {MAX_PER_SESSION} "
        f"dispatches per session | {_MAX_SECONDS} s"
    )


def main(argv: list[str]) -> int:
    if argv == ["--check"]:
        try:
            print(_check())
            return 0
        except Exception:
            print("BLOCKED")
            return 1
    if argv != [_AUTHORIZATION]:
        print("DISABLED")
        return 2
    try:
        sent = asyncio.run(_session(_request, _https, _network_transport), debug=False)
    except KeyboardInterrupt:
        print("INTERRUPTED | REVIEW LEDGER BEFORE ANY FURTHER AUTHORIZATION")
        return 130
    except TimeoutError:
        print("SESSION_TIMEOUT | REVIEW LEDGER")
        return 1
    except Exception:
        print("SESSION_FAILED | REVIEW LEDGER")
        return 1
    print(f"SESSION_COMPLETE | dispatches {sent}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
