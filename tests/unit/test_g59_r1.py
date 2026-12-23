"""G5.9-R1 mock SDK transport, temporary private state and generated JPEG only."""

import asyncio
import base64
import json
import os
from pathlib import Path
from unittest.mock import patch

import httpx2
import pytest
from app import gemini_kbzpay as runner
from app.errors import ProcessingError
from app.kbzpay_records import NAME, Records
from app.providers.gemini_schema import PROMPT_V3

from tests.unit.test_g54_eval_runner import CLAIMS
from tests.unit.test_g59_kbzpay import image as image
from tests.unit.test_g59_kbzpay import records as records
from tests.unit.test_gemini import KEY, MARKER, Local, envelope


@pytest.fixture
def prior(records: Records, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(os, "environ", {"GEMINI_API_KEY": KEY})
    with records.locked():
        records.reserve(records.ready())
        records.outcome({"assessment": None, "error": "INVALID_PROVIDER_OUTPUT"})
    return records.root


def run(root: Path, response: httpx2.Response | Exception) -> dict[str, object]:
    db = Records(root)
    before = {p: p.read_bytes() for p in db.folder.iterdir()}
    local = Local(response)
    report = asyncio.run(runner._run(lambda: local, root))
    assert {p: p.read_bytes() for p in db.folder.iterdir()} == before
    assert report["dispatch_count"] == 1
    (req,) = local.requests
    body = json.loads(req.content)
    assert body["systemInstruction"]["parts"] == [{"text": PROMPT_V3}]
    inline = body["contents"][0]["parts"][0]["inlineData"]
    assert inline["mime_type"] == "image/jpeg"
    assert base64.urlsafe_b64decode(inline["data"]) == (root / "g5.9-input" / NAME).read_bytes()
    assert "gemini-3.5-flash-lite" in str(req.url)
    path = root / "g5.9-r1/diagnostics.json"
    assert path.stat().st_mode & 0o777 == 0o600
    raw = path.read_text()
    assert json.loads(raw) == report
    for secret in (MARKER, KEY, "00010003", "1460.00", inline["data"]):
        assert secret not in raw
    with pytest.raises(ValueError, match=r"^$"):
        asyncio.run(runner._run(lambda: local, root))
    assert len(local.requests) == 1
    return report


def test_valid(prior: Path) -> None:
    report = run(prior, httpx2.Response(200, json=envelope(json.dumps(CLAIMS))))
    assert report["http_status"] == 200
    assert report["body_complete"]
    assert report["finish_reason"] == "STOP"
    assert report["candidate_json"] == "PASSED"
    assert report["service_revalidated"]
    result = report["validated_result"]
    assert isinstance(result, dict)
    assert result["receipt_recognized"]
    assert result["assessment"] == "INCONCLUSIVE"


def test_schema(prior: Path) -> None:
    invalid = {**CLAIMS, MARKER: KEY, "transaction": {**CLAIMS["transaction"], "amount": MARKER}}
    report = run(prior, httpx2.Response(200, json=envelope(json.dumps(invalid))))
    assert report["candidate_json"] == "PASSED"
    assert report["validation_stage"] == "SCHEMA"
    assert report["validation_issues"] == [
        {"location": "transaction.amount", "type": "money_format"},
        {"location": "<unknown>", "type": "extra_forbidden"},
    ]
    assert report["error"] == "INVALID_PROVIDER_OUTPUT"
    assert report["validated_result"] is None


def test_json(prior: Path) -> None:
    report = run(prior, httpx2.Response(200, json=envelope(MARKER)))
    assert report["candidate_json"] == "FAILED"
    assert report["validation_stage"] == "JSON"
    assert not report["schema_validated"]


def test_incomplete(prior: Path) -> None:
    report = run(prior, httpx2.Response(200, json=envelope(MARKER, "MAX_TOKENS")))
    assert report["body_complete"]
    assert report["finish_reason"] == "MAX_TOKENS"
    assert report["envelope_reason"] == "FINISH_NOT_STOP"
    assert report["candidate_json"] == "NOT_REACHED"


def test_unavailable(prior: Path) -> None:
    report = run(prior, httpx2.Response(503, text=MARKER))
    assert report["http_status"] == 503
    assert report["error"] == "PROVIDER_UNAVAILABLE"
    assert report["candidate_json"] == "NOT_REACHED"


def test_no_headers(prior: Path) -> None:
    report = run(prior, httpx2.ReadTimeout(MARKER))
    assert report["http_status"] is None
    assert not report["body_complete"]
    assert report["error"] == "PROVIDER_TIMEOUT"


@pytest.mark.parametrize("change", ["hold", "input", "outcome", "reservation", "pin"])
def test_reject_change(prior: Path, change: str) -> None:
    folder = Records(prior).folder
    path = {
        "hold": folder / "privacy-withdrawn",
        "input": prior / "g5.9-input" / NAME,
        "outcome": folder / "outcome.json",
        "reservation": folder / "reserved.json",
        "pin": folder / "pin.json",
    }[change]
    path.write_bytes(b"{}")
    with (
        patch.object(runner, "load_settings") as settings,
        pytest.raises((ValueError, PermissionError, ProcessingError)),
    ):
        asyncio.run(runner._run(lambda: Local(httpx2.Response(200)), prior))
    settings.assert_not_called()
    assert not (prior / "g5.9-r1").exists()


def test_cancelled_before_dispatch(prior: Path) -> None:
    def cancel() -> Local:
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(runner._run(cancel, prior))
    report = json.loads((prior / "g5.9-r1/diagnostics.json").read_bytes())
    assert report["dispatch_count"] == 0
    assert report["failure"] == "CANCELLED"


def test_disabled() -> None:
    with patch.object(runner, "_run") as run_mock:
        for argv in ([], ["--live"], [runner._AUTHORIZE, "extra"]):
            assert runner.main(argv) == 2
    run_mock.assert_not_called()
