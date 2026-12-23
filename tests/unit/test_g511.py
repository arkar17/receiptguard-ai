"""G5.11 local origin evidence: real signed credentials, a real tiny ONNX model, no network.

The tiny model only proves the adapter. It says nothing about detection performance.
"""

import base64
import io
import math
import re
import socket
import sys
import zlib
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import uuid4

import numpy as np
import pytest
from app.bot.origin_report import render_origin_report
from app.origin import process, worker
from app.origin.artifacts import DETECTRA, TRUST_LIST, Artifact, LocalCheckError, read_verified
from app.origin.classifier import PUBLISHER_THRESHOLD, LocalOnnxClassifier
from app.origin.evidence import collect
from app.origin.provenance import C2PAInspector, interpret
from app.schemas.enums import AssessmentStatus, DocumentFormat, LocalQuality
from app.schemas.origin import (
    AIScope,
    ClassifierEvidence,
    ExperimentalSignal,
    IndependentEvidence,
    LocalFailure,
    ProvenanceEvidence,
    ProvenanceState,
)
from app.services.assessment import POLICIES, POLICY_V4, _assess
from app.services.local_quality import QualityScreen
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID, ObjectIdentifier
from PIL import Image
from pydantic import ValidationError
from tools import g511_evaluate, origin_artifacts, origin_preview
from tools.telegram_preview import _IMAGE, _claims

from tests.unit.test_g581_english import check_interface

ROOT = Path(__file__).resolve().parents[2]
PNG = DocumentFormat.PNG
States = ProvenanceState
Failure = LocalFailure
IPTC = "http://cv.iptc.org/newscodes/digitalsourcetype/"

# ONNX graphs built with the onnx package: mean of the input tensor, NaN, and two outputs.
MEAN_MODEL = (
    "CAgSADqsAQo/CgxwaXhlbF92YWx1ZXMSAW0iClJlZHVjZU1lYW4qDwoEYXhlc0ABQAJAA6ABByoPCghrZWVwZGltcxgA"
    "oAECChYKAW0KAXMSBWxvZ2l0IgdSZXNoYXBlEgF0KgsIAhAHOgIBAUIBc1ooCgxwaXhlbF92YWx1ZXMSGAoWCAESEgoC"
    "CAEKAggDCgMIgAMKAwiAA2IXCgVsb2dpdBIOCgwIARIICgIIAQoCCAFCBAoAEBE="
)
NAN_MODEL = (
    "CAgSADrMAQo/CgxwaXhlbF92YWx1ZXMSAW0iClJlZHVjZU1lYW4qDwoEYXhlc0ABQAJAA6ABByoPCghrZWVwZGltcxgA"
    "oAECCg4KAW0KAW0SAXoiA1N1YgoOCgF6CgF6EgFxIgNEaXYKFgoBcQoBcxIFbG9naXQiB1Jlc2hhcGUSAXQqCwgCEAc6"
    "AgEBQgFzWigKDHBpeGVsX3ZhbHVlcxIYChYIARISCgIIAQoCCAMKAwiAAwoDCIADYhcKBWxvZ2l0Eg4KDAgBEggKAggB"
    "CgIIAUIECgAQEQ=="
)
TWO_MODEL = (
    "CAgSADrMAQo/CgxwaXhlbF92YWx1ZXMSAW0iClJlZHVjZU1lYW4qDwoEYXhlc0ABQAJAA6ABByoPCghrZWVwZGltcxgA"
    "oAECChIKAW0KAXMSAXEiB1Jlc2hhcGUKIgoBcQoBcRIFbG9naXQiBkNvbmNhdCoLCgRheGlzGAGgAQISAXQqCwgCEAc6"
    "AgEBQgFzWigKDHBpeGVsX3ZhbHVlcxIYChYIARISCgIIAQoCCAMKAwiAAwoDCIADYhcKBWxvZ2l0Eg4KDAgBEggKAggB"
    "CgIIAkIECgAQEQ=="
)


def png(color: int = 255, size: tuple[int, int] = (500, 700)) -> bytes:
    with io.BytesIO() as stream:
        Image.new("RGB", size, (color,) * 3).save(stream, "PNG")
        return stream.getvalue()


