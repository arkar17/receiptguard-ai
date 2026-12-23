"""Synthetic recovery history under pytest's temporary root. Never use private reports."""

import asyncio
import base64
import json
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock, patch

import httpx2
import pytest
from app.errors import ProcessingError, ProcessingErrorCode
from app.schemas.enums import AssessmentStatus
from tools import continue_eval as recovery
from tools import development_eval as base
from tools.metrics import Result

from tests.unit.test_development_eval import inputs as inputs
from tests.unit.test_gemini import MARKER, Local, envelope


@pytest.fixture
def history(inputs: Path, monkeypatch: pytest.MonkeyPatch) -> base.Report:
    folder = inputs.parent / "g5.3.2-run"
    folder.mkdir()
    rows = tuple(
        Result(
            sample_id=s.sample_id,
            category=s.category,
            language=s.language,
            attempts=1,
            elapsed_ms=1.0,
            status=status,
            failure=None if status else "provider_failure",
            error=None if status else ProcessingErrorCode.PROVIDER_UNAVAILABLE,
            total_tokens=tokens,
        )
        for (s, _), status, tokens in zip(
            base._plan()[:3],
            (AssessmentStatus.INCONCLUSIVE, AssessmentStatus.SUSPICIOUS, None),
            (1000, 2071, None),
            strict=True,
        )
    )
    report = base._report(rows, 4.0, live=False)
    for name, text, pin in (
        ("results.json", report.model_dump_json(indent=2), "ORIGINAL_SHA"),
        ("summary.md", report.markdown(), "SUMMARY_SHA"),
    ):
        data = (text + "\n").encode()
        (folder / name).write_bytes(data)
        monkeypatch.setattr(recovery, pin, sha256(data).hexdigest())
    return report


def test_offline_check_and_retired_command(history: base.Report) -> None:
    with (
        patch.object(base, "_runtime") as runtime,
        patch.object(base, "_network_transport") as network,
    ):
        assert base.main([base.AUTHORIZATION]) == 2
        assert recovery.main([base.AUTHORIZATION]) == 2
        assert recovery.main([recovery.AUTHORIZATION, "image.png"]) == 2
        with pytest.raises(ProcessingError):
            asyncio.run(recovery._continue(network))
        # Mock history cannot stand in for the required live original.
        assert recovery.main(["--check"]) == 1
        assert len(recovery._preflight(live=False)[1]) == 14
    runtime.assert_not_called()
    network.assert_not_called()
    assert not recovery._output().exists()


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("dataset", "G5.1-v1"),
        ("manifest_sha256", "f" * 64),
        ("model", "another-model"),
        ("prompt", "extraction-v2"),
        ("policy", "other"),
        ("planned", 15),
        ("mode", "LIVE DEVELOPMENT"),
    ],
)
def test_reject_metadata(history: base.Report, key: str, value: object) -> None:
    with pytest.raises(ValueError, match="metadata"):
        recovery._validate(
            history.model_copy(update={key: value}), base._plan()[:3], live=False, original=True
        )


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("sample_id", "f01-clean"),
        ("sample_id", "f03-modified"),
        ("attempts", 0),
        ("attempts", 2),
        ("total_tokens", 1),
        ("status", AssessmentStatus.INCONCLUSIVE),
    ],
)
def test_reject_even_with_recomputed_totals(history: base.Report, key: str, value: object) -> None:
    rows = list(history.rows)
    rows[1] = rows[1].model_copy(update={key: value})
    with pytest.raises(ValueError, match=r"unexpected|invalid dispatch|validation error"):
        recovery._validate(
            base._report(tuple(rows), 4.0, live=False), base._plan()[:3], live=False, original=True
        )


@pytest.mark.parametrize(
    "target", ["results.json", "summary.md", "manifest", "first_png", "last_png"]
)
def test_corruption_before_claim(history: base.Report, inputs: Path, target: str) -> None:
    path = inputs.parent / "g5.3.2-run" / target
    if target == "manifest":
        path = inputs.parent / "g5.1-r1.json"
    elif target.endswith("png"):
        path = inputs / ("f01-clean.png" if target == "first_png" else "f11-non_receipt.png")
    path.write_bytes(path.read_bytes() + b"!")
    factory = Mock()
    with pytest.raises(ValueError, match="integrity failure"):
        asyncio.run(recovery._continue(factory))
    factory.assert_not_called()
    assert not recovery._output().exists()


