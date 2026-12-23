"""G5.12 combined policy, report and restricted session.

Credentials are really signed and really verified, by throwaway keys made in memory.
Telegram and Gemini are always mock transports. Never the live command.
"""

import asyncio
import base64
import hashlib
import json
import os
import re
import sys
from collections.abc import Callable
from datetime import date
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import httpx2
import pytest
from app import telegram_provenance_demo as runner
from app.bot import provenance_demo
from app.bot.combined_report import render_combined
from app.config import AppSettings
from app.errors import ProcessingError, ProcessingErrorCode
from app.generated_records import MIME, NAME, PNGPin, without_provenance
from app.kbzpay_records import MIME as JPEG_MIME
from app.kbzpay_records import NAME as JPEG_NAME
from app.kbzpay_records import PrivacyHoldError, Records, _serialize
from app.origin import process
from app.origin.provenance import C2PAInspector, unavailable
from app.provenance_demo_records import Demo2Records, DemoRecords
from app.schemas.analysis import AnalysisResult
from app.schemas.combined import (
    CombinedAssessment,
    Finding,
    ImageOrigin,
    Recognition,
    decide_v5,
    image_origin,
)
from app.schemas.document import ReceiptDocument
from app.schemas.enums import (
    AssessmentStatus,
    DecisionReason,
    DocumentFormat,
    ObservationIndicator,
    ObservationSeverity,
)
from app.schemas.origin import AIScope, LocalFailure, ProvenanceEvidence, ProvenanceState
from app.schemas.provider import ProviderAnalysis
from app.services.assessment import POLICIES, POLICY_V4
from app.services.combined import CombinedAssessmentService
from app.services.file_inspection import ReceiptUpload
from PIL import Image
from pydantic import ValidationError
from tools import g512_evaluate

from tests.unit.test_g54_eval_runner import CLAIMS, Script
from tests.unit.test_g56_assessment import analysis, encode, obs, text_image
from tests.unit.test_g510 import decide
from tests.unit.test_g511 import Authority, artifact, png
from tests.unit.test_g581_english import check_interface
from tests.unit.test_gemini import KEY, envelope
from tests.unit.test_submission import FILE, Files, Stream, attachment
from tests.unit.test_telegram import TOKEN, message
from tests.unit.test_telegram_experiment import API, Poll

ROOT = Path(__file__).resolve().parents[2]
States = ProvenanceState
SIGNER = "Reviewed Test Signer"
EDIT = obs(ObservationSeverity.HIGH, ObservationIndicator.EDIT_ARTIFACT)


def origin(
    state: ProvenanceState, scope: AIScope | None = None, signer: str | None = None
) -> ProvenanceEvidence:
    return g512_evaluate._simulated(state, scope, signer)


GENERATED = origin(States.VERIFIED_AI_ORIGIN, AIScope.FULLY_GENERATED, SIGNER)
EDITED = origin(States.VERIFIED_AI_ORIGIN, AIScope.AI_EDITED, SIGNER)
MISSING = origin(States.NO_PROVENANCE)
BROKEN = unavailable(LocalFailure.TIMEOUT, 1.0)
UNVERIFIED = [
    origin(States.VERIFIED_PROVENANCE_OTHER, signer=SIGNER),
    origin(States.UNTRUSTED_PROVENANCE),
    origin(States.INVALID_PROVENANCE),
    MISSING,
    BROKEN,
]


def combine(receipt: AnalysisResult | None, provenance: ProvenanceEvidence) -> CombinedAssessment:
    return CombinedAssessment(
        original_sha256="0" * 64,
        finding=decide_v5(receipt, provenance),
        receipt=receipt,
        receipt_failure=None if receipt else ProcessingErrorCode.PROVIDER_UNAVAILABLE,
        provenance=provenance,
    )


# --- Policy ------------------------------------------------------------------------------


def test_full_generation_leads_whatever_the_review_says() -> None:
    for receipt in (decide(POLICY_V4), decide(POLICY_V4, EDIT), None):
        assert decide_v5(receipt, GENERATED) is Finding.AI_GENERATED_IMAGE