def artifact(path: Path, data: bytes) -> Artifact:
    path.write_bytes(data)
    return Artifact("test artifact", "0" * 40, len(data), sha256(data).hexdigest(), path, "")


# --- Real credentials, signed by a throwaway authority --------------------------------


class Authority:
    """Creates a root and one signer in memory. Keys are never written to disk."""

    def __init__(self, name: str) -> None:
        now = datetime.now(UTC)
        window = (now - timedelta(days=1), now + timedelta(days=30))
        root_key, leaf_key = (ec.generate_private_key(ec.SECP256R1()) for _ in range(2))
        root = x509.Name(
            [
                x509.NameAttribute(NameOID.ORGANIZATION_NAME, name),
                x509.NameAttribute(NameOID.COMMON_NAME, f"{name} Root"),
            ]
        )
        leaf = x509.Name(
            [
                x509.NameAttribute(NameOID.ORGANIZATION_NAME, name),
                x509.NameAttribute(NameOID.COMMON_NAME, f"{name} Signer"),
            ]
        )

        def usage(ca: bool) -> x509.KeyUsage:
            return x509.KeyUsage(not ca, False, False, False, False, ca, ca, False, False)

        def build(
            subject: x509.Name, key: ec.EllipticCurvePrivateKey, ca: bool
        ) -> x509.Certificate:
            builder = (
                x509.CertificateBuilder()
                .subject_name(subject)
                .issuer_name(root)
                .public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(window[0])
                .not_valid_after(window[1])
                .add_extension(x509.BasicConstraints(ca, None), critical=True)
                .add_extension(usage(ca), critical=True)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False)
                .add_extension(
                    x509.AuthorityKeyIdentifier.from_issuer_public_key(root_key.public_key()),
                    False,
                )
            )
            if not ca:
                purpose = x509.ExtendedKeyUsage([ObjectIdentifier(worker.CLAIM_SIGNING)])
                builder = builder.add_extension(purpose, critical=False)
            return builder.sign(root_key, hashes.SHA256())

        pem = serialization.Encoding.PEM
        self.root = build(root, root_key, True).public_bytes(pem)
        self.chain = (build(leaf, leaf_key, False).public_bytes(pem) + self.root).decode()
        self.key = leaf_key.private_bytes(
            pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        ).decode()

    def sign(self, image: bytes, action: str, source: str | None) -> bytes:
        import c2pa  # type: ignore[import-untyped]

        entry = {"action": action}
        if source:
            entry["digitalSourceType"] = IPTC + source
        actions = [entry]
        if action != "c2pa.created":
            created = {"action": "c2pa.created", "digitalSourceType": IPTC + "digitalCapture"}
            actions = [created, entry]
        manifest = {
            "claim_generator_info": [{"name": "receiptguard-test", "version": "1"}],
            "assertions": [
                {"label": "c2pa.actions.v2", "data": {"actions": actions}, "created": True}
            ],
        }
        info = c2pa.C2paSignerInfo(b"es256", self.chain.encode(), self.key.encode(), None)
        with (
            c2pa.Signer.from_info(info) as signer,
            c2pa.Builder(manifest) as builder,
            io.BytesIO(image) as source_stream,
            io.BytesIO() as signed,
        ):
            builder.sign(signer, "image/png", source_stream, signed)
            return signed.getvalue()


@pytest.fixture(scope="module")
def trusted() -> Authority:
    return Authority("Reviewed Test Signer")


@pytest.fixture
def inspector(trusted: Authority, tmp_path: Path) -> C2PAInspector:
    return C2PAInspector(artifact(tmp_path / "anchors", trusted.root))


@pytest.mark.parametrize(
    ("action", "source", "state", "scope"),
    [
        (
            "c2pa.created",
            "trainedAlgorithmicMedia",
            States.VERIFIED_AI_ORIGIN,
            AIScope.FULLY_GENERATED,
        ),
        (
            "c2pa.edited",
            "compositeWithTrainedAlgorithmicMedia",
            States.VERIFIED_AI_ORIGIN,
            AIScope.AI_EDITED,
        ),
        ("c2pa.created", "digitalCapture", States.VERIFIED_PROVENANCE_OTHER, None),
        # Procedural, non-trained media is not an AI statement.
        ("c2pa.created", "algorithmicMedia", States.VERIFIED_PROVENANCE_OTHER, None),
    ],
)
def test_trusted_credentials(
    trusted: Authority,
    inspector: C2PAInspector,
    action: str,
    source: str,
    state: ProvenanceState,
    scope: AIScope | None,
) -> None:
    found = inspector.inspect(trusted.sign(png(), action, source), PNG)
    assert (found.state, found.scope, found.failure) == (state, scope, None)
    assert found.signer == "Reviewed Test Signer"


