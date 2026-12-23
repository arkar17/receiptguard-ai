"""Shared fail-closed settings and sequential Telegram polling for restricted sessions."""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from contextlib import AsyncExitStack
from typing import TYPE_CHECKING

from telegram.request import BaseRequest

from app.bot.application import TelegramCommands
from app.config import AppSettings, load_settings
from app.errors import ProcessingError, ProcessingErrorCode
from app.gemini_experiment import _CONFLICTS
from app.providers.gemini import _UNSAFE_ENV

if TYPE_CHECKING:
    from app.bot.demo import PinnedDemo
    from app.bot.kbzpay import KBZPayTrial
    from app.bot.provenance_demo import ProvenanceDemo

    type RestrictedTrial = PinnedDemo | KBZPayTrial | ProvenanceDemo


def restricted_settings() -> AppSettings:
    # Refuse every unsafe variable before Telegram starts. The provider checks its own
    # list again per attempt, but by then a reservation would already be spent.
    if any(name in os.environ for name in (*_CONFLICTS, *_UNSAFE_ENV)):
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
    return settings


async def _poll(commands: TelegramCommands, trial: RestrictedTrial, ready: str) -> None:
    """Sequential getUpdates, as in G4.3.2. Never advance over an unprocessed update."""
    bot = commands._application.bot
    info = await bot.get_webhook_info()
    if info.url or info.pending_update_count != 0:
        raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)
    print(ready, flush=True)
    offset = None
    while not trial.done and not trial.failed:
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
    if offset is not None:
        # Confirm the delivered updates only. A later update remains unconfirmed.
        await bot.get_updates(offset=offset, limit=1, timeout=0, allowed_updates=["message"])
    if trial.failed:
        raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)


async def run_telegram(
    request_factory: Callable[[], BaseRequest],
    trial: RestrictedTrial,
    ready: str,
) -> None:
    async with AsyncExitStack() as building:
        request = request_factory()
        building.push_async_callback(request.shutdown)
        updates = request_factory()
        building.push_async_callback(updates.shutdown)
        commands = TelegramCommands(request=request, updates_request=updates, _trial=trial)
        building.pop_all()
    await commands.initialize()
    try:
        await _poll(commands, trial, ready)
    finally:
        await commands.shutdown()
