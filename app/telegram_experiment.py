"""Restricted single-session composition. No settings or clients at import time."""

import asyncio
import logging
import os
import re
import struct
import sys
from collections.abc import Callable
from contextlib import AsyncExitStack

import httpx
import httpx2
from telegram.request import BaseRequest, HTTPXRequest

from app.bot.application import TelegramCommands
from app.bot.trial import SyntheticTrial, matches
from app.config import AppSettings, load_settings
from app.errors import ProcessingError, ProcessingErrorCode
from app.gemini_experiment import _CONFLICTS, _fixture, _network_transport
from app.logging_config import suppress_provider_logs
from app.providers.gemini import PRIMARY, _configured_gemini
from app.providers.gemini_diagnostics import Diagnostics
from app.schemas.enums import DocumentFormat

_AUTHORIZATION = "--authorize-g4-3-2-one-synthetic-session"
_MAX_SECONDS = 300


def _preflight() -> AppSettings:
    if any(name in os.environ for name in _CONFLICTS):
        raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)
    settings = load_settings(env_file=None)
    token = settings.require_telegram_bot_token().get_secret_value()
    key = settings.require_gemini_api_key().get_secret_value()
    if (
        not settings.allowed_telegram_user_ids
        or not re.fullmatch(r"[0-9]{1,20}:[A-Za-z0-9_-]{1,128}", token)
        or not key.isascii()
        or not key.isprintable()
        or " " in key
    ):
        raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)
    fixture = _fixture()
    data = fixture.content
    if (
        fixture.format is not DocumentFormat.PNG
        or not matches(data)
        or not data.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
        or struct.unpack(">II", data[16:24]) != (800, 540)
        or settings.max_image_width < 800
        or settings.max_image_height < 540
        or settings.max_image_pixels < 800 * 540
    ):
        raise ProcessingError(ProcessingErrorCode.INVALID_DOCUMENT)
    return settings


def _https() -> httpx.AsyncHTTPTransport:
    return httpx.AsyncHTTPTransport(verify=True, trust_env=False, proxy=None, retries=0)


def _request() -> HTTPXRequest:
    return HTTPXRequest(
        httpx_kwargs={
            "transport": _https(),
            "trust_env": False,
            "verify": True,
            "follow_redirects": False,
        }
    )


async def _poll(commands: TelegramCommands, trial: SyntheticTrial) -> None:
    # Updater.start_polling calls deleteWebhook. Use direct sequential Bot calls
    # instead. Never advance an offset over an unprocessed batch.
    bot = commands._application.bot
    info = await bot.get_webhook_info()
    if info.url or info.pending_update_count != 0:
        raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)
    print("READY_FOR_SYNTHETIC_DOCUMENT", flush=True)
    offset = None
    while not trial.claimed and not trial.failed:
        updates = await bot.get_updates(
            offset=offset, limit=1, timeout=10, allowed_updates=["message"]
        )
        if not updates:
            continue
        (update,) = updates
        if type(update.update_id) is not int or update.update_id < 0:
            raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)
        if offset is not None and update.update_id < offset:
            continue
        await commands.process_update(update)
        offset = update.update_id + 1
    if trial.failed:
        raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)
    # Confirm the delivered update only. A later update remains unconfirmed.
    await bot.get_updates(offset=offset, limit=1, timeout=0, allowed_updates=["message"])


async def _session(
    request_factory: Callable[[], BaseRequest],
    file_factory: Callable[[], httpx.AsyncBaseTransport],
    gemini_factory: Callable[[], httpx2.AsyncBaseTransport],
    *,
    seconds: float = _MAX_SECONDS,
) -> None:
    """Own one SDK client and transport for all updates, including duplicates."""
    if type(seconds) not in (int, float) or not 0 < seconds <= _MAX_SECONDS:
        raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)
    try:
        async with asyncio.timeout(seconds), AsyncExitStack() as stack:
            settings = _preflight()
            suppress_provider_logs()
            pillow = logging.getLogger("PIL")
            stack.callback(pillow.setLevel, pillow.level)
            pillow.setLevel(logging.WARNING)
            stats = Diagnostics()
            provider = await stack.enter_async_context(
                _configured_gemini(
                    settings.require_gemini_api_key(),
                    gemini_factory,
                    PRIMARY,
                    one_shot=True,
                    diagnostics=stats,
                )
            )
            trial = SyntheticTrial(settings, provider, file_factory)
            # Release even the first HTTP client if construction of the next fails.
            async with AsyncExitStack() as building:
                request = request_factory()
                building.push_async_callback(request.shutdown)
                updates = request_factory()
                building.push_async_callback(updates.shutdown)
                commands = TelegramCommands(request=request, updates_request=updates, _trial=trial)
                building.pop_all()
            await commands.initialize()
            stack.push_async_callback(commands.shutdown)
            await _poll(commands, trial)
            if stats.dispatch_count != 1:
                raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)
        return
    except TimeoutError:
        expired = True
    except Exception:
        expired = False
    if expired:
        raise TimeoutError
    raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)


def main(argv: list[str]) -> int:
    if argv != [_AUTHORIZATION]:
        print("DISABLED")
        return 2
    try:
        asyncio.run(_session(_request, _https, _network_transport), debug=False)
    except KeyboardInterrupt:
        print("INTERRUPTED")
        return 130
    except TimeoutError:
        print("SESSION_TIMEOUT")
        return 1
    except Exception:
        print("SESSION_FAILED")
        return 1
    print("SESSION_COMPLETE")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