def test_untrusted_signer_is_not_ai_evidence(inspector: C2PAInspector) -> None:
    signed = Authority("Unknown Signer").sign(png(), "c2pa.created", "trainedAlgorithmicMedia")
    found = inspector.inspect(signed, PNG)
    assert (found.state, found.scope, found.signer) == (States.UNTRUSTED_PROVENANCE, None, None)


def test_changed_pixels_break_the_binding(trusted: Authority, inspector: C2PAInspector) -> None:
    signed = trusted.sign(png(255), "c2pa.created", "trainedAlgorithmicMedia")
    chunk = signed.index(b"caBX") - 4
    end = chunk + 12 + int.from_bytes(signed[chunk : chunk + 4])
    other = png(10)
    moved = other[:33] + signed[chunk:end] + other[33:]
    found = inspector.inspect(moved, PNG)
    assert (found.state, found.scope) == (States.INVALID_PROVENANCE, None)


def test_changed_statement_breaks_the_signature(
    trusted: Authority, inspector: C2PAInspector
) -> None:
    signed = trusted.sign(png(), "c2pa.created", "digitalCapture")
    # Same length, so only the signed content changes.
    forged = signed.replace(
        b"digitalsourcetype/digitalCapture", b"digitalsourcetype/digitalCaptura"
    )
    assert forged != signed
    chunk = forged.index(b"caBX") - 4
    length = int.from_bytes(forged[chunk : chunk + 4])
    crc = zlib.crc32(forged[chunk + 4 : chunk + 8 + length]).to_bytes(4)
    forged = forged[: chunk + 8 + length] + crc + forged[chunk + 12 + length :]
    assert inspector.inspect(forged, PNG).state is States.INVALID_PROVENANCE


def test_missing_provenance_says_nothing(inspector: C2PAInspector) -> None:
    found = inspector.inspect(png(), PNG)
    assert found.state is States.NO_PROVENANCE
    assert "Absence proves nothing" in " ".join(found.limitations)


def test_unsigned_text_is_not_provenance(inspector: C2PAInspector) -> None:
    from PIL.PngImagePlugin import PngInfo

    info = PngInfo()
    info.add_text("Software", "trainedAlgorithmicMedia c2pa TEST ONLY image generator")
    with io.BytesIO() as stream:
        Image.new("RGB", (500, 500)).save(stream, "PNG", pnginfo=info)
        assert inspector.inspect(stream.getvalue(), PNG).state is States.NO_PROVENANCE


# --- Mapping of verifier output ---------------------------------------------------------


def facts(**changes: Any) -> dict[str, Any]:
    source = {"action": "c2pa.created", "source": "trainedAlgorithmicMedia", "attested": True}
    return {
        "present": True,
        "state": "Trusted",
        "success": [
            "signingCredential.trusted",
            "claimSignature.validated",
            "assertion.dataHash.match",
        ],
        "failure_codes": [],
        "sources": [source],
        "earlier_sources": [],
        "signer": "Example",
    } | changes


def test_statement_must_be_attested_by_the_signer() -> None:
    source = {"action": "c2pa.created", "source": "trainedAlgorithmicMedia", "attested": False}
    found = interpret(facts(sources=[source]), 1.0)
    assert found.state is States.VERIFIED_PROVENANCE_OTHER
    assert any("does not vouch" in line for line in found.limitations)
    earlier = interpret(facts(sources=[], earlier_sources=[source]), 1.0)
    assert earlier.state is States.VERIFIED_PROVENANCE_OTHER
    assert any("earlier version" in line for line in earlier.limitations)


@pytest.mark.parametrize("missing", [0, 1, 2])
def test_trusted_without_each_check_is_unavailable(missing: int) -> None:
    success = facts()["success"]
    del success[missing]
    with pytest.raises(LocalCheckError, match="INCONSISTENT_RESULT"):
        interpret(facts(success=success), 1.0)


