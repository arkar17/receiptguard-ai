"""All provider responses here are local examples, never historical live results."""

import asyncio
import json
import os
import ssl
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch

import httpx2
import pytest
from app import gemini_experiment as exp
from app.errors import ProcessingError
from app.providers import gemini_diagnostics as diag
from app.providers.gemini_transport import MAX_ENVELOPE, BoundedTransport
from app.synthetic_comparison import Comparison, Kind

from tests.unit.test_gemini import KEY, MARKER, Local, Stream, envelope
from tests.unit.test_gemini_experiment import SAMPLE, URL

ARGS = [exp._AUTHORIZATION, "--diagnostics"]
type Report = dict[str, Any]


@pytest.fixture
def run(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> Callable[..., Report]:
    monkeypatch.setattr(os, "environ", {"GEMINI_API_KEY": KEY})
    caplog.set_level("DEBUG")

    def invoke(response: httpx2.Response | Exception, outcome: str, attempts: int = 1) -> Report:
        local = Local(response)
        code = exp._run(ARGS, lambda: local)
        assert code == int(outcome != "SAMPLE_FIELDS_MATCH")
        output = capsys.readouterr()
        line, final = output.out.splitlines()
        assert final == outcome
        assert line.isascii()
        assert len(line) < 5000
        assert all(c.isprintable() for c in line)
        assert not output.err
        for secret in (KEY, MARKER, URL, "authorization", "Bearer", "raw-error", "iVBORw0KGgo"):
            assert secret not in output.out + output.err + caplog.text
        assert len(local.requests) == attempts
        if attempts:
            assert local.closed
        report: Report = json.loads(line)
        assert report["dispatch_attempted"] is bool(attempts)
        assert report["provider"]["dispatch_count"] == attempts
        assert report["provider"]["experiment_ms"] >= 0
        if not outcome.startswith("SAMPLE_FIELDS"):
            assert report["evaluation"] is None
            assert report["provider"]["code"] == outcome
        return report

    return invoke


def sample(**updates: object) -> httpx2.Response:
    data = json.loads(SAMPLE)
    data["transaction"].update(updates)
    return httpx2.Response(200, json=envelope(json.dumps(data)))


def fields(evaluation: Report) -> Report:
    return {item["field"]: item for item in evaluation["fields"]}


def test_complete(run: Callable[..., Report]) -> None:
    ticks = iter([0, 1, 2, 5, 7, 10])

    def clock() -> int:
        return next(ticks) * 1_000_000

    with (
        patch.object(exp, "monotonic_ns", clock),
        patch("app.providers.gemini_transport.monotonic_ns", clock),
        patch.object(diag, "monotonic_ns", clock),
    ):
        report = run(sample(), "SAMPLE_FIELDS_MATCH")
    assert report["fixture"] == "PINNED_SYNTHETIC_RECEIPT"
    assert report["model"] == "gemini-3.5-flash-lite"
    assert report["prompt_version"] == "extraction-v1"
    assert report["ground_truth"] == "G2.1-R"
    stats = report["provider"]
    assert stats["experiment_ms"] == 10
    assert stats["invocation_ms"] == 6
    assert stats["dispatch_ms"] == 3
    assert stats["failure"] is stats["code"] is None
    assert stats["http_status"] == 200
    assert all(
        stats[k]
        for k in (
            "headers_received",
            "body_complete",
            "candidate_accepted",
            "analysis_validated",
            "service_revalidated",
        )
    )
    ev = report["evaluation"]
    assert ev["total"] == ev["matched"] == len(fields(ev)) == 14
    assert ev["mismatched"] == 0
    assert ev["language_match"]
    assert ev["presence_match"]
    assert ev["numeric_match"]
    assert ev["scale_match"]
    assert ev["representation_match"]
    assert ev["transcription_match"]
    assert fields(ev)["transaction_reference"]["actual"] == "000TEST42"
    assert all(f["match"] and f["reason"] is None for f in ev["fields"])


def test_scale_is_separate(run: Callable[..., Report]) -> None:
    ev = run(sample(amount="1250"), "SAMPLE_FIELDS_DIFFER")["evaluation"]
    assert ev["matched"] == 14
    assert ev["numeric_match"]
    assert not ev["scale_match"]
    assert not ev["representation_match"]
    assert fields(ev)["amount"]["actual"] == "1250"
    assert ev["original_comparison"] == "SAMPLE_FIELDS_DIFFER"


def test_transcription(run: Callable[..., Report]) -> None:
    ev = run(sample(amount="1250", original_amount_text="1250.00"), "SAMPLE_FIELDS_DIFFER")[
        "evaluation"
    ]
    assert ev["numeric_match"]
    assert not ev["transcription_match"]
    assert ev["mismatched"] == 1
    assert fields(ev)["original_amount_text"]["reason"] == "TRANSCRIPTION_MISMATCH"


def test_multiple(run: Callable[..., Report]) -> None:
    ev = run(
        sample(amount="1251.00", transaction_reference="TEST42", transaction_date=None),
        "SAMPLE_FIELDS_DIFFER",
    )["evaluation"]
    assert ev["matched"] == 11
    assert ev["mismatched"] == 3
    assert not ev["numeric_match"]
    assert ev["scale_match"]
    assert ev["missing"] == ["transaction_date"]
    assert fields(ev)["amount"]["reason"] == "NUMERIC_MISMATCH"
    assert fields(ev)["transaction_reference"]["reason"] == "REFERENCE_MISMATCH"
    assert fields(ev)["transaction_date"]["reason"] == "MISSING_EXPECTED"


def test_unsupported_optional_values_do_not_change_legacy_result(
    run: Callable[..., Report],
) -> None:
    ev = run(
        sample(
            provider_name=MARKER,
            sender_name=KEY,
            recipient_name="Bearer " + MARKER,
            transaction_time="14:00",
            fee="0.00",
        ),
        "SAMPLE_FIELDS_MATCH",
    )["evaluation"]
    assert ev["matched"] == 9
    assert not ev["presence_match"]
    assert set(ev["unexpected"]) == {
        "provider_name",
        "sender_name",
        "recipient_name",
        "transaction_time",
        "fee",
    }
    for name in ev["unexpected"]:
        assert fields(ev)[name]["actual"] == "[WITHHELD]"
        assert fields(ev)[name]["reason"] == "UNEXPECTED_POPULATED"


@pytest.mark.parametrize("classification", ["OTHER_DOCUMENT", "PAYMENT_RECEIPT"])
def test_no_transaction(run: Callable[..., Report], classification: str) -> None:
    data = json.loads(SAMPLE)
    del data["transaction"]
    data["document_type"] = classification
    ev = run(httpx2.Response(200, json=envelope(json.dumps(data))), "SAMPLE_FIELDS_DIFFER")[
        "evaluation"
    ]
    assert len(ev["missing"]) == 6
    assert ev["scale_match"] is None
    assert ev["mismatched"] == 6 + int(classification == "OTHER_DOCUMENT")
    if classification == "OTHER_DOCUMENT":
        assert not ev["classification_match"]
        assert fields(ev)["document_type"]["reason"] == "CLASSIFICATION_MISMATCH"
    assert fields(ev)["quality"]["match"]


def test_readability_and_untrusted_prose(run: Callable[..., Report]) -> None:
    data = json.loads(SAMPLE)
    data.update(
        quality="PARTIALLY_READABLE",
        limitations=[KEY],
        observations=[{"description": MARKER, "category": "OTHER", "severity": "LOW"}],
    )
    ev = run(httpx2.Response(200, json=envelope(json.dumps(data))), "SAMPLE_FIELDS_DIFFER")[
        "evaluation"
    ]
    assert ev["mismatched"] == 1
    assert not ev["readability_match"]
    assert fields(ev)["quality"]["reason"] == "READABILITY_MISMATCH"


def test_language_order() -> None:
    expected = ("BURMESE", "ENGLISH")
    assert Comparison("languages", Kind.LANGUAGES, expected, expected[::-1]).reason is None
    assert (
        Comparison("languages", Kind.LANGUAGES, expected, ("ENGLISH",)).reason
        == "LANGUAGES_MISMATCH"
    )


@pytest.mark.parametrize("payload", ["\x1b[31m", "\n", "\r", "\x07", "\u2028", "x" * 257])
def test_control_and_size_rejection(run: Callable[..., Report], payload: str) -> None:
    stats = run(sample(original_amount_text=MARKER + payload), "INVALID_PROVIDER_OUTPUT")[
        "provider"
    ]
    assert stats["candidate_accepted"]
    assert not stats["analysis_validated"]


def test_withhold_valid_untrusted_text(run: Callable[..., Report]) -> None:
    ev = run(
        sample(
            original_amount_text="\u202e" * 256,
            transaction_reference=KEY,
            original_currency_text="authorization: Bearer " + MARKER,
        ),
        "SAMPLE_FIELDS_DIFFER",
    )["evaluation"]
    assert ev["mismatched"] == 3
    for item in ev["fields"]:
        if not item["match"]:
            assert item["actual"] == "[WITHHELD]"


@pytest.mark.parametrize(
    ("status", "code", "category"),
    [
        (429, "PROVIDER_RATE_LIMITED", "RATE_LIMITED"),
        (500, "PROVIDER_UNAVAILABLE", "PROVIDER_HTTP_ERROR"),
        (502, "PROVIDER_UNAVAILABLE", "PROVIDER_HTTP_ERROR"),
        (503, "PROVIDER_UNAVAILABLE", "PROVIDER_HTTP_ERROR"),
        (504, "PROVIDER_TIMEOUT", "TIMEOUT"),
        (501, "INTERNAL_ERROR", "PROVIDER_HTTP_ERROR"),
        (401, "INTERNAL_ERROR", "PROVIDER_HTTP_ERROR"),
    ],
)
def test_http(run: Callable[..., Report], status: int, code: str, category: str) -> None:
    response = httpx2.Response(
        status, text="raw-error " + MARKER + KEY, headers={"authorization": "Bearer " + KEY}
    )
    stats = run(response, code)["provider"]
    assert stats["http_status"] == status
    assert stats["failure"] == category
    assert stats["headers_received"]
    assert stats["body_complete"]
    assert not stats["candidate_accepted"]
    assert not stats["service_revalidated"]


@pytest.mark.parametrize(
    ("exc", "code", "category"),
    [
        (httpx2.ConnectError("TLS " + KEY), "PROVIDER_UNAVAILABLE", "CONNECTION_FAILURE"),
        (httpx2.RemoteProtocolError(MARKER), "PROVIDER_UNAVAILABLE", "NETWORK_FAILURE"),
        (httpx2.ConnectTimeout(KEY), "PROVIDER_TIMEOUT", "TIMEOUT"),
        (httpx2.ProxyError(KEY), "INTERNAL_ERROR", "UNKNOWN_INTERNAL_FAILURE"),
        (RuntimeError(MARKER), "INTERNAL_ERROR", "UNKNOWN_INTERNAL_FAILURE"),
    ],
)
def test_no_headers(run: Callable[..., Report], exc: Exception, code: str, category: str) -> None:
    stats = run(exc, code)["provider"]
    assert stats["failure"] == category
    assert stats["http_status"] is None
    assert not stats["headers_received"]
    assert not stats["body_complete"]


def test_explicit_tls_cause(run: Callable[..., Report]) -> None:
    exc = httpx2.ConnectError(KEY)
    exc.__cause__ = OSError(MARKER)
    exc.__cause__.__cause__ = ssl.SSLCertVerificationError(MARKER)
    stats = run(exc, "PROVIDER_UNAVAILABLE")["provider"]
    assert stats["failure"] == "TLS_FAILURE"
    assert stats["http_status"] is None


def test_partial_body(run: Callable[..., Report]) -> None:
    stream = Stream(b"x" * MAX_ENVELOPE, b"x", b"unread")
    stats = run(httpx2.Response(503, stream=stream), "PROVIDER_RESPONSE_TOO_LARGE")["provider"]
    assert stats["failure"] == "RESPONSE_TOO_LARGE"
    assert stats["http_status"] == 503
    assert stats["headers_received"]
    assert not stats["body_complete"]
    assert stream.count == 2
    assert stream.closed


@pytest.mark.parametrize(
    ("body", "candidate"), [({}, False), (envelope(MARKER), True), (envelope("{}"), True)]
)
def test_bad_output(run: Callable[..., Report], body: Report, candidate: bool) -> None:
    stats = run(httpx2.Response(200, json=body), "INVALID_PROVIDER_OUTPUT")["provider"]
    assert stats["failure"] == "INVALID_RESPONSE"
    assert stats["body_complete"]
    assert stats["candidate_accepted"] is candidate
    assert not stats["analysis_validated"]
    assert not stats["service_revalidated"]


def test_preflight(run: Callable[..., Report]) -> None:
    del os.environ["GEMINI_API_KEY"]
    stats = run(sample(), "INTERNAL_ERROR", 0)["provider"]
    assert stats["failure"] == "CONFIGURATION_FAILURE"
    assert stats["http_status"] is stats["dispatch_ms"] is stats["invocation_ms"] is None
    os.environ["GEMINI_API_KEY"] = KEY
    assert run(sample(), "SAMPLE_FIELDS_MATCH")["provider"]["failure"] is None


def test_guard_and_digest(
    run: Callable[..., Report], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with patch.object(exp, "load_settings") as settings:
        assert exp._run(["--diagnostics"], Mock()) == 2
        assert exp._run([*ARGS, "file.png"], Mock()) == 2
        settings.assert_not_called()
    path = tmp_path / "other.png"
    path.write_bytes(exp._fixture().content + b"extra")
    monkeypatch.setattr(exp, "_FIXTURE", path)
    with patch.object(exp, "load_settings") as settings:
        with pytest.raises(ProcessingError):
            asyncio.run(exp._experiment(Mock(), exp._Report()))
        settings.assert_not_called()


def test_cancelled_dispatch() -> None:
    stats = diag.Diagnostics()
    stream = Stream(wait=True)
    local = Local(httpx2.Response(200, stream=stream))

    async def run() -> None:
        async with BoundedTransport(
            local, "gemini-3.5-flash-lite", one_shot=True, diagnostics=stats
        ) as transport:
            task = asyncio.create_task(transport.handle_async_request(httpx2.Request("POST", URL)))
            await asyncio.wait_for(stream.started.wait(), 2)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            with pytest.raises(ProcessingError):
                await transport.handle_async_request(httpx2.Request("POST", URL))

    asyncio.run(run())
    assert stats.dispatch_count == len(local.requests) == 1
    assert stats.headers_received
    assert not stats.body_complete
    assert stats.dispatch_ms is not None
    assert local.closed
    assert stream.closed


def test_sdk_code_without_observed_headers(run: Callable[..., Report]) -> None:
    from google.genai.errors import ServerError

    failure = ServerError(503, {"error": {"message": MARKER}})
    stats = run(failure, "PROVIDER_UNAVAILABLE")["provider"]
    assert stats["http_status"] is None
    assert stats["failure"] == "SDK_API_ERROR"


def test_cancellation_preserves_observed_stages(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os, "environ", {"GEMINI_API_KEY": KEY})
    stream = Stream(wait=True)
    local = Local(httpx2.Response(200, stream=stream))
    report = exp._Report()

    async def cancel() -> None:
        task = asyncio.create_task(exp._experiment(lambda: local, report))
        await asyncio.wait_for(stream.started.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(cancel())
    stats = report.stats
    assert stats.failure is diag.Failure.CANCELLED
    assert stats.code is None
    assert stats.dispatch_count == 1
    assert stats.http_status == 200
    assert not stats.body_complete
    assert stats.invocation_ms is not None
    assert stats.experiment_ms is not None
    assert local.closed
    assert stream.closed
