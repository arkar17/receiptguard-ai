"""G5.6 targeted runner and acceptance criteria: local mock transports and temporary roots only."""

import asyncio
import json
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch

import httpx2
import pytest
from app.errors import ProcessingError
from app.providers.gemini_schema import PROMPT_V3
from app.schemas.enums import AssessmentStatus, DecisionReason, LocalQuality
from tools import development_eval as base
from tools import targeted_eval_v3 as runner
from tools.dataset import HELD_OUT, load
from tools.metrics_v2 import Issue
from tools.metrics_v3 import CRITERIA, ResultV3, evaluate, verdict
from tools.preserved_artifacts import G54_DEV_1, PRESERVED

from tests.unit.test_development_eval import inputs as inputs
from tests.unit.test_g54_eval_runner import Script, invalid
from tests.unit.test_gemini import KEY, MARKER


@pytest.fixture(autouse=True)
def no_pause(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner, "PAUSE_SECONDS", 0)


def run(factory: Any, authorized: int = 6) -> runner.ReportV3:
    return asyncio.run(runner._run(factory, authorized=authorized))


def files(sub: str) -> list[str]:
    return sorted(p.name for p in (runner._output() / sub).iterdir())


def outcomes(report: runner.ReportV3) -> dict[str, str]:
    return {c.code: c.outcome for c in report.criteria}


def test_plan_is_six_development_samples() -> None:
    assert len(runner.SAMPLES) == runner.CEILING == 6
    dev = {s.sample_id for s in load().samples if s.partition == "development"}
    assert set(runner.SAMPLES) <= dev
    assert all(int(s[1:3]) not in HELD_OUT for s in runner.SAMPLES)


def test_full_mock_run(inputs: Path) -> None:
    script = Script()
    report = run(script)
    assert report.stop == "completed"
    assert len(script.clients) == report.dispatched == report.reserved == 6
    assert [r.sample_id for r in report.rows] == list(runner.SAMPLES)
    assert (report.extraction, report.policy, report.timeout) == (
        "extraction-v3",
        "G5.6-v3",
        "extended-40s",
    )
    assert report.detection_readiness == "NOT ESTABLISHED"
    for client in script.clients:
        (request,) = client.requests
        assert json.loads(request.content)["systemInstruction"]["parts"] == [{"text": PROMPT_V3}]
    rows = {r.sample_id: r for r in report.rows}
    # The fixed mock answer is complete, so the local screen decides the blurred sample.
    assert rows["f04-low_quality"].local_quality is LocalQuality.SOFT
    assert rows["f04-low_quality"].reason is DecisionReason.LOCAL_QUALITY_INSUFFICIENT
    assert rows["f05-modified"].local_quality is LocalQuality.ADEQUATE
    assert rows["f05-modified"].status is AssessmentStatus.NO_OBVIOUS_ANOMALIES
    assert all(r.http_status == 200 and r.headers_received and r.body_complete for r in report.rows)
    result = outcomes(report)
    assert result["C1"] == "FAIL"  # A mock cannot detect edits: the criteria must say so.
    assert result["C2"] == "PASS"
    assert result["M1"] == result["M2"] == "PASS"
    assert report.verdict == "FAIL"
    assert files("reservations") == files("rows") == sorted(f"{s}.json" for s in runner.SAMPLES)
    for name in ("report.json", "report.md"):
        text = (runner._output() / name).read_text()
        assert MARKER not in text
        assert KEY not in text
    assert "detection readiness NOT ESTABLISHED" in (runner._output() / "report.md").read_text()
    stored = runner.ReportV3.model_validate_json((runner._output() / "report.json").read_bytes())
    assert stored == report


