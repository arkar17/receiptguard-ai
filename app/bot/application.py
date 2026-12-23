"""Telegram composition with explicit request adapters and no polling entry point."""

import asyncio
import logging
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

import httpx
from telegram import Chat, Message, Update, User
from telegram.constants import ChatType, ParseMode
from telegram.ext import Application, ApplicationHandlerStop, ContextTypes, TypeHandler
from telegram.request import BaseRequest

from app.bot.messages import COMMANDS
from app.config import AppSettings, load_settings
from app.errors import ProcessingError, ProcessingErrorCode
from app.logging_config import TELEGRAM_LOGGERS, suppress_provider_logs
from app.providers.base import AIProvider

if TYPE_CHECKING:
    from app.bot.demo import PinnedDemo
    from app.bot.kbzpay import KBZPayTrial
    from app.bot.provenance_demo import ProvenanceDemo
    from app.bot.trial import SyntheticTrial

_LOG = logging.getLogger(__name__)


def _authorized_message(update: Update, settings: AppSettings) -> Message | None:
    """Accept only unambiguous direct messages from an allowlisted human."""
    if (
        type(update.update_id) is not int
        or update.update_id < 0
        or update.api_kwargs
        or any(getattr(update, key) is not None for key in Update.ALL_TYPES if key != "message")
    ):
        return None
    message = update.message
    if type(message) is not Message:
        return None
    chat, sender = message.chat, message.from_user
    if (
        type(chat) is not Chat
        or chat.type != ChatType.PRIVATE
        or type(chat.id) is not int
        or type(sender) is not User
        or sender.is_bot is not False
        or type(sender.id) is not int
        or sender.id <= 0
        or sender.id != chat.id
        or sender.id not in settings.allowed_telegram_user_ids
        or message.api_kwargs
        or message.sender_chat is not None
        or message.via_bot is not None
        or message.business_connection_id is not None
        or message.sender_business_bot is not None
        or message.edit_date is not None
        or message.forward_origin is not None
        or not isinstance(message.date, datetime)
        or type(message.message_id) is not int
        or message.message_id <= 0
    ):
        return None
    return message


async def _on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    # PTB errors and update representations may contain request URLs or personal data.
    _LOG.warning("Telegram command processing failed")
    raise ApplicationHandlerStop


class TelegramCommands:
    """Own the framework privately. PTB Application and Bot repr include the token."""

    def __init__(
        self,
        *,
        request: BaseRequest,
        updates_request: BaseRequest,
        offline_provider: AIProvider | None = None,
        file_transport: httpx.MockTransport | None = None,
        env_file: str | Path | None = None,
        _trial: "SyntheticTrial | PinnedDemo | KBZPayTrial | ProvenanceDemo | None" = None,
    ) -> None:
        settings = load_settings(env_file) if _trial is None else _trial.settings
        token = settings.require_telegram_bot_token()
        if not isinstance(request, BaseRequest) or not isinstance(updates_request, BaseRequest):
            raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)
        suppress_provider_logs(TELEGRAM_LOGGERS)

        submissions = None
        if offline_provider is not None or file_transport is not None:
            if (
                _trial is not None
                or offline_provider is None
                or not isinstance(file_transport, httpx.MockTransport)
            ):
                raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)
            from app.bot.submission import OfflineSubmissions

            submissions = OfflineSubmissions(settings, offline_provider, file_transport)

        async def dispatch(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
            message = _authorized_message(update, settings)
            if message is None:
                raise ApplicationHandlerStop
            if _trial is not None:
                await _trial.handle(context.bot, update.update_id, message)
                raise ApplicationHandlerStop
            if message.effective_attachment is not None:
                if submissions is not None and message.text is None:
                    await submissions.handle(context.bot, message)
            elif type(message.text) is str:
                reply = COMMANDS.get(message.text)
                if reply is not None:
                    await context.bot.send_message(
                        chat_id=message.chat.id, text=reply, parse_mode=ParseMode.HTML
                    )
            # This gateway is terminal even for ignored updates.
            raise ApplicationHandlerStop

        async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
            if _trial is not None:
                _trial.failed = True
            await _on_error(update, context)

        try:
            application = (
                Application.builder()
                .token(token.get_secret_value())
                .request(request)
                .get_updates_request(updates_request)
                .build()
            )
            application.add_handler(TypeHandler(Update, dispatch, strict=True))
            application.add_error_handler(on_error)
            self._application = application
            self._requests = (request, updates_request)
            return
        except Exception:
            _LOG.warning("Telegram construction failed")
        raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)

    async def initialize(self) -> None:
        """Explicitly initialize both adapters and getMe. Tests use mocks only."""
        try:
            await self._application.initialize()
            return
        except asyncio.CancelledError:
            await self._close_requests()
            raise
        except Exception:
            await self._close_requests()
        raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)

    async def _close_requests(self) -> None:
        # PTB skips application shutdown after partial initialization.
        await asyncio.gather(*(r.shutdown() for r in self._requests), return_exceptions=True)

    async def process_update(self, update: object) -> None:
        if type(update) is not Update:
            return
        try:
            await self._application.process_update(update)
            return
        except Exception:
            _LOG.warning("Telegram dispatch failed")
        raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)

    async def shutdown(self) -> None:
        try:
            await self._application.shutdown()
            return
        except Exception:
            _LOG.warning("Telegram shutdown failed")
        raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)
