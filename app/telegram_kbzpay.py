"""G5.9. The read-only check never loads settings. No runtime pin or reset command."""

import asyncio
import logging
import sys
from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path

import httpx
import httpx2
from telegram.request import BaseRequest

from app.bot.kbzpay import KBZPayTrial, OneJPEG
from app.errors import ProcessingError, ProcessingErrorCode
from app.gemini_experiment import _network_transport
from app.kbzpay_r2 import R2Records
from app.kbzpay_r3 import R3Records
from app.kbzpay_records import ROOT, PrivacyHoldError, Records
from app.logging_config import suppress_provider_logs
from app.providers.gemini import EXTENDED_TIMEOUT, PRIMARY, _configured_gemini
from app.providers.gemini_diagnostics import Diagnostics
from app.providers.gemini_schema import EXTRACTION_V3, EXTRACTION_V4
from app.telegram_experiment import _https, _request
from app.telegram_restricted import restricted_settings, run_telegram

_AUTHORIZE = "--authorize-g5-9-one-redacted-kbzpay"
_AUTHORIZE_R2 = "--authorize-g5-9-r2-one-redacted-kbzpay"
_AUTHORIZE_R3 = "--authorize-g5-9-r3-one-redacted-kbzpay"
_SECONDS = 300


async def _session(
    request: Callable[[], BaseRequest],
    files: Callable[[], httpx.AsyncBaseTransport],
    gemini: Callable[[], httpx2.AsyncBaseTransport],
    *,
    root: Path = ROOT,
    seconds: float = _SECONDS,
    r2: bool = False,
    r3: bool = False,
) -> None:
    if type(seconds) not in (float, int) or not 0 < seconds <= _SECONDS:
        raise ValueError
    deadline = asyncio.get_running_loop().time() + seconds
    original = Records(root)
    if r2 and r3:
        raise ValueError
    records = R3Records(root) if r3 else R2Records(root) if r2 else original
    with original.locked(), ExitStack() as stack:
        async with asyncio.timeout_at(deadline):
            pin = records.ready()
            settings = restricted_settings()
            if len(settings.allowed_telegram_user_ids) != 1 or records.ready(settings) != pin:
                raise ValueError
            suppress_provider_logs()
            pillow = logging.getLogger("PIL")
            stack.callback(pillow.setLevel, pillow.level)
            pillow.setLevel(logging.WARNING)
            stats = records.stats if isinstance(records, R2Records) else Diagnostics()
            async with _configured_gemini(
                settings.require_gemini_api_key(),
                gemini,
                PRIMARY,
                one_shot=True,
                diagnostics=stats,
                extraction=EXTRACTION_V4 if r2 or r3 else EXTRACTION_V3,
                timeout=EXTENDED_TIMEOUT,
            ) as provider:
                trial = KBZPayTrial(settings, OneJPEG(provider, pin, deadline, records), files)
                try:
                    await run_telegram(request, trial, "READY_FOR_REDACTED_JPEG")
                except (asyncio.CancelledError, KeyboardInterrupt):
                    if trial.done and isinstance(records, R2Records):
                        records.interrupted()
                    raise
                if stats.dispatch_count != 1 or not trial.done:
                    raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)


def main(argv: list[str]) -> int:
    if argv in (["--check"], ["--check-r2"], ["--check-r3"]):
        r2 = argv == ["--check-r2"]
        r3 = argv == ["--check-r3"]
        try:
            records = R3Records(ROOT) if r3 else R2Records(ROOT) if r2 else Records(ROOT)
            with Records(ROOT).locked():
                records.ready()
        except PrivacyHoldError:
            print("BLOCKED | Privacy hold, no active approval or check already spent")
            return 1
        except Exception:
            print("BLOCKED | Check private pin, input, permissions or prior reservation")
            return 1
        version = "G5.9-R3" if r3 else "G5.9-R2" if r2 else "G5.9"
        print(f"READY OFFLINE | {version} | approved JPEG verified | unused | 1 request | 300 s")
        return 0
    if argv not in ([_AUTHORIZE], [_AUTHORIZE_R2], [_AUTHORIZE_R3]):
        print("DISABLED")
        return 2
    try:
        asyncio.run(
            _session(
                _request,
                _https,
                _network_transport,
                r2=argv == [_AUTHORIZE_R2],
                r3=argv == [_AUTHORIZE_R3],
            ),
            debug=False,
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
