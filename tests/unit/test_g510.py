"""G5.10 with generated PNGs and mock transports only. Never the live command."""

import asyncio
import base64
import hashlib
import json
import os
import re
from datetime import date
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch
from uuid import uuid4
from zlib import crc32

import httpx2
import pytest
from app import generated_records as store
from app import telegram_generated as runner
from app.bot import explain
from app.bot.generated import OnePNG
from app.errors import ProcessingError
from app.generated_records import MIME, NAME, GeneratedRecords, PNGPin, without_provenance
from app.providers.gemini import IMAGE_LIMITS
from app.providers.gemini_schema import PROMPT_V4
from app.schemas.document import ReceiptDocument
from app.schemas.enums import (
    AssessmentStatus,
    DateCheck,
    DecisionReason,
    DocumentFormat,
    LocalQuality,
    ObservationIndicator,
    ObservationSeverity,
)
from app.services.assessment import POLICY_V3, POLICY_V4, _assess
from app.services.local_quality import QualityScreen
from app.services.receipt_date import NO_CONVENTIONS, DateConvention
from PIL import Image
from tools import g510_review

from tests.unit.test_g54_eval_runner import CLAIMS, Script
from tests.unit.test_g56_assessment import IMAGE, analysis, obs
from tests.unit.test_g581_english import check_interface
from tests.unit.test_gemini import KEY, MARKER, envelope
from tests.unit.test_submission import FILE, Files, attachment
from tests.unit.test_telegram import TOKEN, message
from tests.unit.test_telegram_experiment import API, Poll

ROOT = Path(__file__).resolve().parents[2]
SECRET_ORIGIN = b"SYNTHETIC-ORIGIN-LABEL"
PRINTED = "02/12/2026 09:10:11"


# --- G5.10-v4 ------------------------------------------------------------------------


def decide(policy: str, *notes: Any, order: DateConvention | None = None, **fields: object) -> Any:
    claims = analysis(*notes, **fields)
    name = claims.transaction.provider_name if claims.transaction else None
    conventions = {name or "": order} if order else NO_CONVENTIONS
    screen = QualityScreen(LocalQuality.ADEQUATE, 50, 0)
    return _assess(uuid4(), IMAGE, claims, policy, screen, conventions)


UNCERTAIN = [
    ({"original_datetime_text": PRINTED, "transaction_date": date(2026, 2, 12)}, "AMBIGUOUS"),
    ({"original_datetime_text": PRINTED, "transaction_date": None}, "AMBIGUOUS"),
    (
        {
            "original_datetime_text": PRINTED,
            "transaction_date": date(2026, 2, 12),
            "order": DateConvention.DMY,
        },
        "CONFLICT",
    ),
    ({"original_datetime_text": "31/02/2026"}, "INVALID"),
]


@pytest.mark.parametrize(("fields", "check"), UNCERTAIN)
def test_uncertain_date_abstains(fields: dict[str, Any], check: str) -> None:
    before, after = decide(POLICY_V3, **fields), decide(POLICY_V4, **fields)
    assert before.status is AssessmentStatus.NO_OBVIOUS_ANOMALIES  # Reproducible history.
    assert after.date_check is before.date_check is DateCheck(check)
    assert after.status is AssessmentStatus.INCONCLUSIVE
    assert after.reason is DecisionReason.DATE_UNCERTAIN
    text = explain.render_assessment(after)
    check_interface(text)
    assert text.startswith("<b>🟡 Inconclusive</b>")
    assert "The printed date is unclear" in text
    assert "Payment remains unverified" in text


@pytest.mark.parametrize(("fields", "check"), UNCERTAIN)
def test_other_outcomes_keep_priority(fields: dict[str, Any], check: str) -> None:
    edit = obs(ObservationSeverity.HIGH, ObservationIndicator.EDIT_ARTIFACT)
    result = decide(POLICY_V4, edit, **fields)
    assert result.status is AssessmentStatus.SUSPICIOUS
    assert result.reason is DecisionReason.SUSPICIOUS_INDICATOR
    result = decide(POLICY_V4, **{**fields, "transaction_reference": None})
    assert result.reason is DecisionReason.REQUIRED_FIELDS_MISSING