@pytest.mark.parametrize(
    "raw",
    [{}, facts(present="yes"), facts(extra=1), facts(sources=[{"action": "x"}]), facts(success=5)],
)
def test_malformed_verifier_facts(raw: dict[str, Any]) -> None:
    with pytest.raises(LocalCheckError, match="MALFORMED_OUTPUT"):
        interpret(raw, 1.0)


def test_failure_code_outranks_a_trusted_state() -> None:
    found = interpret(facts(failure_codes=["assertion.dataHash.mismatch"]), 1.0)
    assert found.state is States.INVALID_PROVENANCE


# --- Unavailable paths -------------------------------------------------------------------


def test_missing_and_corrupted_artifacts(tmp_path: Path) -> None:
    good = artifact(tmp_path / "model", base64.b64decode(MEAN_MODEL))
    good.path.write_bytes(good.path.read_bytes()[:-1] + b"\x00")
    assert LocalOnnxClassifier(good).classify(png(), PNG).failure is Failure.ARTIFACT_MISMATCH
    assert C2PAInspector(good).inspect(png(), PNG).failure is Failure.ARTIFACT_MISMATCH
    good.path.unlink()
    result = LocalOnnxClassifier(good).classify(png(), PNG)
    assert (result.available, result.raw_score) == (False, None)
    assert result.failure is Failure.ARTIFACT_MISSING
    assert result.signal is ExperimentalSignal.NOT_ASSESSED
    found = C2PAInspector(good).inspect(png(), PNG)
    assert (found.state, found.failure) == (States.CHECK_UNAVAILABLE, Failure.ARTIFACT_MISSING)


def test_oversized_artifact_is_rejected(tmp_path: Path) -> None:
    good = artifact(tmp_path / "model", b"abc")
    good.path.write_bytes(b"abcd")
    with pytest.raises(LocalCheckError, match="ARTIFACT_MISMATCH"):
        read_verified(good.path, good.size, good.digest)


@pytest.mark.parametrize(("name", "task"), [("c2pa", "verify"), ("onnxruntime", "classify")])
def test_missing_library(monkeypatch: pytest.MonkeyPatch, name: str, task: str) -> None:
    monkeypatch.setitem(sys.modules, name, None)
    with pytest.raises(LocalCheckError, match="RUNTIME_MISSING"):
        worker.TASKS[task](png(), "PNG", b"")


def test_real_timeouts(tmp_path: Path) -> None:
    pin = artifact(tmp_path / "file", base64.b64decode(MEAN_MODEL))
    assert C2PAInspector(pin, timeout=0.001).inspect(png(), PNG).failure is Failure.TIMEOUT
    assert LocalOnnxClassifier(pin, timeout=0.001).classify(png(), PNG).failure is Failure.TIMEOUT


def test_child_limits() -> None:
    def run(code: str, timeout: float = 20) -> tuple[int, bytes]:
        return process._execute([sys.executable, "-I", "-c", code], b"x" * 200_000, timeout)

    with pytest.raises(LocalCheckError, match="OUTPUT_LIMIT"):
        run("while True: print('x' * 4096)")
    with pytest.raises(LocalCheckError, match="TIMEOUT"):
        run("import time; time.sleep(60)", 0.3)
    # A child that ignores its input or crashes cannot hang or raise a pipe error.
    assert run("import sys; sys.exit(3)") == (3, b"")
    status, output = run("import os; print(sorted(os.environ))")
    names = set(re.findall(r"'(\w+)'", output.decode())) - {"__CF_USER_TEXT_ENCODING"}
    assert (status, names) == (0, set(process.ENVIRONMENT))


