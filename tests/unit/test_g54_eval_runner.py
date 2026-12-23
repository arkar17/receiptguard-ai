"""G5.4 post-improvement runner: local mock transports and pytest temporary roots only."""

import asyncio
import fcntl
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch

import httpx2
import pytest
from app.errors import ProcessingError
from app.errors import ProcessingErrorCode as Code
from app.providers.gemini_schema import PROMPT_V2
from app.schemas.enums import AssessmentStatus
from tools import development_eval as base
from tools import development_eval_v2 as runner
from tools.dataset import load

from tests.unit.test_development_eval import inputs as inputs
from tests.unit.test_gemini import KEY, MARKER, Local, envelope

CLAIMS: dict[str, Any] = {
    "document_type": "PAYMENT_RECEIPT",
    "languages": ["ENGLISH"],
    "quality": "READABLE",
    "transaction": {
        "provider_name": MARKER,
        "amount": "1460.00",
        "original_amount_text": "1,460.00",
        "original_amount_line": "1,460.00 MMK",
        "currency": "MMK",
        "original_currency_text": "MMK",
        "transaction_reference": "00010003",
        "transaction_date": "2025-01-11",
        "original_datetime_text": "2025-01-11",
    },
    "observations": [
        {
            "category": "TEXT_INCONSISTENCY",
            "severity": "INFORMATIONAL",
            "description": MARKER,
            "supporting_excerpt": KEY,
            "indicator": "FORMATTING_VARIATION",
        }
    ],
}


def ok() -> httpx2.Response:
    body = envelope(json.dumps(CLAIMS))
    body["usageMetadata"] = {
        "promptTokenCount": 10,
        "candidatesTokenCount": 5,
        "totalTokenCount": 15,
    }
    return httpx2.Response(200, json=body)


def invalid() -> httpx2.Response:
    bad = json.loads(json.dumps(CLAIMS))
    bad["transaction"]["amount"] = "၁,၄၆၀.၀၀"  # noqa: RUF001 - intentional Myanmar digits
    body = envelope(json.dumps(bad, ensure_ascii=False))
    body["usageMetadata"] = {"totalTokenCount": 99}
    return httpx2.Response(200, json=body)


class Script:
    """One fresh local transport per dispatch, answering from an ordered script."""

    def __init__(self, responses: dict[int, Callable[[], httpx2.Response]] | None = None):
        self.responses = responses or {}
        self.clients: list[Local] = []

    def __call__(self) -> Local:
        index = len(self.clients)
        client = Local(self.responses.get(index, ok)())
        self.clients.append(client)
        return client


def run(factory: Any, authorized: int = 14) -> runner.ReportV2:
    return asyncio.run(runner._run(factory, authorized=authorized))


def files(sub: str) -> list[str]:
    return sorted(p.name for p in (runner._output() / sub).iterdir())


def test_full_mock_run(inputs: Path) -> None:
    script = Script()
    report = run(script)
    assert report.stop == "completed"
    assert len(script.clients) == len(report.rows) == report.dispatched == report.reserved == 14
    assert report.mode == "MOCK - NOT AI PERFORMANCE"
    assert (report.extraction, report.policy) == ("extraction-v2", "G5.4-v2")
    assert "G5.3.2 baseline" in report.history
    assert "partial and incomplete" in report.history
    first = report.rows[0]
    assert first.status is AssessmentStatus.NO_OBVIOUS_ANOMALIES
    assert first.reason is not None
    assert first.reason.value == "BENIGN_NOTES_ONLY"
    assert first.amount_check is not None
    assert first.amount_check.value == "CONSISTENT"
    assert first.amount_transcription == "exact"
    assert first.fields["original_amount_text"] == "match"
    assert first.fields["original_amount_line"] == "match"
    assert first.fields["full_amount_span"] == "match"
    assert first.finish_reason == "STOP"
    assert first.total_tokens == 15
    assert report.tallies["amount_transcription"]["exact"] >= 1
    for client in script.clients:
        (request,) = client.requests
        assert json.loads(request.content)["systemInstruction"]["parts"] == [{"text": PROMPT_V2}]
    assert (
        files("reservations")
        == files("rows")
        == sorted(f"{s.sample_id}.json" for s in load().samples if s.partition == "development")
    )
    for name in ("report.json", "report.md"):
        text = (runner._output() / name).read_text()
        assert MARKER not in text
        assert KEY not in text
    assert (
        runner.ReportV2.model_validate_json((runner._output() / "report.json").read_bytes())
        == report
    )
    assert oct(runner._output().stat().st_mode & 0o777) == "0o700"


