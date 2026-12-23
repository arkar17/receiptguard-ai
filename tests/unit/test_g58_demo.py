"""G5.8 restricted Telegram demonstration. Synthetic transports only; never the authorized flag."""

import asyncio
import base64
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch

import httpx2
import pytest
from app import telegram_demo as demo_main
from app.bot import messages
from app.bot.demo import MAX_PER_SESSION, PINS, AttemptLedger, Pin, _PinnedOneShot, identify
from app.errors import ProcessingError
from app.providers.gemini_schema import PROMPT_V3
from app.schemas.document import ReceiptDocument
from app.schemas.enums import DocumentFormat
from telegram.request import BaseRequest
from tools import demo_preview
from tools import development_eval as base
from tools import targeted_eval_v3 as targeted
from tools.dataset import OUTPUT, load
from tools.preserved_artifacts import ALL_PRESERVED, G56_TGT_1

from tests import reference_fonts
from tests.unit.test_g54_eval_runner import CLAIMS, Script
from tests.unit.test_gemini import KEY, MARKER, envelope
from tests.unit.test_submission import attachment
from tests.unit.test_telegram import PRIVATE, assert_masked, message
from tests.unit.test_telegram_experiment import API, Poll
from tests.unit.test_telegram_experiment import isolated as isolated

ROOT = Path(__file__).resolve().parents[2]
PREVIEW = ROOT / "docs/previews/G5.8.1-english-telegram-previews.md"


@pytest.fixture(scope="module")
def images() -> dict[str, bytes]:
    if OUTPUT.is_dir():
        return {p.sample_id: (OUTPUT / p.file_name).read_bytes() for p in PINS}
    if reference_fonts.available():
        from tools.render_dataset import generate

        rendered = generate()
        return {p.sample_id: rendered[p.sample_id] for p in PINS}
    pytest.skip("reference PNGs or reviewed macOS fonts required")


def doc(index: int | None, name: str | None = None, **changes: Any) -> dict[str, object]:
    if index is None:
        fields: dict[str, Any] = {"file_id": "other", "file_size": 1234}
    else:
        pin = PINS[index]
        fields = {"file_id": f"pin{index}", "file_size": pin.size, "file_name": pin.file_name}
    if name is not None:
        fields["file_name"] = name
    document = {"file_unique_id": "u", "mime_type": "image/png", **fields, **changes}
    return attachment(document=document)


class Demo:
    def __init__(self, images: dict[str, bytes], ledger: Path, *items: dict[str, object]):
        self.api = API()
        self.poll = Poll(*items)
        files = {f"pin{i}": images[p.sample_id] for i, p in enumerate(PINS)}
        files["other"] = b"\x89PNG\r\n\x1a\n" + b"\x00" * 1226
        self.files = files
        self.gemini = Script()
        self.adapters = iter([self.api, self.poll])
        self.ledger = ledger

    def request(self) -> BaseRequest:
        return next(self.adapters).adapter()

    async def run(self, seconds: float = 6) -> int:
        return await demo_main._session(
            self.request,
            lambda: demo_preview._files(self.files),
            self.gemini,
            seconds=seconds,
            ledger_dir=self.ledger,
        )

    @property
    def requests(self) -> list[Any]:
        return [r for client in self.gemini.clients for r in client.requests]


# --- Pins ----------------------------------------------------------------------------


def test_pins_resolved_from_manifest(images: dict[str, bytes]) -> None:
    demo_main.check_pins()
    manifest = {s.sample_id: s for s in load().samples}
    assert [p.sample_id for p in PINS] == ["f02-modified", "f04-clean", "f04-low_quality"]
    for pin in PINS:
        sample = manifest[pin.sample_id]
        assert sample.partition == "development"
        assert sample.sha256 == pin.sha256
        assert identify(images[pin.sample_id]) == pin
        assert len(images[pin.sample_id]) == pin.size


def test_changed_manifest_blocks(tmp_path: Path) -> None:
    changed = tmp_path / "g5.1-r1.json"
    changed.write_bytes(demo_main.MANIFEST.read_bytes() + b" ")
    with pytest.raises(ProcessingError):
        demo_main.check_pins(changed)


