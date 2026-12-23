"""Controlled evaluation tests use only local HTTP transports and fictional data."""

import asyncio
import base64
import json
import logging
import os
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock, patch

import httpx2
import pytest
from app.errors import ProcessingError
from app.providers.gemini_diagnostics import UsageDiagnostics
from app.providers.gemini_schema import PROMPT
from app.schemas.enums import AssessmentStatus as Status
from app.schemas.enums import DocumentQuality
from tools import development_eval as runner
from tools.dataset import MANIFEST, OUTPUT, Category, load
from tools.metrics import Result, rate, summarize

from tests import reference_fonts
from tests.unit.test_gemini import KEY, MARKER, VALID, Local, envelope
from tests.unit.test_gemini_experiment import URL


def test_known_matrix() -> None:
    def row(category: Category, status: Status) -> Result:
        return Result(
            sample_id=f"f01-{category}",
            language="en",
            category=category,
            status=status,
            attempts=1,
            elapsed_ms=1,
        )

    positive = Status.SUSPICIOUS
    negative = Status.NO_OBVIOUS_ANOMALIES
    rows = (
        (row("clean", negative),) * 3
        + (row("modified", positive),) * 2
        + (
            row("clean", positive),
            row("modified", negative),
            row("modified", negative),
            row("non_receipt", positive),
            row("low_quality", negative),
            row("modified", Status.INCONCLUSIVE),
            Result(
                sample_id="f02-clean",
                category="clean",
                language="en",
                attempts=1,
                elapsed_ms=5,
                failure="provider_failure",
            ),
        )
    )
    s = summarize(rows)
    assert [s.counts[x] for x in ("tp", "tn", "fp", "fn")] == [2, 3, 1, 2]
    for name, n, d in [
        ("precision", 2, 3),
        ("recall", 2, 4),
        ("specificity", 3, 4),
        ("accuracy", 5, 8),
        ("false_negative_rate", 2, 4),
        ("false_positive_rate", 1, 4),
        ("f1", 4, 7),
        ("abstention_rate", 1, 11),
        ("coverage", 11, 12),
        ("decisive_coverage", 8, 10),
        ("all_edits_flagged", 2, 5),
    ]:
        assert s.rates[name] == rate(n, d)
        assert s.rates[name].value == pytest.approx(n / d)


def test_undefined() -> None:
    assert all(r.value is None for r in summarize(()).rates.values())
    row = Result(
        sample_id="f01-clean",
        category="clean",
        language="en",
        attempts=1,
        elapsed_ms=1,
        quality=DocumentQuality.UNREADABLE,
        status=Status.INCONCLUSIVE,
    )
    summary = summarize((row,))
    assert summary.counts["unreadable"] == 1
    assert summary.counts["tn"] == 0
    assert summary.rates["accuracy"].value is None
    assert summary.rates["abstention_rate"].value == 1


@pytest.fixture
def inputs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(os, "environ", {"GEMINI_API_KEY": KEY})
    folder = tmp_path / "evaluations"
    dest = folder / OUTPUT.name
    dest.mkdir(parents=True)
    (folder / MANIFEST.name).write_bytes(MANIFEST.read_bytes())
    dev = [s for s in load().samples if s.partition == "development"]
    if OUTPUT.is_dir():
        images = {s.sample_id: (OUTPUT / f"{s.sample_id}.png").read_bytes() for s in dev}
    elif reference_fonts.available():
        from tools.render_dataset import generate

        images = generate()
    else:
        pytest.skip("reference PNGs or reviewed macOS fonts required")
    for s in dev:
        (dest / f"{s.sample_id}.png").write_bytes(images[s.sample_id])
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    return dest


@pytest.mark.parametrize("args", [[], ["--live"], [runner.AUTHORIZATION, "extra.png"]])
def test_disabled(args: list[str]) -> None:
    with patch.object(runner, "_evaluate") as evaluate:
        assert runner.main(args) == 2
    evaluate.assert_not_called()


@pytest.mark.parametrize("bad", ["manifest", "last_file", "symlink", "missing_key", "conflict"])
def test_preflight(inputs: Path, bad: str) -> None:
    last = inputs / f"{runner._plan()[-1][0].sample_id}.png"
    if bad == "manifest":
        (inputs.parent / MANIFEST.name).write_bytes(MANIFEST.read_bytes() + b" ")
    elif bad == "last_file":
        last.write_bytes(last.read_bytes() + b"!")
    elif bad == "symlink":
        target = last.rename(inputs.parent / "other.png")
        last.symlink_to(target)
    elif bad == "missing_key":
        del os.environ["GEMINI_API_KEY"]
    else:
        os.environ["GOOGLE_API_KEY"] = MARKER
    factory = Mock()
    with pytest.raises((ValueError, ProcessingError, RuntimeError)):
        asyncio.run(runner._evaluate(factory))
    factory.assert_not_called()