def test_independent_failures_continue(inputs: Path) -> None:
    script = Script({1: invalid, 3: lambda: httpx2.Response(503, json={})})
    report = run(script)
    assert report.stop == "completed"
    assert len(script.clients) == 14
    bad = report.rows[1]
    assert (bad.failure, bad.error) == ("invalid_response", Code.INVALID_PROVIDER_OUTPUT)
    assert bad.validation_stage is not None
    assert bad.validation_stage.value == "SCHEMA"
    assert [(i.path, i.kind) for i in bad.validation_issues] == [
        ("transaction.amount", "money_format")
    ]
    assert bad.total_tokens == 99
    assert report.rows[3].failure == "provider_failure"
    assert report.overall.counts["invalid_responses"] == 1
    assert report.overall.counts["provider_failures"] == 1
    text = (runner._output() / "rows" / f"{bad.sample_id}.json").read_text()
    assert "၁,၄၆၀" not in text
    assert MARKER not in text


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (lambda: httpx2.Response(429, json={}), Code.PROVIDER_RATE_LIMITED),
        (lambda: httpx2.Response(401, json={}), Code.INTERNAL_ERROR),
        (lambda: httpx2.Response(403, json={}), Code.INTERNAL_ERROR),
    ],
)
def test_unsafe_failures_stop(inputs: Path, response: Any, error: Code) -> None:
    script = Script({2: response})
    report = run(script)
    assert report.stop == "unsafe_failure"
    assert len(script.clients) == len(report.rows) == 3
    assert report.rows[-1].error is error
    assert len(files("reservations")) == 3


def test_consecutive_failure_breaker(inputs: Path) -> None:
    script = Script({n: invalid for n in range(5)})
    report = run(script)
    assert report.stop == "consecutive_failures"
    assert len(script.clients) == runner.MAX_CONSECUTIVE_FAILURES


