"""G5.9-R1 direct Gemini diagnostic. No Telegram, retries, raw output or reset path."""

import asyncio
import json
import os
import sys
from collections.abc import Callable
from pathlib import Path

import httpx2

from app.config import load_settings
from app.errors import ProcessingError, ProcessingErrorCode
from app.gemini_experiment import _CONFLICTS, _network_transport
from app.kbzpay_records import (
    MIME,
    NAME,
    ROOT,
    Pin,
    Records,
    _read,
    _serialize,
    candidate,
    check_hold,
    evaluate,
)
from app.logging_config import suppress_provider_logs
from app.providers.gemini import _UNSAFE_ENV, EXTENDED_TIMEOUT, PRIMARY, _configured_gemini
from app.providers.gemini_diagnostics import Failure, ValidationDiagnostics
from app.providers.gemini_schema import EXTRACTION_V3
from app.providers.validation_diagnostics import Stage
from app.schemas.document import ReceiptDocument
from app.services.assessment import POLICY_V3, _assess
from app.services.file_inspection import ReceiptUpload
from app.services.image_inspection import inspect_image
from app.services.local_quality import screen_image
from app.services.provider_invocation import ProviderInvocationService

_AUTHORIZE = "--authorize-g5-9-r1-one-gemini-diagnostic"


class _DiagnosticRecords(Records):
    @property
    def folder(self) -> Path:
        return self.root / "g5.9-r1"

    def claim(self) -> None:
        # Exclusive directory creation already spent the attempt, even on a crash.
        self._write("reserved.json", {"run": "G5.9-R1", "limit": 1})
        parent = os.open(self.root, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)


def _prior(original: Records, pin: Pin) -> None:
    check_hold(original.root)
    folder = original.folder
    if {p.name for p in folder.iterdir()} != {"pin.json", "reserved.json", "outcome.json"}:
        raise ValueError
    for name in ("pin.json", "reserved.json"):
        if _read(folder / name, 2048) != _serialize(pin.record()):
            raise ValueError
    if _read(folder / "outcome.json", 2048) != _serialize(
        {"assessment": None, "error": "INVALID_PROVIDER_OUTPUT"}
    ):
        raise ValueError


def _report(stats: ValidationDiagnostics, result: dict[str, object] | None) -> dict[str, object]:
    stage = stats.validation_stage
    parsed = "NOT_REACHED"
    if stage is Stage.JSON:
        parsed = "FAILED"
    elif stage is Stage.SCHEMA or stats.analysis_validated:
        parsed = "PASSED"
    elif stats.candidate_accepted and stage is None:
        parsed = "UNCONFIRMED"
    return {
        "run": "G5.9-R1",
        "model": PRIMARY,
        "extraction": EXTRACTION_V3.version,
        "policy": POLICY_V3,
        "dispatch_count": stats.dispatch_count,
        "http_status": stats.http_status,
        "headers_received": stats.headers_received,
        "body_complete": stats.body_complete,
        "finish_reason": stats.finish_reason,
        "candidate_accepted": stats.candidate_accepted,
        "envelope_reason": stats.envelope_reason,
        "candidate_json": parsed,
        "validation_stage": stage,
        "validation_issues": [
            {"location": path, "type": kind} for path, kind in stats.validation_issues
        ],
        "schema_validated": stats.analysis_validated,
        "service_revalidated": stats.service_revalidated,
        "failure": stats.failure,
        "error": stats.code,
        "validated_result": result,
    }


async def _run(transport: Callable[[], httpx2.AsyncBaseTransport], root: Path) -> dict[str, object]:
    original = Records(root)
    diagnostic = _DiagnosticRecords(root)
    with original.locked():
        if os.path.lexists(diagnostic.folder) or any(
            name in os.environ for name in (*_CONFLICTS, *_UNSAFE_ENV)
        ):
            raise ValueError
        pin = original.approved_pin()
        _prior(original, pin)
        if candidate(root) != pin:
            raise ValueError
        settings = load_settings(env_file=None)
        key = settings.require_gemini_api_key()
        value = key.get_secret_value()
        if not value.isascii() or not value.isprintable() or " " in value:
            raise ValueError
        data = _read(root / "g5.9-input" / NAME, 1024 * 1024)
        if not pin.matches(data):
            raise ValueError
        image = inspect_image(ReceiptUpload(data, NAME, MIME), settings)
        document = ReceiptDocument(format=image.format, content=data)
        screen = screen_image(data, image.format)
        stats = ValidationDiagnostics()
        result = None
        suppress_provider_logs()
        with diagnostic.locked(create=True):
            diagnostic.claim()
            try:
                async with _configured_gemini(
                    key,
                    transport,
                    PRIMARY,
                    one_shot=True,
                    diagnostics=stats,
                    extraction=EXTRACTION_V3,
                    timeout=EXTENDED_TIMEOUT,
                ) as provider:
                    _prior(original, pin)
                    claims = await ProviderInvocationService(provider).analyze(document)
                    stats.service_revalidated = True
                    assessment = _assess(document.document_id, image, claims, POLICY_V3, screen)
                    result = evaluate(claims, assessment)
            except ProcessingError as exc:
                stats.fail(exc.code)
            except (asyncio.CancelledError, KeyboardInterrupt):
                stats.failure = Failure.CANCELLED
                raise
            except Exception:
                stats.fail(ProcessingErrorCode.INTERNAL_ERROR)
            finally:
                report = _report(stats, result)
                diagnostic._write("diagnostics.json", report)
            return report


def main(argv: list[str]) -> int:
    if argv != [_AUTHORIZE]:
        print("DISABLED")
        return 2
    try:
        report = asyncio.run(_run(_network_transport, ROOT), debug=False)
    except (KeyboardInterrupt, asyncio.CancelledError):
        print("INTERRUPTED | DO NOT RETRY")
        return 130
    except Exception:
        print("BLOCKED OR INCOMPLETE | REVIEW PRIVATE STATE | DO NOT RETRY")
        return 1
    print(json.dumps(report, sort_keys=True))
    return 0 if report["validated_result"] is not None and report["failure"] is None else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