def test_ai_editing_is_not_called_fraud_or_full_generation() -> None:
    clean, unclear = decide(POLICY_V4), decide(POLICY_V4, transaction_reference=None)
    for receipt in (clean, unclear, None):
        assert decide_v5(receipt, EDITED) is Finding.AI_INVOLVEMENT
        text = render_combined(combine(receipt, EDITED))
        assert "AI-generated image detected" not in text
        assert "does not show which details changed" in text
    # Existing suspicious evidence keeps its priority and the editing stays visible.
    text = render_combined(combine(decide(POLICY_V4, EDIT), EDITED))
    assert text.startswith("<b>🔴 Suspicious receipt</b>\nImage origin: AI editing")


@pytest.mark.parametrize("provenance", UNVERIFIED)
def test_unverified_origin_never_changes_the_review(provenance: ProvenanceEvidence) -> None:
    expected = [
        (decide(POLICY_V4), Finding.NO_VISIBLE_IRREGULARITIES),
        (decide(POLICY_V4, EDIT), Finding.SUSPICIOUS_RECEIPT),
        (decide(POLICY_V4, transaction_reference=None), Finding.INCONCLUSIVE),
        (
            decide(
                POLICY_V4,
                original_datetime_text="02/12/2026",
                transaction_date=date(2026, 2, 12),
            ),
            Finding.INCONCLUSIVE,
        ),
        (None, Finding.ANALYSIS_UNAVAILABLE),
    ]
    for receipt, finding in expected:
        assert decide_v5(receipt, provenance) is finding
    assert image_origin(provenance) not in (ImageOrigin.AI_GENERATED, ImageOrigin.AI_EDITED)


def test_unknown_and_unavailable_stay_distinct() -> None:
    assert image_origin(MISSING) is ImageOrigin.UNKNOWN
    assert image_origin(BROKEN) is ImageOrigin.CHECK_UNAVAILABLE
    for state in (States.UNTRUSTED_PROVENANCE, States.INVALID_PROVENANCE):
        assert image_origin(origin(state)) is ImageOrigin.UNKNOWN


def test_contract_has_no_room_for_scores_or_verification() -> None:
    good = combine(decide(POLICY_V4), MISSING)
    data = good.model_dump()
    changes: tuple[dict[str, Any], ...] = (
        {"finding": Finding.AI_GENERATED_IMAGE},
        {"classifier": "ENABLED"},
        {"score": 1.0},
        {"payment": {"status": "VERIFIED"}},
        {"receipt": None},
        {"receipt_failure": ProcessingErrorCode.PROVIDER_TIMEOUT},
        {"policy": "G5.10-v4"},
    )
    for change in changes:
        with pytest.raises(ValidationError):
            CombinedAssessment.model_validate(data | change)
    names = {*Finding, *ImageOrigin, *Recognition}
    assert not [n for n in names if re.search(r"AUTHENTIC|PAYMENT|GENUINE|REAL|FRAUD", n)]
    assert good.recognition is Recognition.RECOGNIZED
    assert good.extraction is not None
    assert good.visual is not None
    assert good.visual.policy == "G5.10-v4"


def test_history_is_untouched() -> None:
    assert POLICIES == ("G4.0-v1", "G5.4-v2", "G5.6-v3", "G5.10-v4")
    for name in (
        "app/bot/demo.py",
        "app/bot/kbzpay.py",
        "app/bot/generated.py",
        "app/bot/trial.py",
        "app/telegram_demo.py",
        "app/telegram_generated.py",
        "app/telegram_kbzpay.py",
        "app/services/assessment.py",
    ):
        assert not re.search(r"combined|provenance_demo|G5\.12", (ROOT / name).read_text()), name


# --- Service -----------------------------------------------------------------------------