def test_integrity_failure_stops(inputs: Path) -> None:
    script = Script()
    original = base._Capture.analyze
    calls = 0

    async def tamper(self: base._Capture, document: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 2:
            self.digest = "0" * 64
        return await original(self, document)

    with patch.object(base._Capture, "analyze", tamper):
        report = run(script)
    assert report.stop == "unsafe_failure"
    assert report.rows[-1].failure == "input_failure"
    assert report.rows[-1].attempts == 0
    assert len(report.rows) == 2
    # The transport is composed, but the mismatched bytes are never sent.
    assert [len(c.requests) for c in script.clients] == [1, 0]


def test_cumulative_budget_and_no_duplicates(inputs: Path) -> None:
    first = Script({2: invalid})
    report = run(first, authorized=4)
    assert report.stop == "budget"
    assert len(first.clients) == report.reserved == 4
    # Repeating the same authorization dispatches nothing more.
    again = Script()
    assert run(again, authorized=4).stop == "budget"
    assert again.clients == []
    # A larger explicit cumulative authorization continues with new samples only.
    more = Script()
    report = run(more, authorized=6)
    assert len(more.clients) == 2
    assert report.reserved == 6 == len(report.rows)
    assert report.rows[2].failure == "invalid_response"  # Recorded, never retried.
    seen = [r.sample_id for r in report.rows]
    assert len(seen) == len(set(seen))


def test_crashed_reservation_is_never_retried(inputs: Path) -> None:
    script = Script()

    async def crash(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("simulated hard stop after reservation")

    with patch.object(runner, "_one", crash), pytest.raises(RuntimeError):
        run(script)
    assert files("reservations") == ["f01-clean.json"]
    assert files("rows") == []
    report = json.loads((runner._output() / "report.json").read_text())
    assert report["stop"] == "error"
    assert report["uncertain"] == ["f01-clean"]
    resumed = run(Script(), authorized=3)
    assert resumed.uncertain == ("f01-clean",)
    assert [r.sample_id for r in resumed.rows] == ["f01-modified", "f01-low_quality"]
    assert resumed.reserved == 3


def test_cancellation_records_and_stops(inputs: Path) -> None:
    async def cancel(_request: httpx2.Request) -> httpx2.Response:
        raise asyncio.CancelledError

    factory = Mock(side_effect=lambda: httpx2.MockTransport(cancel))
    with pytest.raises(asyncio.CancelledError):
        run(factory)
    assert factory.call_count == 1
    row = json.loads((runner._output() / "rows" / "f01-clean.json").read_text())
    assert row["failure"] == "cancelled"
    assert json.loads((runner._output() / "report.json").read_text())["stop"] == "cancelled"


def test_concurrent_run_refused(inputs: Path) -> None:
    folder = runner._private_dir(runner._output())
    descriptor = os.open(folder / "run.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        factory = Mock()
        with pytest.raises(FileExistsError):
            run(factory)
        factory.assert_not_called()
    finally:
        os.close(descriptor)


@pytest.mark.parametrize("target", ["mode", "digest", "unknown", "orphan_row", "row_identity"])
def test_tampered_ledger_refused(inputs: Path, target: str) -> None:
    run(Script(), authorized=2)
    folder = runner._output()
    reservation = folder / "reservations" / "f01-clean.json"
    if target == "mode":
        data = json.loads(reservation.read_text())
        data["mode"] = "LIVE DEVELOPMENT"
        reservation.write_text(json.dumps(data))
    elif target == "digest":
        data = json.loads(reservation.read_text())
        data["sha256"] = "0" * 64
        reservation.write_text(json.dumps(data))
    elif target == "unknown":
        (folder / "reservations" / "f03-clean.json").write_text("{}")
    elif target == "orphan_row":
        (folder / "reservations" / "f01-modified.json").unlink()
    else:
        row = folder / "rows" / "f01-clean.json"
        data = json.loads(row.read_text())
        data["language"] = "my"
        row.write_text(json.dumps(data))
    factory = Mock()
    with pytest.raises(ValueError, match=r"reservation|row"):
        run(factory, authorized=14)
    factory.assert_not_called()


def test_unsafe_output_directory(inputs: Path) -> None:
    folder = runner._output()
    folder.mkdir(mode=0o755)
    folder.chmod(0o755)
    factory = Mock()
    with pytest.raises(ValueError, match="unsafe output"):
        run(factory)
    factory.assert_not_called()


def test_baseline_preserved_and_checked(inputs: Path) -> None:
    assert runner.baseline_state() == f"baseline 0/{len(runner.BASELINE)} present and unchanged"
    target = inputs.parent / "g5.3.2-run" / "results.json"
    target.parent.mkdir()
    target.write_text("tampered")
    factory = Mock()
    with pytest.raises(ValueError, match="integrity"):
        run(factory)
    factory.assert_not_called()
    assert not runner._output().exists()
    assert runner._output().name not in {name.split("/")[0] for name in runner.BASELINE}


def test_held_out_never_planned(inputs: Path) -> None:
    plan = base._plan()
    runner._check_plan(plan)
    held = next(s for s in load().samples if s.partition == "held_out")
    with pytest.raises(ValueError, match="development plan"):
        runner._check_plan((*plan[:-1], (held, b"")))
    with pytest.raises(ValueError, match="development plan"):
        runner._check_plan(plan[:-1])


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["--live"],
        [runner.AUTHORIZATION],
        [runner.AUTHORIZATION, "--max-dispatches", "15"],
        [runner.AUTHORIZATION, "--max-dispatches", "0"],
        [runner.AUTHORIZATION, "--max-dispatches", "-1"],
        [runner.AUTHORIZATION, "--max-dispatches", "3", "image.png"],
        ["--authorize-g5-3-2-r1-remaining-once", "--max-dispatches", "3"],
    ],
)
def test_cli_disabled(args: list[str]) -> None:
    with patch.object(runner, "_run") as start:
        assert runner.main(args) == 2
    start.assert_not_called()


def test_live_requires_authorization_and_budget() -> None:
    with (
        patch.object(base, "_network_transport") as network,
        patch.object(base, "_plan") as plan,
    ):
        with pytest.raises(ProcessingError):
            asyncio.run(runner._run(network))
        with pytest.raises(ProcessingError):
            asyncio.run(runner._run(network, authorization=runner.AUTHORIZATION, authorized=15))
    plan.assert_not_called()
    network.assert_not_called()


def test_check_is_offline(inputs: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with patch.object(base, "_runtime") as runtime:
        assert runner.main(["--check"]) == 0
    runtime.assert_not_called()
    out = capsys.readouterr().out
    assert out.startswith("READY OFFLINE | G5.4-DEV-1 | baseline 0/9")
    assert "not started" in out
    assert "f03" not in out
    assert "f06" not in out
    assert not runner._output().exists()