@pytest.mark.parametrize(
    ("status", "output", "failure"),
    [
        (0, b"", Failure.MALFORMED_OUTPUT),
        (0, b"not json", Failure.MALFORMED_OUTPUT),
        (0, b"[1]", Failure.MALFORMED_OUTPUT),
        (0, b'{"failure": "private path /Users"}', Failure.MALFORMED_OUTPUT),
        (0, b'{"logit": NaN}', Failure.MALFORMED_OUTPUT),
        (0, b'{"logit": 1e999, "load_ms": 1.0, "inference_ms": 1.0, "peak_memory_mb": 1}', None),
        (0, b'{"logit": "1", "load_ms": 1.0, "inference_ms": 1.0, "peak_memory_mb": 1}', None),
        (1, b"{}", Failure.PROCESS_FAILED),
        (-9, b"", Failure.PROCESS_FAILED),
    ],
)
def test_bad_child_output(
    monkeypatch: pytest.MonkeyPatch, status: int, output: bytes, failure: LocalFailure | None
) -> None:
    monkeypatch.setattr(process, "_execute", lambda *_: (status, output))
    result = LocalOnnxClassifier().classify(png(), PNG)
    assert result.failure is (failure or Failure.MALFORMED_OUTPUT)
    assert result.raw_score is None
    found = C2PAInspector().inspect(png(), PNG)
    assert found.state is States.CHECK_UNAVAILABLE


def test_missing_sandbox_disables_the_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(process, "SANDBOX", Path("/nonexistent"))
    assert C2PAInspector().inspect(png(), PNG).failure is Failure.ISOLATION_UNAVAILABLE


@pytest.mark.parametrize(
    ("error", "blocked"), [(PermissionError, True), (ConnectionRefusedError, False), (None, False)]
)
def test_child_requires_a_blocked_network(
    monkeypatch: pytest.MonkeyPatch, error: type[OSError] | None, blocked: bool
) -> None:
    def connect(*_: object) -> None:
        if error:
            raise error

    monkeypatch.setattr(socket.socket, "connect", connect)
    if blocked:
        worker.require_blocked_network()
    else:
        with pytest.raises(LocalCheckError, match="ISOLATION_UNAVAILABLE"):
            worker.require_blocked_network()


def test_sandbox_profile_blocks_network_and_writes(tmp_path: Path) -> None:
    code = (
        "import socket\n"
        "from app.origin.worker import require_blocked_network\n"
        "require_blocked_network()\n"
        f"open({str(tmp_path / 'leak')!r}, 'w')"
    )
    command = [str(process.SANDBOX), "-p", process.PROFILE, sys.executable, "-I", "-c", code]
    status, _ = process._execute(command, b"", 20)
    assert status != 0
    assert not (tmp_path / "leak").exists()


# --- Classifier adapter -------------------------------------------------------------------


def test_preprocessing_matches_the_publisher() -> None:
    image = Image.new("RGB", (880, 1320), (255, 0, 0))
    image.paste((0, 0, 255), (0, 0, 880, 250))  # Outside the centre crop.
    tensor = worker.preprocess(image)
    assert (tensor.shape, tensor.dtype) == ((1, 3, 384, 384), np.float32)
    expected = [(1 - 0.485) / 0.229, (0 - 0.456) / 0.224, (0 - 0.406) / 0.225]
    for channel, value in enumerate(expected):
        assert np.allclose(tensor[0, channel], value, atol=1e-5)


def test_real_cpu_inference_through_the_isolated_child(tmp_path: Path) -> None:
    model = artifact(tmp_path / "model", base64.b64decode(MEAN_MODEL))
    result = LocalOnnxClassifier(model).classify(png(255), PNG)
    mean = sum((1 - m) / s for m, s in zip(worker.MEAN, worker.STD, strict=True)) / 3
    assert result.available
    assert result.raw_score == pytest.approx(mean, abs=1e-3)  # Raw output, no sigmoid.
    assert result.raw_score is not None
    assert result.raw_score > 1
    assert result.signal is ExperimentalSignal.AT_OR_ABOVE_PUBLISHER_THRESHOLD
    low = LocalOnnxClassifier(model).classify(png(0), PNG)
    assert low.signal is ExperimentalSignal.BELOW_PUBLISHER_THRESHOLD


@pytest.mark.parametrize("graph", [NAN_MODEL, TWO_MODEL])
def test_invalid_model_outputs(tmp_path: Path, graph: str) -> None:
    model = artifact(tmp_path / "model", base64.b64decode(graph))
    result = LocalOnnxClassifier(model).classify(png(), PNG)
    assert result.failure is Failure.INVALID_MODEL_OUTPUT


def test_runtime_failure_is_sanitized(tmp_path: Path) -> None:
    model = artifact(tmp_path / "private-name", b"not an onnx graph")
    result = LocalOnnxClassifier(model).classify(png(), PNG)
    assert result.failure is Failure.RUNTIME_ERROR
    assert "private-name" not in result.model_dump_json()