class Provider:
    def __init__(self, claims: ProviderAnalysis | None, order: list[str] | None = None) -> None:
        self.claims = claims
        self.order = order if order is not None else []
        self.documents: list[ReceiptDocument] = []

    async def analyze(self, document: ReceiptDocument) -> ProviderAnalysis:
        self.order.append("provider")
        self.documents.append(document)
        if self.claims is None:
            raise ProcessingError(ProcessingErrorCode.PROVIDER_UNAVAILABLE)
        return self.claims


class Fixed:
    def __init__(self, evidence: ProvenanceEvidence | None, order: list[str] | None = None) -> None:
        self.evidence = evidence
        self.order = order if order is not None else []
        self.seen: list[bytes] = []

    def inspect(self, image: bytes, fmt: DocumentFormat) -> ProvenanceEvidence:
        self.order.append("provenance")
        self.seen.append(image)
        if self.evidence is None:
            raise RuntimeError("private path /Users/someone")
        return self.evidence


def assess(provider: Provider, inspector: Any, data: bytes) -> CombinedAssessment:
    service = CombinedAssessmentService(provider, AppSettings(_env_file=None), inspector)
    return asyncio.run(service.assess(ReceiptUpload(data, "receipt.png", "image/png")))


def test_original_bytes_are_checked_first() -> None:
    order: list[str] = []
    data = png()
    provider, inspector = Provider(analysis(), order), Fixed(GENERATED, order)
    result = assess(provider, inspector, data)
    assert order == ["provenance", "provider"]
    assert inspector.seen == [data]
    assert result.original_sha256 == hashlib.sha256(data).hexdigest()
    # The provider gets the image document only, no provenance result.
    assert set(ReceiptDocument.model_fields) == {"document_id", "format", "content"}


def test_provider_failure_keeps_the_verified_finding() -> None:
    result = assess(Provider(None), Fixed(GENERATED), png())
    assert result.finding is Finding.AI_GENERATED_IMAGE
    assert result.recognition is Recognition.UNAVAILABLE
    assert result.receipt_failure is ProcessingErrorCode.PROVIDER_UNAVAILABLE
    text = render_combined(result)
    assert text.startswith("<b>🔴 AI-generated image detected</b>")
    assert "The receipt could not be read" in text
    assert "The receipt review did not complete" in text


def test_inspector_crash_is_visible_and_sanitized() -> None:
    result = assess(Provider(analysis()), Fixed(None), png())
    assert result.origin is ImageOrigin.CHECK_UNAVAILABLE
    assert result.provenance.failure is LocalFailure.RUNTIME_ERROR
    assert "/Users" not in result.model_dump_json()
    assert "Provenance check unavailable" in render_combined(result)


def test_refused_files_keep_their_own_explanation() -> None:
    truncated = png()[:200]
    with pytest.raises(ProcessingError, match="Document is invalid"):
        assess(Provider(analysis()), Fixed(MISSING), truncated)
    # A verified finding is never dropped, even when the later review refuses the file.
    kept = assess(Provider(analysis()), Fixed(GENERATED), truncated)
    assert kept.finding is Finding.AI_GENERATED_IMAGE


def test_evidence_is_bound_to_its_bytes() -> None:
    service = CombinedAssessmentService(
        Provider(analysis()), AppSettings(_env_file=None), Fixed(GENERATED)
    )

    async def swap() -> None:
        checked = await service.inspect_origin(ReceiptUpload(png(1)))
        await service.complete(ReceiptUpload(png(2)), checked)

    with pytest.raises(ProcessingError, match="Internal processing"):
        asyncio.run(swap())


@pytest.mark.parametrize(
    ("signer", "finding"),
    [(SIGNER, Finding.AI_GENERATED_IMAGE), ("Someone Else", Finding.NO_VISIBLE_IRREGULARITIES)],
)
def test_real_verification_drives_the_policy(tmp_path: Path, signer: str, finding: Finding) -> None:
    trusted = Authority(SIGNER)
    author = trusted if signer == SIGNER else Authority(signer)
    source = sharp()
    signed = author.sign(source, "c2pa.created", "trainedAlgorithmicMedia")
    inspector = C2PAInspector(artifact(tmp_path / "anchors", trusted.root))
    result = assess(Provider(analysis()), inspector, signed)
    assert result.finding is finding
    assert (SIGNER in render_combined(result)) is (signer == SIGNER)


