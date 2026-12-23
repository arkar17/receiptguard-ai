"""Only generated images and mock adapters. Never use the operator's pin or live CLI."""

import asyncio
import base64
import hashlib
import json
import os
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch

import httpx2
import pytest
from app import telegram_kbzpay as runner
from app.bot.kbzpay import OneJPEG
from app.errors import ProcessingError
from app.kbzpay_records import MIME, NAME, Records, candidate
from app.providers.gemini_schema import PROMPT_V3
from app.schemas.document import ReceiptDocument
from app.schemas.enums import DocumentFormat
from PIL import Image
from telegram.request import BaseRequest

from tests.unit.test_g54_eval_runner import CLAIMS, Script
from tests.unit.test_gemini import KEY, MARKER, envelope
from tests.unit.test_submission import FILE, Files, attachment
from tests.unit.test_telegram import TOKEN, message
from tests.unit.test_telegram_experiment import API, Poll


@pytest.fixture
def image(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> bytes:
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setattr(
        os,
        "environ",
        {
            "TELEGRAM_BOT_TOKEN": TOKEN.get_secret_value(),
            "ALLOWED_TELEGRAM_USER_IDS": "[1]",
            "GEMINI_API_KEY": KEY,
        },
    )
    stream = BytesIO()
    Image.new("RGB", (640, 960), "white").save(stream, "JPEG", progressive=True)
    data = stream.getvalue()
    path = tmp_path / "g5.9-input" / NAME
    path.parent.mkdir()
    path.write_bytes(data)
    path.chmod(0o600)
    return data


@pytest.fixture
def records(image: bytes, tmp_path: Path) -> Records:
    db = Records(tmp_path)
    db.confirm(hashlib.sha256(image).hexdigest(), owner_confirmed_privacy_and_eligibility=True)
    return db


def doc(data: bytes, user: int = 1, **changes: object) -> dict[str, object]:
    return attachment(
        user,
        document={**FILE, "file_name": NAME, "file_size": len(data), "mime_type": MIME, **changes},
    )


class Run:
    def __init__(self, db: Records, data: bytes, *items: dict[str, object]):
        self.db = db
        self.api = API()
        self.poll = Poll(*items)
        self.adapters = iter([self.api, self.poll])
        self.files = Files(data)
        self.gemini = Script()

    def request(self) -> BaseRequest:
        return next(self.adapters).adapter()

    async def run(self, seconds: float = 5) -> None:
        await runner._session(
            self.request, lambda: self.files, self.gemini, root=self.db.root, seconds=seconds
        )


def test_confirmation_required(image: bytes, tmp_path: Path) -> None:
    db = Records(tmp_path)
    digest = hashlib.sha256(image).hexdigest()
    with pytest.raises(PermissionError):
        db.confirm(digest, owner_confirmed_privacy_and_eligibility=False)
    with pytest.raises(ValueError, match=r"^$"):
        db.confirm("0" * 64, owner_confirmed_privacy_and_eligibility=True)
    assert runner.main(["--check"]) == 1
    assert not db.folder.exists()


@pytest.mark.parametrize(
    "defect", ["png", "junk", "suffix", "comment", "symlink", "public", "oversize"]
)
def test_invalid_candidate(image: bytes, tmp_path: Path, defect: str) -> None:
    path = tmp_path / "g5.9-input" / NAME
    if defect == "symlink":
        path.symlink_to(path.rename(path.with_suffix(".other")))
    elif defect == "public":
        path.chmod(0o644)
    elif defect == "oversize":
        with path.open("ab") as f:
            f.truncate(11 * 1024**2)
    elif defect == "png":
        Image.new("RGB", (10, 10)).save(path, "PNG")
    else:
        path.write_bytes(
            {
                "junk": b"x",
                "suffix": image + b"x",
                "comment": image[:2] + b"\xff\xfe\x00\x03x" + image[2:],
            }[defect]
        )
    with pytest.raises((OSError, ValueError, ProcessingError)):
        candidate(tmp_path)


def test_check_is_private_and_read_only(
    records: Records, image: bytes, capsys: pytest.CaptureFixture[str]
) -> None:
    pin = records.folder / "pin.json"
    raw = pin.read_bytes()
    assert pin.stat().st_mode & 0o777 == 0o600
    with (
        patch.object(runner, "restricted_settings", side_effect=AssertionError),
        patch.object(runner, "_request", side_effect=AssertionError),
    ):
        assert runner.main(["--check"]) == 0
        for args in ([], ["--live"], [runner._AUTHORIZE, "--check"], ["--reset"]):
            assert runner.main(args) == 2
    out = capsys.readouterr().out
    assert "READY OFFLINE" in out
    assert hashlib.sha256(image).hexdigest() not in out
    assert pin.read_bytes() == raw
    with records.locked():
        assert runner.main(["--check"]) == 1
    with pytest.raises(FileExistsError):
        records.confirm(
            candidate(records.root).digest, owner_confirmed_privacy_and_eligibility=True
        )


@pytest.mark.parametrize(
    "defect", ["tamper", "replace", "reserved", "outcome", "link", "extra", "public"]
)
def test_fail_closed_before_credentials(records: Records, image: bytes, defect: str) -> None:
    pin = records.folder / "pin.json"
    if defect == "tamper":
        pin.write_bytes(pin.read_bytes().replace(b"true", b"false"))
    elif defect == "replace":
        (records.root / "g5.9-input" / NAME).write_bytes(image[:15] + b"x" + image[16:])
    elif defect == "public":
        records.folder.chmod(0o755)
    elif defect == "link":
        pin.symlink_to(pin.rename(records.root / "other"))
    else:
        (records.folder / (defect + ".json")).touch()
    test = Run(records, image)
    with (
        patch.object(runner, "restricted_settings") as settings,
        pytest.raises((OSError, ValueError)),
    ):
        asyncio.run(test.run())
    settings.assert_not_called()
    assert runner.main(["--check"]) == 1


def test_exact_jpeg_and_actual_assessment(records: Records, image: bytes) -> None:
    test = Run(records, image, message("/start"), doc(image, 2), doc(image), doc(image))
    claims = {
        **CLAIMS,
        "transaction": {**CLAIMS["transaction"], "provider_name": "KBZ Pay"},
        "observations": [
            {
                "category": "VISUAL_INCONSISTENCY",
                "severity": "HIGH",
                "indicator": "EDIT_ARTIFACT",
                "description": MARKER,
            }
        ],
    }
    test.gemini.responses[0] = lambda: httpx2.Response(200, json=envelope(json.dumps(claims)))
    asyncio.run(test.run())
    assert test.files.methods == ["POST", "GET"]
    help_text, processing, result = test.api.texts
    assert "redacted JPEG" in help_text
    assert "Reviewing" in processing
    assert result.startswith("<b>🔴 Suspicious receipt</b>")
    assert "1/1" in result
    assert "Payment remains unverified" in result
    assert "Synthetic" not in result
    assert test.api.replies[-1]["parse_mode"] == ["HTML"]
    (client,) = test.gemini.clients
    (request,) = client.requests
    assert "gemini-3.5-flash-lite" in str(request.url)
    body = json.loads(request.content)
    assert body["systemInstruction"]["parts"] == [{"text": PROMPT_V3}]
    inline = body["contents"][0]["parts"][0]["inlineData"]
    assert inline["mime_type"] == MIME
    assert base64.urlsafe_b64decode(inline["data"]) == image
    assert NAME.encode() not in request.content
    raw = (records.folder / "outcome.json").read_text()
    assert all(s not in raw for s in ("00010003", "1460", MARKER, KEY, "KBZ Pay"))
    record = json.loads(raw)
    assert record["provider"] == "match"
    assert record["receipt_recognized"]
    assert record["english_only"]
    assert record["assessment"] == "SUSPICIOUS"
    assert record["reason"] == "SUSPICIOUS_INDICATOR"
    assert record["extracted"]["amount"]
    assert not record["extracted"]["fee"]
    assert runner.main(["--check"]) == 1
    with pytest.raises(PermissionError):
        asyncio.run(test.run())


def test_rejected_documents(records: Records, image: bytes) -> None:
    items = [doc(image, mime_type=x) for x in (None, "application/octet-stream", "image/png")]
    items.extend(
        [
            doc(image, file_name="other.jpeg"),
            doc(image, file_size=None),
            doc(image, file_size=len(image) + 1),
            {**doc(image), "caption": "x"},
            {**doc(image), "media_group_id": "1"},
            attachment(photo=[{**FILE, "width": 3, "height": 3}]),
            doc(image),
        ]
    )
    test = Run(records, image, *items)
    test.files = Files(image[:-1] + b"x")
    with pytest.raises(TimeoutError):
        asyncio.run(test.run(0.5))
    assert test.files.methods == ["POST", "GET"]
    assert len(test.api.texts) == len(items)
    assert all("No assessment" in text for text in test.api.texts)
    assert not test.gemini.clients[0].requests
    assert runner.main(["--check"]) == 0


def test_provider_failure_spent(records: Records, image: bytes) -> None:
    test = Run(records, image, doc(image))
    test.gemini.responses[0] = lambda: httpx2.Response(503)
    with pytest.raises(ProcessingError):
        asyncio.run(test.run())
    assert len(test.gemini.clients[0].requests) == 1
    assert "No assessment was performed" in test.api.texts[-1]
    assert json.loads((records.folder / "outcome.json").read_bytes()) == {
        "error": "PROVIDER_UNAVAILABLE",
        "assessment": None,
    }
    assert runner.main(["--check"]) == 1


def test_cancellation_spent(records: Records, image: bytes) -> None:
    test = Run(records, image, doc(image))
    with (
        patch("app.bot.kbzpay.ReceiptAssessmentService.assess", side_effect=asyncio.CancelledError),
        pytest.raises(asyncio.CancelledError),
    ):
        asyncio.run(test.run())
    assert (records.folder / "reserved.json").exists()
    assert not (records.folder / "outcome.json").exists()
    assert runner.main(["--check"]) == 1


def test_deadline_and_provider_boundary(records: Records, image: bytes) -> None:
    mock = Mock()
    pin = records.ready()
    for fmt, data, deadline in (
        (DocumentFormat.PNG, image, 1e15),
        (DocumentFormat.JPEG, image[:-1], 1e15),
        (DocumentFormat.JPEG, image, 0.0),
    ):
        with pytest.raises(ProcessingError):
            asyncio.run(
                OneJPEG(mock, pin, deadline, records).analyze(
                    ReceiptDocument(format=fmt, content=data)
                )
            )
    mock.analyze.assert_not_called()
    assert runner._SECONDS == 300
    for seconds in (0, 301, float("nan")):
        with pytest.raises(ValueError, match=r"^$"):
            asyncio.run(Run(records, image).run(seconds))


def test_single_operator_only(
    records: Records, image: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ALLOWED_TELEGRAM_USER_IDS", "[1,2]")
    test = Run(records, image)
    with pytest.raises(ValueError, match=r"^$"):
        asyncio.run(test.run())
    assert not test.gemini.clients


@pytest.mark.parametrize("state", ["withdrawn", "empty", "false", "spent", "missing"])
def test_no_input_access_without_current_approval(
    records: Records, image: bytes, state: str
) -> None:
    pin = records.folder / "pin.json"
    if state == "withdrawn":
        (records.folder / "privacy-withdrawn").touch()
    elif state == "spent":
        (records.folder / "reserved.json").touch()
    elif state == "false":
        pin.write_bytes(pin.read_bytes().replace(b"true", b"false"))
    else:
        pin.unlink()
        if state == "missing":
            records.folder.rmdir()
    with (
        patch("app.kbzpay_records.candidate") as inspect,
        patch.object(runner, "restricted_settings") as settings,
    ):
        assert runner.main(["--check"]) == 1
        with pytest.raises((PermissionError, FileNotFoundError)):
            asyncio.run(Run(records, image).run())
        if state == "withdrawn":
            with pytest.raises(PermissionError):
                records.confirm("0" * 64, owner_confirmed_privacy_and_eligibility=True)
    inspect.assert_not_called()
    settings.assert_not_called()


def test_nonreceipt_is_not_assumed_to_be_kbzpay(records: Records, image: bytes) -> None:
    test = Run(records, image, doc(image))
    claims = {"document_type": "OTHER_DOCUMENT", "quality": "UNKNOWN", "languages": ["UNKNOWN"]}
    test.gemini.responses[0] = lambda: httpx2.Response(200, json=envelope(json.dumps(claims)))
    asyncio.run(test.run())
    record = json.loads((records.folder / "outcome.json").read_bytes())
    assert record["provider"] == "missing"
    assert not record["receipt_recognized"]
    assert not record["english_only"]
    assert not any(record["extracted"].values())
    assert record["assessment"] == "INCONCLUSIVE"
    assert record["reason"] == "NOT_A_RECEIPT"
    assert "🟡 Inconclusive" in test.api.texts[-1]


@pytest.mark.parametrize("gate", ["pending", "webhook"])
def test_no_queue_changes(records: Records, image: bytes, gate: str) -> None:
    test = Run(records, image, doc(image))
    if gate == "pending":
        test.api.pending = 1
    else:
        test.api.webhook = "https://example.invalid"
    with pytest.raises(ProcessingError):
        asyncio.run(test.run())
    assert not test.poll.offsets
    assert not test.gemini.clients[0].requests
    assert runner.main(["--check"]) == 0


def test_withdrawal_after_reservation_stops_provider(records: Records, image: bytes) -> None:
    pin = records.ready()
    mock = Mock()
    guard = OneJPEG(mock, pin, 1e15, records)
    document = ReceiptDocument(format=DocumentFormat.JPEG, content=image)
    with pytest.raises(PermissionError):
        asyncio.run(guard.analyze(document))
    records.reserve(pin)
    (records.folder / "privacy-withdrawn").touch()
    with pytest.raises(PermissionError):
        asyncio.run(guard.analyze(document))
    mock.analyze.assert_not_called()