@pytest.mark.parametrize("printed", ["11 Jan 2025", None])
def test_settled_or_unconfirmed_date_matches_v3(printed: str | None) -> None:
    results = [decide(p, original_datetime_text=printed) for p in (POLICY_V3, POLICY_V4)]
    assert results[0].status is results[1].status is AssessmentStatus.NO_OBVIOUS_ANOMALIES
    assert results[0].reason is results[1].reason
    assert results[1].policy == "G5.10-v4"


# --- Restricted session --------------------------------------------------------------


def _chunk(tag: bytes, body: bytes) -> bytes:
    return len(body).to_bytes(4) + tag + body + crc32(tag + body).to_bytes(4)


@pytest.fixture
def plain() -> bytes:
    stream = BytesIO()
    # Uncompressed noise keeps the image over the standard 1 MiB request bound.
    Image.frombytes("RGB", (640, 640), os.urandom(640 * 640 * 3)).save(stream, "PNG")
    return stream.getvalue()


@pytest.fixture
def image(plain: bytes) -> bytes:
    return plain[:33] + _chunk(b"caBX", SECRET_ORIGIN) + plain[33:]


@pytest.fixture
def records(
    image: bytes, plain: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> GeneratedRecords:
    monkeypatch.setattr(
        os,
        "environ",
        {
            "TELEGRAM_BOT_TOKEN": TOKEN.get_secret_value(),
            "ALLOWED_TELEGRAM_USER_IDS": "[1]",
            "GEMINI_API_KEY": KEY,
        },
    )
    path = tmp_path / "g5.10-input" / NAME
    path.parent.mkdir()
    path.write_bytes(image)
    pin = PNGPin(len(image), hashlib.sha256(image).hexdigest(), hashlib.sha256(plain).hexdigest())
    return GeneratedRecords(tmp_path, pin=pin)


def doc(data: bytes, user: int = 1, **changes: object) -> dict[str, object]:
    file = {**FILE, "file_name": NAME, "file_size": len(data), "mime_type": MIME, **changes}
    return attachment(user, document=file)


class Run:
    def __init__(self, db: GeneratedRecords, data: bytes, *items: dict[str, object]) -> None:
        self.db = db
        self.api, self.poll = API(), Poll(*items)
        self.adapters = iter([self.api, self.poll])
        self.files = Files(data)
        self.gemini = Script()

    def run(self, seconds: float = 5) -> None:
        asyncio.run(
            runner._session(
                lambda: next(self.adapters).adapter(),
                lambda: self.files,
                self.gemini,
                self.db,
                seconds=seconds,
            )
        )

    def record(self) -> dict[str, Any]:
        data: dict[str, Any] = json.loads((self.db.folder / "diagnostics.json").read_bytes())
        return data


def reply(**changes: object) -> httpx2.Response:
    return httpx2.Response(200, json=envelope(json.dumps({**CLAIMS, **changes})))


def test_one_check_without_origin_in_model_input(
    records: GeneratedRecords, image: bytes, plain: bytes
) -> None:
    test = Run(records, image, message("/start"), doc(image, 2), doc(image), doc(image))
    note = {
        "category": "VISUAL_INCONSISTENCY",
        "severity": "HIGH",
        "indicator": "EDIT_ARTIFACT",
        "description": "Fictional uneven spacing",
    }
    test.gemini.responses[0] = lambda: reply(observations=[note])
    test.run()
    (client,) = test.gemini.clients
    (request,) = client.requests
    body = json.loads(request.content)
    assert body["systemInstruction"]["parts"] == [{"text": PROMPT_V4}]
    sent = base64.urlsafe_b64decode(body["contents"][0]["parts"][0]["inlineData"]["data"])
    assert sent == plain
    assert len(sent) > IMAGE_LIMITS[0]
    assert SECRET_ORIGIN in image
    assert SECRET_ORIGIN not in sent
    assert NAME.encode() not in request.content
    help_text, processing, text = test.api.texts
    assert "approved test PNG" in help_text
    assert "Reviewing" in processing
    check_interface(text)
    assert text.startswith("<b>🔴 Suspicious receipt</b>")
    assert "AI observation: Possible editing marks (high)" in text
    assert "Fictional uneven spacing" not in text
    assert "Recommended action" in text
    assert "Payment remains unverified" in text
    assert "1/1 check used" in text
    record = test.record()
    assert (record["run"], record["policy"], record["extraction"]) == (
        "G5.10",
        "G5.10-v4",
        "extraction-v4",
    )
    assert record["dispatch_count"] == 1
    assert record["validated_result"]["assessment"] == "SUSPICIOUS"
    assert KEY not in json.dumps({**record, "validated_result": None})
    reserved = json.loads((records.folder / "reserved.json").read_bytes())
    assert reserved["sha256"] != reserved["model_input_sha256"]
    # Spent for good: a second session stops before credentials or transports.
    with patch.object(runner, "restricted_settings") as settings, pytest.raises(FileExistsError):
        Run(records, image, doc(image)).run()
    settings.assert_not_called()


@pytest.mark.parametrize(
    ("make", "error", "issues"),
    [
        (lambda: httpx2.Response(503), "PROVIDER_UNAVAILABLE", []),
        (lambda: httpx2.Response(429), "PROVIDER_RATE_LIMITED", []),
        (
            lambda: reply(document_type="OTHER_DOCUMENT"),
            "INVALID_PROVIDER_OUTPUT",
            [{"location": "<root>", "type": "transaction_without_receipt"}],
        ),
    ],
)
def test_failures_spend_the_attempt(
    records: GeneratedRecords, image: bytes, make: Any, error: str, issues: list[object]
) -> None:
    test = Run(records, image, doc(image), doc(image))
    test.gemini.responses[0] = make
    with pytest.raises(ProcessingError):
        test.run()
    assert sum(len(c.requests) for c in test.gemini.clients) == 1
    assert "⚪ Analysis unavailable" in test.api.texts[-1]
    record = test.record()
    assert record["error"] == error
    assert record["validated_result"] is None
    assert record["validation_issues"] == issues
    assert MARKER not in json.dumps(record)
    assert "NOT EVALUATED" in g510_review.review(record)
    with pytest.raises(FileExistsError):
        records.ready()


def test_only_the_approved_document(records: GeneratedRecords, image: bytes) -> None:
    items = [
        doc(image, file_name="other.png"),
        doc(image, mime_type="application/octet-stream"),
        doc(image, file_size=len(image) - 1),
        {**doc(image), "caption": "x"},
        attachment(photo=[{**FILE, "width": 3, "height": 3}]),
        doc(image),  # Right labels, wrong bytes.
    ]
    test = Run(records, image, *items)
    test.files = Files(image[:-1] + b"x")
    with pytest.raises(TimeoutError):
        test.run(0.5)
    assert test.files.methods == ["POST", "GET"]
    assert len(test.api.texts) == len(items)
    assert all("Only the approved test PNG" in t for t in test.api.texts)
    assert not test.gemini.clients[0].requests
    assert not records.folder.exists()


@pytest.mark.parametrize("defect", ["changed", "short", "missing", "symlink", "spent"])
def test_blocked_before_credentials(records: GeneratedRecords, image: bytes, defect: str) -> None:
    path = records.root / "g5.10-input" / NAME
    if defect == "changed":
        path.write_bytes(image[:-1] + b"x")
    elif defect == "short":
        path.write_bytes(image[:-1])
    elif defect == "missing":
        path.unlink()
    elif defect == "symlink":
        path.symlink_to(path.rename(path.with_suffix(".other")))
    else:
        records.folder.mkdir()
    with (
        patch.object(runner, "restricted_settings") as settings,
        pytest.raises((OSError, ValueError)),
    ):
        Run(records, image, doc(image)).run()
    settings.assert_not_called()


def test_provider_boundary_rechecks_everything(records: GeneratedRecords, image: bytes) -> None:
    inner = Mock()
    records.reserve(records.pin)
    for fmt, data, deadline in (
        (DocumentFormat.JPEG, image, 1e15),
        (DocumentFormat.PNG, image[:-1], 1e15),
        (DocumentFormat.PNG, image, 0.0),
    ):
        guard = OnePNG(inner, records.pin, deadline, records)
        with pytest.raises(ProcessingError):
            asyncio.run(guard.analyze(ReceiptDocument(format=fmt, content=data)))
    inner.analyze.assert_not_called()


def test_cancellation_is_recorded(records: GeneratedRecords, image: bytes) -> None:
    test = Run(records, image, doc(image))
    target = "app.bot.kbzpay.ReceiptAssessmentService.assess"
    with patch(target, side_effect=asyncio.CancelledError), pytest.raises(asyncio.CancelledError):
        test.run()
    assert test.record()["failure"] == "CANCELLED"
    assert test.record()["dispatch_count"] == 0


def test_single_operator_and_exact_flag(
    records: GeneratedRecords, image: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ALLOWED_TELEGRAM_USER_IDS", "[1,2]")
    with pytest.raises(ValueError, match=r"^$"):
        Run(records, image).run()
    with patch.object(runner, "_session") as session:
        for args in ([], ["--reset"], [runner._AUTHORIZE, "--check"]):
            assert runner.main(args) == 2
        session.assert_not_called()
    assert runner._SECONDS == 300


def test_check_is_read_only(
    records: GeneratedRecords, image: bytes, capsys: pytest.CaptureFixture[str]
) -> None:
    with (
        patch.object(runner, "ROOT", records.root),
        patch.object(runner, "GeneratedRecords", lambda _root: records),
        patch.object(runner, "restricted_settings", side_effect=AssertionError),
    ):
        assert runner.main(["--check"]) == 0
        assert not records.folder.exists()
        records.folder.mkdir()
        assert runner.main(["--check"]) == 1
    assert "already spent" in capsys.readouterr().out


def test_only_provenance_chunk_removed(image: bytes, plain: bytes) -> None:
    assert without_provenance(image) == plain
    assert without_provenance(plain) == plain
    with Image.open(BytesIO(image)) as a, Image.open(BytesIO(plain)) as b:
        assert a.tobytes() == b.tobytes()


# --- Ground truth stays outside the product -------------------------------------------


def test_ground_truth_not_in_app() -> None:
    labels = re.compile(
        r"lumen|testpay|TEST-000042|25,?000\.00|2025-11-18|18 Nov|10:24|chatgpt|openai|"
        r"g510_review|generative ai",
        re.IGNORECASE,
    )
    for path in (ROOT / "app").rglob("*.py"):
        text = path.read_text().replace("tools/g510_review.py", "")
        assert not labels.search(text), path.name
    assert re.fullmatch("[0-9a-f]{64}", store.APPROVED.digest)


def test_review_reports_without_scoring_origin() -> None:
    record = {
        "run": "G5.10",
        "dispatch_count": 1,
        "http_status": 200,
        "extraction": "extraction-v4",
        "policy": "G5.10-v4",
        "validated_result": {
            "document_type": "PAYMENT_RECEIPT",
            "languages": ["ENGLISH"],
            "transaction": {**g510_review.EXPECTED, "amount": "2500.00", "currency": None},
            "date_check": "CONSISTENT",
            "assessment": "SUSPICIOUS",
            "reason": "SUSPICIOUS_INDICATOR",
            "local_quality": "ADEQUATE",
            "observations": [
                {
                    "category": "VISUAL_INCONSISTENCY",
                    "indicator": "EDIT_ARTIFACT",
                    "severity": "HIGH",
                    "description": "Overlay text",
                }
            ],
        },
    }
    text = g510_review.review(record)
    assert "amount: mismatch" in text
    assert "currency: missing" in text
    assert "transaction_date: match" in text
    assert "[strong] VISUAL_INCONSISTENCY / EDIT_ARTIFACT / HIGH: Overlay text" in text
    assert "SUSPICIOUS (SUSPICIOUS_INDICATOR)" in text
    assert "detected: NOT ASSESSED" in text
