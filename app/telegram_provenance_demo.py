"""G5.12 restricted demo sessions. The readiness checks are offline and read-only.

    uv run --locked --offline python -m app.telegram_provenance_demo --check-demo-2

Each live flag needs separate owner authorization (docs/runbooks/G5.12-demo.md).
"""

import asyncio
import logging
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import ExitStack, asynccontextmanager

import httpx
import httpx2
from telegram.request import BaseRequest

from app.bot.provenance_demo import ProvenanceDemo
from app.errors import ProcessingError, ProcessingErrorCode
from app.gemini_experiment import _network_transport
from app.kbzpay_records import ROOT, Records
from app.logging_config import suppress_provider_logs
from app.origin.provenance import C2PAInspector, ProvenanceInspector
from app.provenance_demo_records import Demo2Records, DemoRecords, Sample
from app.providers.base import AIProvider
from app.providers.gemini import EXTENDED_TIMEOUT, PRIMARY, _configured_gemini
from app.providers.gemini_schema import EXTRACTION_V4
from app.schemas.origin import ProvenanceState
from app.telegram_experiment import _https, _request
from app.telegram_restricted import restricted_settings, run_telegram

_AUTHORIZE = "--authorize-g5-12-demo-1"
_AUTHORIZE_2 = "--authorize-g5-12-demo-2"
_SECONDS = 600


class SpentError(Exception):
    """Both checks are used. There is no reset."""


def readiness(records: DemoRecords, inspector: ProvenanceInspector) -> list[str]:
    """Verify both files and run the real provenance check. Writes nothing."""
    samples = records.samples()
    spent = records.spent()
    if len(spent) == len(samples):
        raise SpentError
    records.check_history()
    lines = []
    for sample in samples:
        evidence = inspector.inspect(records.verified_input(sample), sample.format)
        if evidence.state is ProvenanceState.CHECK_UNAVAILABLE:
            raise ValueError
        use = "used" if sample.key in spent else "unused"
        lines.append(f"{sample.name} | verified | provenance {evidence.state} | {use}")
    return lines


async def _session(
    request: Callable[[], BaseRequest],
    files: Callable[[], httpx.AsyncBaseTransport],
    gemini: Callable[[], httpx2.AsyncBaseTransport],
    records: DemoRecords,
    *,
    seconds: float = _SECONDS,
    inspector: ProvenanceInspector | None = None,
) -> int:
    if type(seconds) not in (float, int) or not 0 < seconds <= _SECONDS:
        raise ValueError
    deadline = asyncio.get_running_loop().time() + seconds
    checker = inspector if inspector is not None else C2PAInspector()
    # The approval folder doubles as the one-process lock. It is never written.
    with Records(records.root).locked(), ExitStack() as stack:
        async with asyncio.timeout_at(deadline):
            readiness(records, checker)
            settings = restricted_settings()
            if len(settings.allowed_telegram_user_ids) != 1:
                raise ValueError
            for sample in records.samples():
                records.verified_input(sample, settings)
            suppress_provider_logs()
            pillow = logging.getLogger("PIL")
            stack.callback(pillow.setLevel, pillow.level)
            pillow.setLevel(logging.WARNING)
            key = settings.require_gemini_api_key()

            @asynccontextmanager
            async def one_request(sample: Sample) -> AsyncIterator[AIProvider]:
                async with _configured_gemini(
                    key,
                    gemini,
                    PRIMARY,
                    one_shot=True,
                    diagnostics=records.stats[sample.key],
                    extraction=EXTRACTION_V4,
                    timeout=EXTENDED_TIMEOUT,
                    max_image_bytes=sample.max_image_bytes,
                ) as provider:
                    yield provider

            demo = ProvenanceDemo(settings, one_request, files, records, deadline, checker)
            await run_telegram(request, demo, "READY_FOR_DEMONSTRATION")
            counts = [stats.dispatch_count for stats in records.stats.values()]
            if any(count > 1 for count in counts):
                raise ProcessingError(ProcessingErrorCode.INTERNAL_ERROR)
            return sum(counts)


def main(argv: list[str]) -> int:
    if argv in (["--check"], ["--check-demo-2"]):
        records = Demo2Records(ROOT) if argv == ["--check-demo-2"] else DemoRecords(ROOT)
        try:
            with Records(ROOT).locked():
                lines = readiness(records, C2PAInspector())
        except SpentError:
            print(f"BLOCKED | {records.run} checks already spent")
            return 1
        except Exception:
            print("BLOCKED | Check approvals, approved files, trust list or sandbox")
            return 1
        print(f"READY OFFLINE | {records.run} | at most 1 request per image | {_SECONDS} s")
        print("\n".join(lines))
        return 0
    if argv not in ([_AUTHORIZE], [_AUTHORIZE_2]):
        print("DISABLED")
        return 2
    records = Demo2Records(ROOT) if argv == [_AUTHORIZE_2] else DemoRecords(ROOT)
    try:
        sent = asyncio.run(_session(_request, _https, _network_transport, records), debug=False)
    except KeyboardInterrupt:
        print("INTERRUPTED | STOP AND REVIEW PRIVATE RECORDS")
        return 130
    except TimeoutError:
        print("SESSION_TIMEOUT | STOP AND REVIEW PRIVATE RECORDS")
        return 1
    except Exception:
        print("SESSION_FAILED | STOP AND REVIEW PRIVATE RECORDS")
        return 1
    print(f"SESSION_COMPLETE | dispatches {sent} | payment unverified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