def test_remaining_and_merge(history: base.Report) -> None:
    plan = base._plan()
    clients: list[Local] = []

    def factory() -> Local:
        payload = envelope()
        payload["usageMetadata"] = {"totalTokenCount": 7}
        client = Local(httpx2.Response(200, json=payload))
        clients.append(client)
        return client

    segment = asyncio.run(recovery._continue(factory))
    assert segment.planned == len(clients) == len(segment.rows) == 11
    for client, (sample, _) in zip(clients, plan[3:], strict=True):
        assert client.closed
        (request,) = client.requests
        part = json.loads(request.content)["contents"][0]["parts"][0]["inlineData"]
        assert sha256(base64.urlsafe_b64decode(part["data"])).hexdigest() == sample.sha256
        assert sample.partition == "development"
        assert sample.sample_id not in recovery.PREFIX
    merged = recovery.merge(history, segment, plan)
    assert merged.rows[:3] == history.rows
    assert len({r.sample_id for r in merged.rows}) == 14
    assert merged.overall.counts["attempts"] == 14
    assert merged.overall.counts["provider_failures"] == 1
    assert merged.overall.counts["inconclusive"] == 12
    assert merged.overall.counts["tp"] == 1
    assert merged.overall.observed_tokens["total_tokens"] == 3071 + 11 * 7
    assert merged.overall.rates["coverage"].value == pytest.approx(13 / 14)
    assert merged.languages["en"].counts["attempts"] == 6
    assert merged.elapsed_ms == 4.0 + segment.elapsed_ms
    folder = recovery._output()
    assert (folder / "merged.json").read_text() == merged.model_dump_json(indent=2) + "\n"
    assert (folder / "merged.md").read_text() == merged.markdown() + "\n"
    assert (folder.parent / "g5.3.2-run/results.json").read_text() == history.model_dump_json(
        indent=2
    ) + "\n"
    with pytest.raises(FileExistsError):
        asyncio.run(recovery._continue(factory))
    assert len(clients) == 11
    with pytest.raises(ValueError, match="unexpected sample"):
        recovery.merge(history, base._report((history.rows[0],), 1.0, live=False, planned=11), plan)


@pytest.mark.parametrize(
    ("status", "failure"), [(503, "provider_failure"), (200, "invalid_response")]
)
def test_failure_stops_and_consumes(history: base.Report, status: int, failure: str) -> None:
    client = Local(httpx2.Response(status, json=envelope(MARKER)))
    factory = Mock(return_value=client)
    segment = asyncio.run(recovery._continue(factory))
    assert segment.rows[0].failure == failure
    assert len(client.requests) == 1
    assert client.closed
    combined = recovery.merge(history, segment, base._plan())
    assert combined.overall.counts["attempts"] == 4
    assert combined.overall.counts["validated"] == 2
    assert combined.overall.observed_tokens["total_tokens"] == 3071
    assert MARKER not in combined.model_dump_json()
    with pytest.raises(FileExistsError):
        asyncio.run(recovery._continue(factory))
    factory.assert_called_once()


def test_cancel_after_dispatch(history: base.Report) -> None:
    async def cancel(request: httpx2.Request) -> httpx2.Response:
        raise asyncio.CancelledError

    client = httpx2.MockTransport(cancel)
    factory = Mock(return_value=client)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(recovery._continue(factory))
    report = base.Report.model_validate_json((recovery._output() / "merged.json").read_bytes())
    assert report.overall.counts["attempts"] == 4
    assert report.overall.counts["cancelled"] == 1
    with pytest.raises(FileExistsError):
        asyncio.run(recovery._continue(factory))
    factory.assert_called_once()


def test_competing_claim(history: base.Report) -> None:
    factory = Mock()
    original = base._runtime

    def race(transport: base.Factory) -> tuple[object, base.Factory]:
        recovery._output().mkdir()
        return original(transport)

    with patch.object(base, "_runtime", side_effect=race), pytest.raises(FileExistsError):
        asyncio.run(recovery._continue(factory))
    factory.assert_not_called()


def test_reject_aggregate_drift(history: base.Report) -> None:
    history.overall.counts["attempts"] = 2
    with pytest.raises(ValueError, match="totals differ"):
        recovery._validate(history, base._plan()[:3], live=False, original=True)