def test_identify_exact_bytes_only(images: dict[str, bytes]) -> None:
    data = images["f02-modified"]
    assert identify(data[:-1] + bytes([data[-1] ^ 1])) is None
    assert identify(data[:-1]) is None
    assert identify(data + b"\x00") is None
    assert identify(b"") is None


def test_one_shot_wrapper_rechecks_and_caps(images: dict[str, bytes]) -> None:
    factory = Mock()
    wrapper = _PinnedOneShot(factory)
    with pytest.raises(ProcessingError):
        asyncio.run(wrapper.analyze(ReceiptDocument(format=DocumentFormat.PNG, content=b"x")))
    factory.assert_not_called()
    wrapper.opened = MAX_PER_SESSION
    pinned = ReceiptDocument(format=DocumentFormat.PNG, content=images["f04-clean"])
    with pytest.raises(ProcessingError):
        asyncio.run(wrapper.analyze(pinned))
    factory.assert_not_called()


# --- Session -------------------------------------------------------------------------


def test_end_to_end(images: dict[str, bytes], tmp_path: Path) -> None:
    ledger = tmp_path / "ledger"
    photo = attachment(photo=[{"file_id": "p", "file_unique_id": "p", "width": 8, "height": 8}])
    test = Demo(
        images,
        ledger,
        message("/start"),
        attachment(3, document={"file_id": "pin0", "file_unique_id": "u"}),  # Not allowlisted.
        photo,
        doc(None, "receipt.png"),
        doc(None, "statement.pdf", mime_type="application/pdf"),
        doc(0, name="f04-clean.png"),  # Approved bytes under another approved name.
        doc(0),
        doc(0),
        doc(1),
        doc(2),
    )
    assert asyncio.run(test.run()) == 3
    texts = test.api.texts
    assert texts[0] == messages.DEMO_HELP
    # The non-allowlisted sender gets no reply at all.
    rejected = messages.DEMO_REJECTED
    assert texts[1:5] == [rejected, rejected, messages.PDF, rejected]
    assert texts[5] == messages.PROCESSING
    assert messages.DEMO_DUPLICATE in texts
    results = [t for t in texts if "Payment remains unverified" in t]
    assert len(results) == 3
    for text in results:
        assert messages.DEMO_FOOTER in text
        assert "အတည်မပြုရသေးပါ" not in text
    assert "Session checks used: 3/3 · Receipts left: 0" in results[-1]
    # Real (mock) provider output is shown: its provider name appears, escaped.
    assert MARKER in results[0]
    assert len(test.gemini.clients) == 3
    for client, pin in zip(test.gemini.clients, PINS, strict=True):
        (request,) = client.requests
        body = json.loads(request.content)
        assert body["systemInstruction"]["parts"] == [{"text": PROMPT_V3}]
        inline = body["contents"][0]["parts"][0]["inlineData"]
        assert base64.urlsafe_b64decode(inline["data"]) == images[pin.sample_id]
        # The sample identity never reaches the provider.
        assert pin.sample_id.encode() not in request.content
    assert test.api.closed
    assert test.poll.closed
    files = sorted(p.name for p in ledger.iterdir())
    assert files == sorted(
        [f"{p.sample_id}.json" for p in PINS]
        + [f"{p.sample_id}.outcome.json" for p in PINS]
        + ["run.lock"]
    )
    assert stat.S_IMODE(ledger.stat().st_mode) == 0o700
    stored = "".join(p.read_text() for p in ledger.glob("*.json"))
    assert MARKER not in stored
    assert KEY not in stored
    assert_masked(str(texts) + stored)
    outcome = json.loads((ledger / "f04-clean.outcome.json").read_text())
    assert outcome["run"] == "G5.8-DEMO"
    assert outcome["outcome"] in ("SUSPICIOUS", "INCONCLUSIVE", "NO_OBVIOUS_ANOMALIES")