@pytest.mark.parametrize("data", [b"", b"not an image", png(size=(20, 2000))])
def test_rejected_images(tmp_path: Path, data: bytes) -> None:
    model = artifact(tmp_path / "model", base64.b64decode(MEAN_MODEL))
    assert LocalOnnxClassifier(model).classify(data, PNG).failure is Failure.IMAGE_REJECTED


def test_publisher_threshold_is_the_published_rule() -> None:
    calibrated = 1 / (1 + math.exp(-(1.121656 * PUBLISHER_THRESHOLD + 0.506874)))
    assert calibrated == pytest.approx(0.65, abs=1e-4)


@pytest.mark.skipif(not DETECTRA.path.is_file(), reason="pinned model not fetched")
def test_pinned_model_runs() -> None:
    result = LocalOnnxClassifier().classify(png(), PNG)
    assert result.available
    assert result.revision == DETECTRA.revision


# --- Contracts, privacy and separation -----------------------------------------------------


def classifier(score: float | None) -> ClassifierEvidence:
    return origin_preview._classifier(score)


def test_contracts_reject_contradictions() -> None:
    good = classifier(2.0).model_dump()
    for change in (
        {"signal": ExperimentalSignal.BELOW_PUBLISHER_THRESHOLD},
        {"available": False},
        {"raw_score": None},
        {"raw_score": math.nan},
        {"experimental": False},
    ):
        with pytest.raises(ValidationError):
            ClassifierEvidence.model_validate(good | change)
    base = origin_preview._provenance(States.NO_PROVENANCE).model_dump()
    contradictions: tuple[dict[str, Any], ...] = (
        {"scope": AIScope.FULLY_GENERATED},
        {"state": States.VERIFIED_AI_ORIGIN},
        {"signer": "Someone"},
        {"state": States.CHECK_UNAVAILABLE},
    )
    for contradiction in contradictions:
        with pytest.raises(ValidationError):
            ProvenanceEvidence.model_validate(base | contradiction)


def test_evidence_never_changes_the_assessment() -> None:
    screen = QualityScreen(LocalQuality.ADEQUATE, 60, 0)
    result = _assess(uuid4(), _IMAGE, _claims([]), POLICY_V4, screen)
    before = result.model_dump_json()
    for provenance in (
        origin_preview._provenance(States.VERIFIED_AI_ORIGIN, AIScope.FULLY_GENERATED),
        origin_preview._provenance(States.NO_PROVENANCE),
    ):
        for score in (9.0, -9.0, None):
            evidence = collect(result, classifier(score), provenance)
            assert evidence.visual.status is AssessmentStatus.NO_OBVIOUS_ANOMALIES
            assert evidence.payment.status == "NOT_PERFORMED"
    assert result.model_dump_json() == before
    assert set(IndependentEvidence.model_fields) == {
        "extraction",
        "visual",
        "classifier",
        "provenance",
        "payment",
    }


def test_classifier_and_provenance_stay_where_they_belong() -> None:
    """G5.12 connected provenance. The classifier is still used by no product path."""
    assert POLICIES == ("G4.0-v1", "G5.4-v2", "G5.6-v3", "G5.10-v4")
    research = {"app/schemas/origin.py", "app/bot/origin_report.py"}
    provenance = {
        "app/schemas/combined.py",
        "app/services/combined.py",
        "app/bot/combined_report.py",
        "app/bot/submission.py",
        "app/bot/provenance_demo.py",
        "app/provenance_demo_records.py",
        "app/telegram_provenance_demo.py",
    }
    for path in (ROOT / "app").rglob("*.py"):
        name = path.relative_to(ROOT).as_posix()
        if name in research or name.startswith("app/origin/"):
            continue
        text = path.read_text()
        assert not re.search(
            r"origin_report|onnx|origin\.classifier|OriginClassifier|ClassifierEvidence", text
        ), name
        if name not in provenance:
            assert not re.search(r"app\.origin|schemas\.(origin|combined)|c2pa\b", text), name


def test_application_never_downloads_or_unpickles() -> None:
    for path in (ROOT / "app/origin").glob("*.py"):
        text = path.read_text()
        assert not re.search(r"urllib|requests|httpx|pickle|torch|shell=True|from_pretrained", text)


