"""G5.9-R2 with generated JPEG and synthetic G5.9 and R1 history only."""

import asyncio
import base64
import json
from pathlib import Path
from unittest.mock import patch

import httpx2
import pytest
from app import gemini_kbzpay, telegram_kbzpay
from app.errors import ProcessingError
from app.kbzpay_records import Records
from app.providers.gemini_schema import EXTRACTION_V4, PROMPT_V4
from app.schemas.provider import ProviderAnalysis

from tests.unit.test_g54_eval_runner import CLAIMS
from tests.unit.test_g56_validation import _invoke
from tests.unit.test_g59_kbzpay import Run, doc
from tests.unit.test_g59_kbzpay import image as image
from tests.unit.test_g59_kbzpay import records as records
from tests.unit.test_gemini import KEY, MARKER, Local, envelope


def body(clock: str | None, original: str, language: str = "ENGLISH") -> dict[str, object]:
    return {
        **CLAIMS,
        "languages": [language],
        "transaction": {
            **CLAIMS["transaction"],
            "transaction_time": clock,
            "original_datetime_text": original,
        },
    }


@pytest.mark.parametrize(
    ("language", "printed", "clock", "expected"),
    [
        ("ENGLISH", "3:05 PM", "15:05", "15:05:00"),
        ("ENGLISH", "12:01 AM +06:30", "00:01+06:30", "00:01:00+06:30"),
        ("BURMESE", "ညနေ ၃:၁၅", "15:15", "15:15:00"),
        ("BURMESE", "၁၂:၁၅ +၀၆:၃၀", "12:15+06:30", "12:15:00+06:30"),
        ("ENGLISH", "2025-01-11", None, None),
    ],
)
def test_time_contract(
    language: str, printed: str, clock: str | None, expected: str | None
) -> None:
    claims, stats, sent = _invoke(body(clock, printed, language), EXTRACTION_V4)
    assert isinstance(claims, ProviderAnalysis)
    assert stats.analysis_validated
    tx = ProviderAnalysis.model_validate(claims).transaction
    assert tx is not None
    assert tx.original_datetime_text == printed
    assert (tx.transaction_time.isoformat() if tx.transaction_time else None) == expected
    assert "Never infer a timezone" in PROMPT_V4
    assert "HH:MM" in PROMPT_V4
    schema = sent["generationConfig"]["responseJsonSchema"]
    clock_schema = schema["$defs"]["ExtractedTransaction"]["properties"]["transaction_time"]
    assert "format" not in clock_schema["anyOf"][0]
    assert "explicitly printed" in clock_schema["description"]


@pytest.fixture
def history(records: Records, monkeypatch: pytest.MonkeyPatch) -> Records:
    with records.locked():
        records.reserve(records.ready())
        records.outcome({"assessment": None, "error": "INVALID_PROVIDER_OUTPUT"})
    # Reproduce the prior diagnostic shape with a fictional value. R1 retained no raw time.
    local = Local(
        httpx2.Response(200, json=envelope(json.dumps(body("10:20+06:30", "10:20 +06:30"))))
    )
    asyncio.run(gemini_kbzpay._run(lambda: local, records.root))
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN")
    return records


def launch(test: Run) -> None:
    asyncio.run(
        telegram_kbzpay._session(
            test.request, lambda: test.files, test.gemini, root=test.db.root, seconds=4, r2=True
        )
    )


def snapshot(root: Path) -> dict[Path, bytes]:
    return {
        p: p.read_bytes()
        for folder in ("g5.9-kbzpay", "g5.9-r1")
        for p in (root / folder).iterdir()
    }


@pytest.mark.parametrize("valid", [True, False])
def test_r2_once(
    history: Records, image: bytes, valid: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.unit.test_telegram import TOKEN

    before = snapshot(history.root)
    assert telegram_kbzpay.main(["--check"]) == 1
    assert telegram_kbzpay.main(["--check-r2"]) == 0
    assert not (history.root / "g5.9-r2").exists()
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN.get_secret_value())
    test = Run(history, image, doc(image), doc(image))
    value = "00:01+06:30" if valid else MARKER
    data = body(value, "12:01 AM +06:30")
    test.gemini.responses[0] = lambda: httpx2.Response(200, json=envelope(json.dumps(data)))
    if valid:
        launch(test)
        assert "2025-01-11 00:01:00+06:30" in test.api.texts[-1]
        assert "Payment remains unverified" in test.api.texts[-1]
    else:
        with pytest.raises(ProcessingError):
            launch(test)
        assert "No assessment was performed" in test.api.texts[-1]
    assert "1/1" in test.api.texts[-1]
    (local,) = test.gemini.clients
    (req,) = local.requests
    sent = json.loads(req.content)
    assert sent["systemInstruction"]["parts"] == [{"text": PROMPT_V4}]
    inline = sent["contents"][0]["parts"][0]["inlineData"]
    assert base64.urlsafe_b64decode(inline["data"]) == image
    assert snapshot(history.root) == before
    raw = (history.root / "g5.9-r2/diagnostics.json").read_text()
    for private in (MARKER, KEY, "00010003", "00:01", "12:01", "1460.00"):
        assert private not in raw
    report = json.loads(raw)
    assert report["run"] == "G5.9-R2"
    assert report["extraction"] == "extraction-v4"
    assert report["policy"] == "G5.6-v3"
    assert report["dispatch_count"] == 1
    assert report["http_status"] == 200
    assert report["service_revalidated"] is valid
    assert report["candidate_json"] == "PASSED"
    if valid:
        assert report["validated_result"]["extracted"]["transaction_time"]
    else:
        assert report["validation_issues"] == [
            {"location": "transaction.transaction_time", "type": "time_format"}
        ]
    assert telegram_kbzpay.main(["--check-r2"]) == 1
    with pytest.raises(FileExistsError):
        launch(test)
    assert len(local.requests) == 1


@pytest.mark.parametrize("change", ["hold", "pin", "original", "r1", "jpeg", "reserved"])
def test_blocks_drift(history: Records, image: bytes, change: str) -> None:
    path = {
        "hold": history.folder / "privacy-withdrawn",
        "pin": history.folder / "pin.json",
        "original": history.folder / "outcome.json",
        "r1": history.root / "g5.9-r1/diagnostics.json",
        "jpeg": history.root / "g5.9-input/kbzpay-redacted.jpeg",
        "reserved": history.root / "g5.9-r1/reserved.json",
    }[change]
    path.write_bytes(b"{}")
    with patch.object(telegram_kbzpay, "restricted_settings") as load:
        with pytest.raises((ValueError, PermissionError, ProcessingError)):
            launch(Run(history, image))
        load.assert_not_called()
    assert telegram_kbzpay.main(["--check-r2"]) == 1


def test_cancelled(history: Records, image: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.unit.test_telegram import TOKEN

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN.get_secret_value())
    with (
        patch("app.bot.kbzpay.ReceiptAssessmentService.assess", side_effect=asyncio.CancelledError),
        pytest.raises(asyncio.CancelledError),
    ):
        launch(Run(history, image, doc(image)))
    report = json.loads((history.root / "g5.9-r2/diagnostics.json").read_text())
    assert report["failure"] == "CANCELLED"
    assert report["dispatch_count"] == 0
    assert telegram_kbzpay.main(["--check-r2"]) == 1


def test_r2_exact_authorization() -> None:
    with patch.object(telegram_kbzpay, "_session") as session:
        assert telegram_kbzpay.main([telegram_kbzpay._AUTHORIZE_R2, "extra"]) == 2
        session.assert_not_called()