def test_verification_process_never_loads_the_classifier() -> None:
    code = (
        "import sys; from app.origin import worker\n"
        "import io; from PIL import Image\n"
        "s = io.BytesIO(); Image.new('RGB', (50, 50)).save(s, 'PNG')\n"
        f"print(worker.verify(s.getvalue(), 'PNG', {Authority(SIGNER).root!r}))\n"
        "print('onnxruntime' in sys.modules, 'numpy' in sys.modules)"
    )
    command = [str(process.SANDBOX), "-p", process.PROFILE, sys.executable, "-I", "-c", code]
    status, output = process._execute(command, b"", 20)
    if status == process._SANDBOX_REFUSED:  # Suite already runs inside a network sandbox.
        status, output = process._execute(command[3:], b"", 20)
    assert status == 0
    assert output.decode().splitlines() == ["{'present': False}", "False False"]


def test_telemetry_is_off_before_the_runtime_is_imported() -> None:
    assert process.ENVIRONMENT["ORT_DISABLE_TELEMETRY"] == "1"
    text = (ROOT / "app/origin/worker.py").read_text()
    assert text.index('os.environ["ORT_DISABLE_TELEMETRY"] = "1"') < text.index(
        "import onnxruntime"
    )
    assert text.count("import onnxruntime") == 1


# --- Report ------------------------------------------------------------------------------


def reports() -> list[tuple[CombinedAssessment, str]]:
    receipts = [decide(POLICY_V4), decide(POLICY_V4, EDIT), None]
    cases = [combine(r, p) for r in receipts for p in (GENERATED, EDITED, *UNVERIFIED)]
    return [(case, render_combined(case)) for case in cases]


def test_every_report_is_english_and_careful() -> None:
    for case, text in reports():
        check_interface(text)
        assert "Payment remains unverified" in text
        assert "🟢" not in text
        assert not re.search(r"fraud|fake|criminal|score|threshold|Detectra|\d ?%", text, re.I)
        assert "<b>Recommended action</b>" in text
        verified = case.origin in (ImageOrigin.AI_GENERATED, ImageOrigin.AI_EDITED)
        assert ("not about whether a payment was made" in text) is verified
        assert ("AI-generated image detected" in text) is (case.origin is ImageOrigin.AI_GENERATED)
        assert ("Image origin: Unknown" in text) is (case.origin is ImageOrigin.UNKNOWN)
        assert ("Provenance check unavailable" in text) is (
            case.origin is ImageOrigin.CHECK_UNAVAILABLE
        )


def test_generated_report_sections() -> None:
    text = render_combined(combine(decide(POLICY_V4), GENERATED))
    assert text.startswith("<b>🔴 AI-generated image detected</b>\nVerified content provenance\n\n")
    assert "• Verified AI-generation provenance.\n" in text
    assert f"• Credential signer: <code>{SIGNER}</code>" in text
    assert "• Limited visual check: no visible irregularities" in text
    assert "Do not rely on this image as proof of payment." in text


def test_signer_is_escaped_and_long_values_fit() -> None:
    hostile = origin(States.VERIFIED_AI_ORIGIN, AIScope.FULLY_GENERATED, "<b>&x" + "y" * 100)
    receipt = decide(POLICY_V4, EDIT, provider_name="&" * 128, transaction_reference="<" * 64)
    text = render_combined(combine(receipt, hostile))
    check_interface(text)
    assert "&lt;b&gt;&amp;x" in text


# --- Restricted session ------------------------------------------------------------------


def sharp() -> bytes:
    """Text-like image that passes the local quality screen."""
    return encode(text_image().convert("RGB"))