def test_result_follows_provider_output_not_sample(
    images: dict[str, bytes], tmp_path: Path
) -> None:
    """The same pinned image gives different verdicts for different provider responses."""
    edited = json.loads(json.dumps(CLAIMS))
    edited["observations"] = [
        {
            "category": "VISUAL_INCONSISTENCY",
            "severity": "HIGH",
            "indicator": "EDIT_ARTIFACT",
            "description": "x",
        }
    ]
    statuses = []
    for index, claims in enumerate((CLAIMS, edited)):
        test = Demo(images, tmp_path / f"ledger{index}", doc(1))
        response = httpx2.Response(200, json=envelope(json.dumps(claims)))
        test.gemini.responses = {0: lambda response=response: response}  # type: ignore[misc]
        with pytest.raises(TimeoutError):
            asyncio.run(test.run(1.5))
        statuses.append(json.loads((test.ledger / "f04-clean.outcome.json").read_text()))
    assert statuses[0]["outcome"] != "SUSPICIOUS"
    assert statuses[1] == {
        "run": "G5.8-DEMO",
        "sample_id": "f04-clean",
        "outcome": "SUSPICIOUS",
        "reason": "SUSPICIOUS_INDICATOR",
    }


def test_provider_failure_is_separate_and_never_retried(
    images: dict[str, bytes], tmp_path: Path
) -> None:
    test = Demo(images, tmp_path / "ledger", doc(0), doc(0), doc(1), doc(2))
    test.gemini.responses = {0: lambda: httpx2.Response(503, text=PRIVATE)}
    assert asyncio.run(test.run()) == 3
    failure = next(t for t in test.api.texts if t.startswith(messages.PROVIDER_FAILED))
    assert test.api.replies[test.api.texts.index(failure)]["parse_mode"] == ["HTML"]
    assert "No assessment was performed" in failure
    assert messages.DEMO_FOOTER in failure
    assert messages.DEMO_NOT_RETRIED in failure
    assert "Suspicious" not in failure
    assert "Inconclusive" not in failure
    assert messages.DEMO_DUPLICATE in test.api.texts
    assert len(test.gemini.clients) == 3
    outcome = json.loads((test.ledger / "f02-modified.outcome.json").read_text())
    assert outcome["outcome"] == "PROVIDER_UNAVAILABLE"
    assert_masked(str(test.api.texts))


def test_attempts_persist_across_sessions(images: dict[str, bytes], tmp_path: Path) -> None:
    ledger = tmp_path / "ledger"
    first = Demo(images, ledger, doc(0))
    with pytest.raises(TimeoutError):
        asyncio.run(first.run(1.5))
    assert len(first.requests) == 1
    second = Demo(images, ledger, doc(0))
    with pytest.raises(TimeoutError):
        asyncio.run(second.run(1.5))
    assert second.requests == []
    assert messages.DEMO_DUPLICATE in second.api.texts
    third = Demo(images, ledger, doc(1), doc(2))
    assert asyncio.run(third.run()) == 2
    spent = Demo(images, ledger, doc(1))
    with pytest.raises(ProcessingError):
        asyncio.run(spent.run())
    assert spent.api.calls == []
    assert spent.requests == []


def test_crashed_reservation_is_never_retried(images: dict[str, bytes], tmp_path: Path) -> None:
    ledger = tmp_path / "ledger"
    AttemptLedger(ledger).reserve(PINS[1])  # Reserved, outcome unknown (e.g. a crash).
    test = Demo(images, ledger, doc(1))
    with pytest.raises(TimeoutError):
        asyncio.run(test.run(1.5))
    assert test.requests == []
    assert messages.DEMO_DUPLICATE in test.api.texts


def test_concurrent_session_refused(images: dict[str, bytes], tmp_path: Path) -> None:
    ledger = AttemptLedger(tmp_path / "ledger")
    with ledger.locked():
        test = Demo(images, tmp_path / "ledger", doc(0))
        with pytest.raises(ProcessingError):
            asyncio.run(test.run())
    assert test.api.calls == []
    assert test.requests == []


@pytest.mark.parametrize("target", ["unknown.json", "f02-modified.txt"])
def test_tampered_ledger_refused(target: str, tmp_path: Path) -> None:
    folder = tmp_path / "ledger"
    folder.mkdir(mode=0o700)
    (folder / target).write_text("{}")
    with pytest.raises(ProcessingError):
        AttemptLedger(folder)


def test_unsafe_ledger_permissions(tmp_path: Path) -> None:
    folder = tmp_path / "ledger"
    folder.mkdir(mode=0o755)
    folder.chmod(0o755)
    with pytest.raises(ProcessingError):
        AttemptLedger(folder)