def test_failures_record_transport_and_codes(inputs: Path) -> None:
    script = Script({0: invalid, 2: lambda: httpx2.Response(503, json={})})
    report = run(script)
    rows = {r.sample_id: r for r in report.rows}
    assert rows["f04-clean"].failure == "invalid_response"
    assert rows["f04-clean"].validation_issues == (
        Issue(path="transaction.amount", kind="money_format"),
    )
    assert rows["f05-modified"].http_status == 503
    assert rows["f05-modified"].failure == "provider_failure"
    result = outcomes(report)
    assert result["A2"] == "PASS"
    assert result["M1"] == "FAIL"
    assert result["C1"] == "NOT_EVALUATED"
    assert len(script.clients) == 6


def test_budget_is_cumulative_and_never_repeats(inputs: Path) -> None:
    first = Script()
    assert run(first, authorized=2).stop == "budget"
    assert len(first.clients) == 2
    second = Script()
    report = run(second, authorized=6)
    assert len(second.clients) == 4
    assert report.dispatched == 6
    third = Script()
    run(third, authorized=6)
    assert third.clients == []


def test_preserved_artifacts_checked(inputs: Path) -> None:
    assert len(G54_DEV_1) == 30
    assert runner.preserved_state() == f"preserved 0/{len(PRESERVED)} present and unchanged"
    target = inputs.parent / "g5.4-post-improvement-dev" / "report.json"
    target.parent.mkdir()
    target.write_text("tampered")
    factory = Mock()
    with pytest.raises(ValueError, match="integrity"):
        run(factory)
    factory.assert_not_called()
    assert not runner._output().exists()


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["--live"],
        [runner.AUTHORIZATION],
        [runner.AUTHORIZATION, "--max-dispatches", "7"],
        [runner.AUTHORIZATION, "--max-dispatches", "0"],
        [runner.AUTHORIZATION, "--max-dispatches", "3", "image.png"],
        ["--authorize-g5-4-post-improvement-development", "--max-dispatches", "3"],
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
            asyncio.run(runner._run(network, authorization=runner.AUTHORIZATION, authorized=7))
    plan.assert_not_called()
    network.assert_not_called()


def test_check_is_offline(inputs: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with patch.object(base, "_runtime") as runtime:
        assert runner.main(["--check"]) == 0
    runtime.assert_not_called()
    out = capsys.readouterr().out
    assert out.startswith("READY OFFLINE | G5.6-TGT-1 | preserved 0/")
    assert "not started" in out
    assert not runner._output().exists()


def _row(sample_id: str, **fields: Any) -> ResultV3:
    sample = next(s for s in load().samples if s.sample_id == sample_id)
    return ResultV3(
        sample_id=sample_id,
        category=sample.category,
        language=sample.language,
        elapsed_ms=1.0,
        **fields,
    )


def test_criteria_fixed_and_abstention_is_not_detection() -> None:
    assert set(CRITERIA) == {"A1", "A2", "M1", "M2", "M3", "C1", "C2", "C3", "C4", "C5", "E1", "E2"}
    inconclusive = {"attempts": 1, "status": AssessmentStatus.INCONCLUSIVE}
    rows = tuple(_row(s, **inconclusive) for s in runner.SAMPLES)
    criteria = evaluate(rows)
    assert verdict(criteria) == "PASS"
    assert "abstaining" in " ".join(runner.ReportV3.model_fields["limitations"].default)
    suspicious_clean = (_row("f04-clean", attempts=1, status=AssessmentStatus.SUSPICIOUS),)
    assert {c.code: c.outcome for c in evaluate(suspicious_clean)}["C5"] == "FAIL"
    generic = (
        _row(
            "f05-clean",
            attempts=1,
            failure="invalid_response",
            validation_issues=(Issue(path="<root>", kind="value_error"),),
        ),
    )
    result = {c.code: c.outcome for c in evaluate(generic)}
    assert result["M3"] == result["M2"] == "FAIL"
    unavailable = tuple(_row(s, attempts=1, failure="provider_failure") for s in runner.SAMPLES)
    assert verdict(evaluate(unavailable)) == "FAIL"  # Unclassified failures fail A2.