def test_labels_and_names_never_reach_the_detector(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[tuple[list[str], bytes]] = []

    def record(command: list[str], data: bytes, _timeout: float) -> tuple[int, bytes]:
        calls.append((command, data))
        return 0, b"{}"

    monkeypatch.setattr(process, "_execute", record)
    data = png()
    path = tmp_path / "secret-sample-name.png"
    path.write_bytes(data)
    truth = g511_evaluate.Truth.GENERATED
    sample = g511_evaluate.Sample("secret-label", path, sha256(data).hexdigest(), PNG, truth)
    g511_evaluate.evaluate(sample, LocalOnnxClassifier(), C2PAInspector())
    assert len(calls) == 2
    for command, sent in calls:
        assert sent == data  # Original bytes, including any credential.
        assert not re.search(r"secret|generative|known", " ".join(command))
    with pytest.raises(SystemExit, match="approved hash"):
        g511_evaluate.evaluate(
            g511_evaluate.Sample("x", path, "0" * 64, PNG, truth),
            LocalOnnxClassifier(),
            C2PAInspector(),
        )


def test_evaluation_list_excludes_held_out_samples() -> None:
    names = [sample.label for sample in g511_evaluate.samples()]
    assert len(names) == 16
    assert not [name for name in names if re.match(r"f(03|06|08|10|12)", name)]
    assert not [s for s in g511_evaluate.samples() if "original" in s.path.name]


def test_outcomes_keep_misses_and_false_positives() -> None:
    truth, signal = g511_evaluate.Truth, ExperimentalSignal
    above, below = signal.AT_OR_ABOVE_PUBLISHER_THRESHOLD, signal.BELOW_PUBLISHER_THRESHOLD
    assert g511_evaluate.compare(truth.GENERATED, below) == "MISS"
    assert g511_evaluate.compare(truth.REAL_REDACTED, above) == "FALSE POSITIVE"
    assert g511_evaluate.compare(truth.MODIFIED, above) == "FALSE POSITIVE"
    assert g511_evaluate.compare(truth.GENERATED, signal.NOT_ASSESSED) == "unavailable"


def test_fetch_refuses_a_mismatch(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    pin = Artifact("test", "0" * 40, 3, "0" * 64, tmp_path / "a/file", "https://example.invalid/")
    monkeypatch.setattr("urllib.request.urlopen", lambda *_, **__: io.BytesIO(b"bad"))
    with pytest.raises(SystemExit, match="does not match"):
        origin_artifacts.fetch(pin)
    assert not pin.path.exists()
    assert (len(DETECTRA.revision), len(TRUST_LIST.revision)) == (40, 40)


# --- Report preview ------------------------------------------------------------------------


def test_preview_is_english_labelled_and_current() -> None:
    for _, text in origin_preview.previews():
        check_interface(text)
        assert "Payment remains unverified" in text
        assert "probability" not in text or "not a probability" in text
        assert not re.search(r"\d ?%|fraud detected|authentic", text)
    document = origin_preview.document()
    assert document.count(origin_preview.BANNER) == len(origin_preview.SCENARIOS) + 1
    saved = ROOT / "docs/previews/G5.11-origin-report-previews.md"
    assert saved.read_text() == document


def test_model_signal_alone_never_establishes_origin() -> None:
    high = origin_preview.evidence(origin_preview._provenance(States.NO_PROVENANCE), 9.0)
    text = render_origin_report(high)
    assert "Not established" in text
    assert "🤖" not in text


def test_receipt_values_are_escaped_and_hidden_from_repr() -> None:
    evidence = origin_preview.evidence(origin_preview._provenance(States.NO_PROVENANCE), 0.5)
    assert "0099001234" not in repr(evidence)
    signer = origin_preview._provenance(States.VERIFIED_PROVENANCE_OTHER, signer="<b>x</b>")
    text = render_origin_report(evidence.model_copy(update={"provenance": signer}))
    assert "&lt;b&gt;x&lt;/b&gt;" in text


def test_results_folder_and_models_are_ignored() -> None:
    rules = (ROOT / ".gitignore").read_text().splitlines()
    assert "/models/" in rules
    assert "evaluations/*" in rules
    assert g511_evaluate.OUTPUT.is_relative_to(ROOT / "evaluations")