class Demo:
    """A private root with throwaway approvals. No project evaluation file is used."""

    def __init__(self, root: Path) -> None:
        authority = Authority(SIGNER)
        self.root = root
        self.png = authority.sign(sharp(), "c2pa.created", "trainedAlgorithmicMedia")
        self.stripped = without_provenance(self.png)
        with BytesIO() as stream:
            Image.open(BytesIO(sharp())).save(stream, "JPEG")
            self.jpeg = stream.getvalue()
        digests = [hashlib.sha256(d).hexdigest() for d in (self.png, self.stripped, self.jpeg)]
        pin = PNGPin(len(self.png), digests[0], digests[1])
        self.records = DemoRecords(root, png=pin)
        for name, data in (
            (f"g5.10-input/{NAME}", self.png),
            (f"g5.9-input/{JPEG_NAME}", self.jpeg),
        ):
            self.write(name, data)
        self.write("g5.10-generated/reserved.json", _serialize(pin.record()))
        Records(root).confirm(digests[2], owner_confirmed_privacy_and_eligibility=True)
        self.inspector = C2PAInspector(artifact(root / "anchors", authority.root))

    def write(self, name: str, data: bytes) -> None:
        path = self.root / name
        path.parent.mkdir(mode=0o700, exist_ok=True)
        path.write_bytes(data)
        path.chmod(0o600)

    def saved(self, name: str) -> dict[str, Any]:
        data: dict[str, Any] = json.loads((self.records.folder / name).read_bytes())
        return data

    def png_doc(self, **changes: object) -> dict[str, object]:
        file = {**FILE, "file_name": NAME, "file_size": len(self.png), "mime_type": MIME}
        return attachment(1, document={**file, **changes})

    def jpeg_doc(self, user: int = 1, **changes: object) -> dict[str, object]:
        file = {**FILE, "file_name": JPEG_NAME, "file_size": len(self.jpeg)}
        return attachment(user, document={**file, "mime_type": JPEG_MIME, **changes})