def test_offline_workflow(inputs: Path, caplog: pytest.LogCaptureFixture) -> None:
    clients: list[Local] = []
    claims = json.loads(VALID)
    claims.update(
        transaction=dict(
            amount="1460",
            currency="MMK",
            original_amount_text="1,460.00 MMK",
            transaction_reference="10003",
            sender_name=MARKER,
            transaction_date="2025-01-11",
        ),
        observations=[
            dict(
                category="VISUAL_INCONSISTENCY",
                severity="HIGH",
                description=MARKER,
                supporting_excerpt=KEY,
            )
        ],
    )

    def factory() -> Local:
        body = envelope(json.dumps(claims))
        if not clients:
            body["usageMetadata"] = {
                "promptTokenCount": 15,
                "candidatesTokenCount": 6,
                "totalTokenCount": 21,
            }
        client = Local(httpx2.Response(200, json=body))
        clients.append(client)
        return client

    with caplog.at_level(logging.DEBUG):
        report = asyncio.run(runner._evaluate(factory))
    assert len(clients) == len(report.rows) == 14
    assert report.overall.counts["attempts"] == 14
    assert report.overall.counts["eligible"] == 10
    assert report.overall.categories == dict(clean=5, modified=5, non_receipt=2, low_quality=2)
    assert {k: v.counts["validated"] for k, v in report.languages.items()} == {
        "en": 6,
        "my": 6,
        "mixed": 2,
    }
    assert report.languages["my"].extraction["languages"] == rate(0, 6)
    assert report.languages["en"].extraction["languages"] == rate(6, 6)
    assert report.overall.extraction["readability"] == rate(12, 12)
    first = report.rows[0]
    assert first.status == Status.SUSPICIOUS
    assert first.prompt_tokens == 15
    assert first.candidate_tokens == 6
    assert report.overall.counts["total_tokens_reported"] == 1
    assert report.overall.observed_tokens["total_tokens"] == 21
    assert report.languages["my"].observed_tokens["total_tokens"] is None
    for key in ("amount", "currency", "transaction_date", "full_amount_span"):
        assert first.fields[key] == "match"
    for key in ("amount_scale", "original_amount_text", "transaction_reference", "leading_zeros"):
        assert first.fields[key] == "mismatch"
    assert first.fields["sender_name"] == "unexpected"
    assert first.fields["provider_name"] == "missing"
    assert first.evidence[2].source.value == "AI_VISUAL_OBSERVATION"
    assert first.evidence[-1].source.value == "DETERMINISTIC_RULE"
    encoded = report.model_dump_json()
    assert runner.Report.model_validate_json(encoded) == report
    for text in (encoded, report.markdown()):
        assert "MOCK - NOT AI PERFORMANCE" in text
        assert MARKER not in text
        assert KEY not in text
    assert "undefined" in report.markdown()
    assert KEY not in caplog.text
    assert MARKER not in caplog.text
    seen = set()
    for client in clients:
        assert client.closed
        (request,) = client.requests
        assert str(request.url) == URL
        body = json.loads(request.content)
        assert body["systemInstruction"]["parts"] == [{"text": PROMPT}]
        (content,) = body["contents"]
        (part,) = content["parts"]
        assert set(part) == {"inlineData"}
        data = base64.urlsafe_b64decode(part["inlineData"]["data"])
        seen.add(sha256(data).hexdigest())
    assert seen == {s.sha256 for s in load().samples if s.partition == "development"}


@pytest.mark.parametrize(
    ("status", "failure"),
    [(429, "provider_failure"), (503, "provider_failure"), (200, "invalid_response")],
)
def test_no_retry_or_continuation(inputs: Path, status: int, failure: str) -> None:
    client = Local(httpx2.Response(status, json=envelope(MARKER)))
    factory = Mock(return_value=client)
    report = asyncio.run(runner._evaluate(factory))
    factory.assert_called_once()
    assert len(client.requests) == 1
    assert report.overall.counts["attempts"] == 1
    assert report.overall.rates["coverage"] == rate(0, 1)
    assert report.rows[0].failure == failure
    assert report.overall.counts["tn"] == 0
    assert MARKER not in report.model_dump_json()


def test_budget(inputs: Path) -> None:
    plan = runner._plan()
    budget = runner._Budget(plan)
    held = next(s for s in load().samples if s.partition == "held_out")
    with pytest.raises(ProcessingError):
        budget.spend(held)
    for s, _ in plan:
        budget.spend(s)
        with pytest.raises(ProcessingError):
            budget.spend(s)
    assert len(budget.spent) == 14
    limited = runner._Budget(plan)
    limited.spend(plan[0][0])
    with patch.object(runner, "LIMIT", 1), pytest.raises(ProcessingError):
        limited.spend(plan[1][0])


def test_dispatch_cancelled(inputs: Path) -> None:
    async def scenario() -> None:
        plan = runner._plan()
        budget = runner._Budget(plan)
        attempts = 0

        async def cancel(request: httpx2.Request) -> httpx2.Response:
            nonlocal attempts
            attempts += 1
            raise asyncio.CancelledError

        dispatch = runner._Dispatch(httpx2.MockTransport(cancel), budget, plan[0][0])
        request = httpx2.Request("POST", URL)
        try:
            with pytest.raises(asyncio.CancelledError):
                await dispatch.handle_async_request(request)
            with pytest.raises(ProcessingError):
                await dispatch.handle_async_request(request)
            assert attempts == 1
        finally:
            await dispatch.aclose()

    asyncio.run(scenario())


def test_network_factory_also_requires_opt_in() -> None:
    with (
        patch.object(runner, "_network_transport") as network,
        patch.object(runner, "_plan") as plan,
        pytest.raises(ProcessingError),
    ):
        asyncio.run(runner._evaluate(network))
    plan.assert_not_called()


def test_usage_filters_untrusted_types() -> None:
    stats = UsageDiagnostics()
    stats.record_usage(True, MARKER, -1)
    assert stats.prompt_tokens is stats.candidate_tokens is stats.total_tokens is None


def test_r1_runner_rejects_v1_manifest(inputs: Path) -> None:
    from tools.dataset import V1_MANIFEST

    assert runner.LIMIT == 14
    assert sha256(MANIFEST.read_bytes()).hexdigest() == runner.MANIFEST_SHA
    (inputs.parent / MANIFEST.name).write_bytes(V1_MANIFEST.read_bytes())
    with pytest.raises(ValueError, match="integrity failure"):
        runner._plan()
