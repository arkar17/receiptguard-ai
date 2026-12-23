"""G5.10 restricted session. The read-only check never loads settings. No reset command.

uv run --locked --offline python -m app.telegram_generated --check

The live flag needs separate owner authorization (docs/runbooks/G5.10-generated-receipt.md).
"""

import asyncio
import logging
import sys
from collections.abc import Callable
from contextlib import ExitStack

import httpx
import httpx2
from telegram.request import BaseRequest

from app.bot.generated import GeneratedTrial, OnePNG
from app.errors import ProcessingError, ProcessingErrorCode
from app.gemini_experiment import _network_transport
from app.generated_records import GeneratedRecords
from app.kbzpay_records import ROOT
from app.logging_config import suppress_provider_logs
from app.providers.gemini import (
    EXTENDED_IMAGE_BYTES,
    EXTENDED_TIMEOUT,
    PRIMARY,
    _configured_gemini,
)
from app.providers.gemini_schema import EXTRACTION_V4
from app.telegram_experiment import _https, _request
from app.telegram_restricted import restricted_settings, run_telegram

_AUTHORIZE = "--authorize-g5-10-one-generated-receipt"
_SECONDS = 300


async def _session(
    request: Callable[[], BaseRequest],
    files: Callable[[], httpx.AsyncBaseTransport],
    gemini: Callable[[], httpx2.AsyncBaseTransport],
    records: GeneratedRecords,
    *,
    seconds: float = _SECONDS,
) -> None:
    if type(seconds) not in (float, int) or not 0 < seconds <= _SECONDS:
        raise ValueError
    deadline = asyncio.get_running_loop().time() + seconds
    with ExitStack() as stack:
        async with asyncio.timeout_at(deadline):
            pin = records.ready()
            settings = restricted_settings()
            if len(settings.allowed_telegram_user_ids) != 1 or records.ready(settings) != pin:
                raise ValueError
            suppress_provider_logs()
            pillow = logging.getLogger("PIL")
            stack.callback(pillow.setLevel, pillow.level)
            pillow.setLevel(logging.WARNING)
            async with _configured_gemini(
                settings.require_gemini_api_key(),
                gemini,
                PRIMARY,
                one_shot=True,
                diagnostics=records.stats,
                extraction=EXTRACTION_V4,
                timeout=EXTENDED_TIMEOUT,
                max_image_bytes=EXTENDED_IMAGE_BYTES,
            ) as provider:
                trial = GeneratedTrial(settings, OnePNG(provider, pin, deadline, records), files)
                try:
                    await run_telegram(request, trial, "READY_FOR_TEST_PNG")
                except (asyncio.CancelledError, KeyboardInterrupt):
                    if trial.done:
                        records.interrupted()
                    raise
                if records.stats.dispatch_count != 1 or not trial.done:
                    raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)


def main(argv: list[str]) -> int:
    if argv == ["--check"]:
        try:
            GeneratedRecords(ROOT).ready()
        except FileExistsError:
            print("BLOCKED | G5.10 attempt already spent")
            return 1
        except Exception:
            print("BLOCKED | Check the approved PNG")
            return 1
        print(
            "READY OFFLINE | G5.10 | approved PNG verified | origin metadata excluded | "
            "unused | 1 request | 300 s"
        )
        return 0
    if argv != [_AUTHORIZE]:
        print("DISABLED")
        return 2
    try:
        asyncio.run(
            _session(_request, _https, _network_transport, GeneratedRecords(ROOT)), debug=False
        )
    except KeyboardInterrupt:
        print("INTERRUPTED | STOP AND REVIEW PRIVATE RECORDS")
        return 130
    except TimeoutError:
        print("SESSION_TIMEOUT | STOP AND REVIEW PRIVATE RECORDS")
        return 1
    except Exception:
        print("SESSION_FAILED | STOP AND REVIEW PRIVATE RECORDS")
        return 1
    print("SESSION_COMPLETE | dispatches 1 | payment unverified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