class Downloads(Files):
    def __init__(self, *files: bytes) -> None:
        super().__init__(b"")
        self.queue = list(files)

    async def respond(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            self.payload = Stream(self.queue.pop(0))
        return await super().respond(request)


@pytest.fixture
def demo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Demo:
    environment = {
        "TELEGRAM_BOT_TOKEN": TOKEN.get_secret_value(),
        "ALLOWED_TELEGRAM_USER_IDS": "[1]",
        "GEMINI_API_KEY": KEY,
    }
    monkeypatch.setattr(os, "environ", environment)
    return Demo(tmp_path)


class Run:
    def __init__(self, demo: Demo, files: list[bytes], *items: dict[str, object]) -> None:
        self.demo = demo
        self.api, self.poll = API(), Poll(*items)
        self.adapters = iter([self.api, self.poll])
        self.files = Downloads(*files)
        self.gemini = Script()

    def run(self, seconds: float = 600) -> int:
        return asyncio.run(
            asyncio.wait_for(
                runner._session(
                    lambda: next(self.adapters).adapter(),
                    lambda: self.files,
                    self.gemini,
                    self.demo.records,
                    seconds=seconds,
                    inspector=self.demo.inspector,
                ),
                15,
            )
        )

    @property
    def sent(self) -> list[httpx2.Request]:
        return [request for client in self.gemini.clients for request in client.requests]


def image_in(request: httpx2.Request) -> bytes:
    body = json.loads(request.content)
    return base64.urlsafe_b64decode(body["contents"][0]["parts"][0]["inlineData"]["data"])


def good() -> httpx2.Response:
    return httpx2.Response(200, json=envelope(json.dumps(CLAIMS)))


def test_two_checks_with_separate_records(demo: Demo) -> None:
    items = [message("/start"), demo.png_doc(), demo.png_doc(), demo.jpeg_doc(2), demo.jpeg_doc()]
    session = Run(demo, [demo.png, demo.jpeg], *items)
    session.gemini.responses = {0: good, 1: good}
    assert session.run() == 2
    help_text, _, first, again, _, second = session.api.texts
    assert "two approved images" in help_text
    assert first.startswith("<b>🔴 AI-generated image detected</b>")
    assert "1/2 checks used" in first
    assert "already used its check" in again
    assert "Image origin: Unknown" in second
    assert "2/2 checks used" in second
    for text in (first, second):
        check_interface(text)
    # Outbound data: no credential, file name or provenance result.
    assert [image_in(r) for r in session.sent] == [demo.stripped, demo.jpeg]
    for request in session.sent:
        body = json.loads(request.content)
        assert b"caBX" not in image_in(request)
        del body["contents"][0]["parts"][0]["inlineData"]["data"]  # Random base64 text.
        words = r"c2pa|provenance|credential|ai-generated|kbzpay|Test Signer"
        assert not re.search(words, json.dumps(body), re.I)
    states = [
        demo.saved(f"{key}.provenance.json")["provenance"]["state"]
        for key in ("generated-png", "kbzpay-jpeg")
    ]
    assert states == ["VERIFIED_AI_ORIGIN", "NO_PROVENANCE"]
    review = demo.saved("generated-png.review.json")
    assert (review["finding"], review["policy"]) == ("AI_GENERATED_IMAGE", "G5.12-v5")
    assert review["dispatch_count"] == 1
    # The real receipt keeps labels only, never its values.
    private = (demo.records.folder / "kbzpay-jpeg.review.json").read_text()
    assert str(CLAIMS["transaction"]["transaction_reference"]) not in private
    # Spent for good, before any credential is read.
    with patch.object(runner, "restricted_settings") as settings, pytest.raises(runner.SpentError):
        Run(demo, []).run()
    settings.assert_not_called()


def test_gemini_failure_keeps_provenance_and_the_second_check(demo: Demo) -> None:
    session = Run(demo, [demo.png, demo.jpeg], demo.png_doc(), demo.jpeg_doc())
    session.gemini.responses = {0: lambda: httpx2.Response(503), 1: good}
    assert session.run() == 2
    first = session.api.texts[1]
    assert first.startswith("<b>🔴 AI-generated image detected</b>")
    assert "The receipt review did not complete" in first
    review = demo.saved("generated-png.review.json")
    assert (review["error"], review["finding"]) == ("PROVIDER_UNAVAILABLE", "AI_GENERATED_IMAGE")
    assert demo.saved("generated-png.provenance.json")["provenance"]["state"] == (
        "VERIFIED_AI_ORIGIN"
    )
    assert len(session.sent) == 2


def test_local_fault_replies_then_stops(demo: Demo) -> None:
    session = Run(demo, [demo.png, demo.jpeg], demo.png_doc(), demo.jpeg_doc())
    session.gemini.responses = {0: lambda: httpx2.Response(400)}
    with pytest.raises(ProcessingError):
        session.run()
    assert session.api.texts[-1].startswith("<b>🔴 AI-generated image detected</b>")
    assert len(session.sent) == 1
    assert demo.records.spent() == {"generated-png"}


def test_provenance_is_saved_before_an_interruption(demo: Demo) -> None:
    session = Run(demo, [demo.png], demo.png_doc())
    target = "app.services.combined.ReceiptAssessmentService.assess"
    with patch(target, side_effect=asyncio.CancelledError), pytest.raises(asyncio.CancelledError):
        session.run()
    assert demo.saved("generated-png.provenance.json")["original_sha256"] == (
        hashlib.sha256(demo.png).hexdigest()
    )
    assert demo.saved("generated-png.review.json")["failure"] == "CANCELLED"
    # A new session may use the other image only.
    later = Run(demo, [demo.jpeg], demo.png_doc(), demo.jpeg_doc())
    later.gemini.responses = {0: good}
    assert later.run() == 1
    assert "already used its check" in later.api.texts[0]


def test_only_approved_documents(demo: Demo, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(provenance_demo, "MIN_SECONDS", 0)
    items = [
        demo.png_doc(file_name="other.png"),
        demo.png_doc(file_name=JPEG_NAME),
        demo.png_doc(mime_type="application/octet-stream"),
        demo.jpeg_doc(file_size=len(demo.jpeg) + 1),
        {**demo.jpeg_doc(), "caption": "x"},
        attachment(photo=[{**FILE, "width": 3, "height": 3}]),
        demo.jpeg_doc(),  # Right labels, wrong bytes.
    ]
    session = Run(demo, [demo.jpeg[:-1] + b"x"], *items)
    with pytest.raises(TimeoutError):
        session.run(2)
    assert session.api.texts == [provenance_demo.REJECTED] * len(items)
    assert not session.sent
    assert not demo.records.folder.exists()


def test_late_upload_does_not_spend(demo: Demo) -> None:
    session = Run(demo, [demo.png], demo.png_doc())
    with pytest.raises(TimeoutError):
        session.run(1.5)
    assert session.api.texts == [provenance_demo.LATE]
    assert not demo.records.folder.exists()


def _withdraw(demo: Demo) -> None:
    demo.write("g5.9-kbzpay/privacy-withdrawn", b"x")


@pytest.mark.parametrize(
    "damage",
    [
        lambda d: d.write(f"g5.10-input/{NAME}", d.png[:-1] + b"x"),
        lambda d: d.write(f"g5.9-input/{JPEG_NAME}", d.jpeg[:-1] + b"x"),
        lambda d: d.write("g5.10-generated/reserved.json", b"{}\n"),
        lambda d: d.write("g5.9-kbzpay/pin.json", b"{}\n"),
        lambda d: (d.root / "anchors").unlink(),
        lambda d: (d.root / f"g5.10-input/{NAME}").unlink(),
        _withdraw,
    ],
)
def test_blocked_before_credentials(demo: Demo, damage: Callable[[Demo], object]) -> None:
    damage(demo)
    with (
        patch.object(runner, "restricted_settings") as settings,
        pytest.raises((OSError, ValueError, ProcessingError, PrivacyHoldError)),
    ):
        Run(demo, []).run()
    settings.assert_not_called()
    assert not demo.records.folder.exists()


def test_provider_boundary(demo: Demo) -> None:
    png_sample, jpeg_sample = demo.records.samples()
    demo.records.reserve_sample(png_sample)
    calls: list[str] = []

    def factory(sample: Any) -> Any:
        calls.append(sample.key)
        raise AssertionError

    def attempt(fmt: DocumentFormat, data: bytes, deadline: float = 1e15) -> None:
        guard = provenance_demo.ApprovedOnce(factory, demo.records, deadline)
        with pytest.raises((ProcessingError, OSError)):
            asyncio.run(guard.analyze(ReceiptDocument(format=fmt, content=data)))

    attempt(DocumentFormat.PNG, demo.png[:-1])
    attempt(DocumentFormat.PNG, demo.stripped)
    attempt(DocumentFormat.JPEG, demo.png)
    attempt(DocumentFormat.PNG, demo.png, deadline=0.0)
    attempt(DocumentFormat.JPEG, demo.jpeg)  # Not reserved.
    assert calls == []
    with pytest.raises(FileExistsError):
        demo.records.reserve_sample(png_sample)
    assert demo.records.spent() == {png_sample.key}
    assert jpeg_sample.max_image_bytes < png_sample.max_image_bytes


def test_single_operator_and_exact_flag(demo: Demo, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(os.environ, "ALLOWED_TELEGRAM_USER_IDS", "[1,2]")
    with pytest.raises(ValueError, match=r"^$"):
        Run(demo, []).run()
    with patch.object(runner, "_session") as session:
        for args in (
            [],
            ["--reset"],
            [runner._AUTHORIZE, "--check"],
            [runner._AUTHORIZE, runner._AUTHORIZE_2],
        ):
            assert runner.main(args) == 2
        session.assert_not_called()
    assert runner._SECONDS == 600


def test_check_is_read_only(demo: Demo, capsys: pytest.CaptureFixture[str]) -> None:
    with (
        patch.object(runner, "ROOT", demo.root),
        patch.object(runner, "DemoRecords", lambda _root: demo.records),
        patch.object(runner, "C2PAInspector", lambda: demo.inspector),
        patch.object(runner, "restricted_settings", side_effect=AssertionError),
    ):
        before = sorted(p.as_posix() for p in demo.root.rglob("*"))
        assert runner.main(["--check"]) == 0
        assert sorted(p.as_posix() for p in demo.root.rglob("*")) == before
        for sample in demo.records.samples():
            demo.records.reserve_sample(sample)
        assert runner.main(["--check"]) == 1
    output = capsys.readouterr().out
    assert "READY OFFLINE | G5.12-DEMO-1" in output
    assert "provenance VERIFIED_AI_ORIGIN | unused" in output
    assert "already spent" in output


def test_second_demo_has_its_own_ledger(demo: Demo) -> None:
    first = demo.records
    second = Demo2Records(demo.root, png=first.png)
    demo.records = second
    first.reserve_sample(first.samples()[0])
    # DEMO-1 must be complete before any credential is read.
    with patch.object(runner, "restricted_settings") as settings, pytest.raises(FileNotFoundError):
        Run(demo, []).run()
    settings.assert_not_called()
    first.reserve_sample(first.samples()[1])
    before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in first.folder.iterdir()}
    session = Run(demo, [demo.png, demo.jpeg], demo.png_doc(), demo.png_doc(), demo.jpeg_doc())
    session.gemini.responses = {0: good, 1: good}
    assert session.run() == 2
    assert "already used its check" in session.api.texts[2]
    assert second.folder.name == "g5.12-demo-2"
    assert len(list(second.folder.iterdir())) == 6
    for name in ("reserved", "provenance", "review"):
        assert demo.saved(f"kbzpay-jpeg.{name}.json")["run"] == "G5.12-DEMO-2"
    after = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in first.folder.iterdir()}
    assert after == before
    with pytest.raises(runner.SpentError):
        Run(demo, []).run()


def test_each_flag_selects_its_own_session() -> None:
    chosen: list[str] = []

    async def session(*args: Any) -> int:
        chosen.append(args[3].run)
        return 0

    with patch.object(runner, "_session", session):
        assert runner.main(["--authorize-g5-12-demo-1"]) == 0
        assert runner.main(["--authorize-g5-12-demo-2"]) == 0
    assert chosen == ["G5.12-DEMO-1", "G5.12-DEMO-2"]


# --- Evaluation and previews ---------------------------------------------------------------


def test_simulated_previews_are_labelled_and_match_policy() -> None:
    outcomes = g512_evaluate.simulated_outcomes()
    assert {o.origin_source for o in outcomes} == {g512_evaluate.SIMULATED}
    assert {o.receipt_source for o in outcomes} == {g512_evaluate.MOCKED, g512_evaluate.FAILED}
    for outcome in outcomes:
        check_interface(render_combined(outcome.result))


APPROVED_FILES = [
    ROOT / "evaluations/g5.10-input" / NAME,
    ROOT / "evaluations/g5.9-input" / JPEG_NAME,
    ROOT / "evaluations/g5.10-generated/diagnostics.json",
    ROOT / "models/c2pa-trust-list",
]


@pytest.mark.skipif(
    not all(path.exists() for path in APPROVED_FILES), reason="private approved inputs absent"
)
def test_saved_previews_match_real_provenance() -> None:
    saved = (ROOT / "docs/previews/G5.12-telegram-previews.md").read_text()
    assert saved == g512_evaluate.markdown()
    generated, failed, redacted, unchecked = g512_evaluate.real_outcomes()
    assert generated.result.finding is failed.result.finding is Finding.AI_GENERATED_IMAGE
    assert redacted.result.origin is ImageOrigin.UNKNOWN
    assert unchecked.result.origin is ImageOrigin.CHECK_UNAVAILABLE
    assert generated.result.receipt is not None
    assert generated.result.receipt.status is AssessmentStatus.NO_OBVIOUS_ANOMALIES
    assert redacted.result.receipt is not None
    assert redacted.result.receipt.reason is DecisionReason.REQUIRED_FIELDS_MISSING