def test_session_deadline_bounded() -> None:
    factory = Mock()
    for seconds in (0, -1, 601, float("inf")):
        with pytest.raises(ProcessingError):
            asyncio.run(demo_main._session(factory, factory, factory, seconds=seconds))
    factory.assert_not_called()
    assert demo_main._MAX_SECONDS == 600


@pytest.mark.parametrize(
    ("name", "value"),
    [("ALLOWED_TELEGRAM_USER_IDS", "[]"), ("GOOGLE_GENAI_USE_VERTEXAI", "1")],
)
def test_preflight_refuses_unsafe_configuration(
    name: str, value: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    os.environ[name] = value
    factory = Mock()
    with pytest.raises(ProcessingError):
        asyncio.run(demo_main._session(factory, factory, factory, ledger_dir=tmp_path / "l"))
    factory.assert_not_called()
    assert not (tmp_path / "l").exists()


@pytest.mark.parametrize(
    "args",
    [[], ["--live"], ["--authorize-g4-3-2-one-synthetic-session"], [demo_main._AUTHORIZATION, "x"]],
)
def test_cli_disabled(args: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    with patch.object(demo_main, "_session") as session:
        assert demo_main.main(args) == 2
    session.assert_not_called()
    assert capsys.readouterr().out == "DISABLED\n"


def test_check_is_offline(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with (
        patch.object(demo_main, "LEDGER", tmp_path / "ledger"),
        patch.object(demo_main, "_session") as session,
    ):
        assert demo_main.main(["--check"]) == 0
    session.assert_not_called()
    out = capsys.readouterr().out
    assert out.startswith("READY OFFLINE | G5.8 restricted demonstration | manifest verified")
    assert "not started" in out
    assert not (tmp_path / "ledger").exists()


def test_pin_type_is_frozen() -> None:
    with pytest.raises(AttributeError):
        PINS[0].sha256 = "0" * 64  # type: ignore[misc]
    assert isinstance(PINS[0], Pin)


# --- Previews and G5.7 closure -------------------------------------------------------


def test_demo_preview_current_and_labelled() -> None:
    if not OUTPUT.is_dir():
        pytest.skip("reference PNGs required")
    document = demo_preview.markdown()
    assert PREVIEW.read_text(encoding="utf-8") == document
    assert "fictional" in document
    for header in (
        "Suspicious receipt",
        "Inconclusive",
        "No suspicious indicators observed",
        "Analysis unavailable",
    ):
        assert header in document
    for pin in PINS:
        assert pin.sample_id not in document
    assert demo_preview.main(["--live"]) == 2


def test_targeted_run_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(base, "ROOT", tmp_path)
    assert not targeted.closed()
    report = tmp_path / "evaluations" / next(iter(G56_TGT_1))
    report.parent.mkdir(parents=True)
    report.write_text("present")
    assert targeted.closed()
    with (
        patch.object(base, "_network_transport") as network,
        patch.object(base, "_plan") as plan,
        pytest.raises(ProcessingError),
    ):
        asyncio.run(targeted._run(network, authorization=targeted.AUTHORIZATION, authorized=1))
    plan.assert_not_called()
    network.assert_not_called()


def test_preserved_artifacts_unchanged() -> None:
    """Every historical and targeted artifact present in this checkout is unchanged."""
    assert len(ALL_PRESERVED) == 53
    summary = targeted.verify_preserved()
    assert summary.endswith(f"/{len(ALL_PRESERVED)} present and unchanged")


def test_cold_import() -> None:
    probe = """
import sys
sys.path.insert(0,sys.argv[1])
def guard(event,args):
    opened = event=='open' and str(args[0]).endswith(('.env','.png','.json'))
    if event.startswith('socket.') or opened:
        raise AssertionError('unexpected startup')
sys.addaudithook(guard)
from unittest.mock import patch
with (
    patch('app.config.load_settings',side_effect=AssertionError),
    patch('telegram.ext.Application.builder',side_effect=AssertionError),
):
    import app.telegram_demo
assert 'google.genai' not in sys.modules
"""
    subprocess.run(  # noqa: S603 - fixed probe with no inherited environment
        [sys.executable, "-I", "-c", probe, str(ROOT)],
        check=True,
        env={},
    )
