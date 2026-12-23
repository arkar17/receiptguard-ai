"""Isolated child: one image on stdin, one small JSON object on the original stdout.

It receives the format and a pinned artifact, never a file name, label or expected
answer. Native libraries are imported only here, after the network check.
"""

import json
import math
import os
import resource
import socket
import sys
import time
from contextlib import closing
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PIL import Image

from app.config import IMAGE_PIXEL_LIMIT, IMAGE_SIDE_LIMIT
from app.origin.artifacts import LocalCheckError, read_verified
from app.schemas.origin import LocalFailure

if TYPE_CHECKING:
    import numpy as np

MAX_INPUT = 20 * 1024 * 1024
MAX_MANIFEST = 4 * 1024 * 1024
CPU_SECONDS = 60

# Publisher preprocessing: shortest edge 440, bilinear, center crop 384, ImageNet values.
RESIZE = 440
CROP = 384
MEAN = (0.485, 0.456, 0.406)
STD = (0.229, 0.224, 0.225)
MAX_ASPECT = 10
THREADS = 4

# Extended key usage "C2PA claim signing". Other certificate purposes are not accepted.
CLAIM_SIGNING = "1.3.6.1.4.1.62558.2.1"
_SOURCE_TYPES = "cv.iptc.org/newscodes/digitalsourcetype/"
MAX_ITEMS = 256


def require_blocked_network() -> None:
    """A connection attempt must be refused by the operating system itself."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(1)
        try:
            probe.connect(("127.0.0.1", 9))
        except PermissionError:
            return
        except OSError:
            pass
    raise LocalCheckError(LocalFailure.ISOLATION_UNAVAILABLE)


def decode(data: bytes, fmt: str) -> Image.Image:
    try:
        with BytesIO(data) as stream, closing(Image.open(stream, formats=[fmt])) as image:
            width, height = image.size
            if (
                max(width, height) > IMAGE_SIDE_LIMIT
                or width * height > IMAGE_PIXEL_LIMIT
                or max(width, height) > MAX_ASPECT * min(width, height)
            ):
                raise LocalCheckError(LocalFailure.IMAGE_REJECTED)
            return image.convert("RGB")
    except LocalCheckError:
        raise
    except Exception:
        raise LocalCheckError(LocalFailure.IMAGE_REJECTED) from None


def preprocess(image: Image.Image) -> "np.ndarray[Any, Any]":
    import numpy as np

    scale = RESIZE / min(image.size)
    width, height = (max(CROP, round(side * scale)) for side in image.size)
    resized = image.resize((width, height), Image.Resampling.BILINEAR)
    left, top = (width - CROP) // 2, (height - CROP) // 2
    pixels = np.asarray(
        resized.crop((left, top, left + CROP, top + CROP)), dtype=np.float32
    ) / np.float32(255)
    normalized = (pixels - np.array(MEAN, np.float32)) / np.array(STD, np.float32)
    return normalized.transpose(2, 0, 1)[None]


def read_logit(outputs: list[Any]) -> float:
    """Accept exactly one finite logit. No sigmoid is applied here or in the graph."""
    if len(outputs) != 1 or getattr(outputs[0], "shape", None) != (1, 1):
        raise LocalCheckError(LocalFailure.INVALID_MODEL_OUTPUT)
    value = float(outputs[0][0, 0])
    if not math.isfinite(value):
        raise LocalCheckError(LocalFailure.INVALID_MODEL_OUTPUT)
    return value


def classify(data: bytes, fmt: str, model: bytes) -> dict[str, Any]:
    tensor = preprocess(decode(data, fmt))
    # The parent sets this too. The library reads it once, while it is being imported.
    os.environ["ORT_DISABLE_TELEMETRY"] = "1"
    try:
        import onnxruntime as ort  # type: ignore[import-untyped]
    except ImportError:
        raise LocalCheckError(LocalFailure.RUNTIME_MISSING) from None
    ort.disable_telemetry_events()
    ort.set_default_logger_severity(4)
    options = ort.SessionOptions()
    options.intra_op_num_threads = THREADS
    options.inter_op_num_threads = 1
    options.log_severity_level = 4
    started = time.perf_counter()
    session = ort.InferenceSession(model, options, providers=["CPUExecutionProvider"])
    loaded = time.perf_counter()
    inputs = session.get_inputs()
    if len(inputs) != 1 or list(inputs[0].shape) != [1, 3, CROP, CROP]:
        raise LocalCheckError(LocalFailure.INVALID_MODEL_OUTPUT)
    outputs = session.run(None, {inputs[0].name: tensor})
    finished = time.perf_counter()
    return {
        "logit": read_logit(outputs),
        "load_ms": round((loaded - started) * 1000, 1),
        "inference_ms": round((finished - loaded) * 1000, 1),
        "peak_memory_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20),
    }


def _codes(section: Any, key: str) -> list[str]:
    return [str(item["code"])[:80] for item in section.get(key) or []][:MAX_ITEMS]


def _sources(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    """Actions that carry an IPTC source type, with whether the signer attests them."""
    found: list[dict[str, Any]] = []
    legacy = manifest.get("claim_version", 1) == 1
    for assertion in manifest.get("assertions") or []:
        if str(assertion.get("label", "")).split("__")[0] not in (
            "c2pa.actions",
            "c2pa.actions.v2",
        ):
            continue
        for action in assertion["data"].get("actions") or []:
            uri = str(action.get("digitalSourceType") or "")
            _, separator, kind = uri.partition("://")
            if separator and kind.startswith(_SOURCE_TYPES):
                found.append(
                    {
                        "action": str(action.get("action"))[:80],
                        "source": kind.removeprefix(_SOURCE_TYPES)[:80],
                        # Version 2 claims separate signer-created from gathered assertions.
                        "attested": legacy or assertion.get("created") is True,
                    }
                )
    return found[:MAX_ITEMS]


def summarize(report: dict[str, Any]) -> dict[str, Any]:
    """Keep the verifier's own conclusions and drop everything else."""
    active = report["active_manifest"]
    manifest = report["manifests"][active]
    checks = report["validation_results"]["activeManifest"]
    others = [item for label, item in report["manifests"].items() if label != active]
    return {
        "present": True,
        "state": str(report["validation_state"])[:32],
        "success": _codes(checks, "success"),
        "failure_codes": _codes(checks, "failure"),
        "sources": _sources(manifest),
        "earlier_sources": [source for item in others for source in _sources(item)][:MAX_ITEMS],
        "signer": str((manifest.get("signature_info") or {}).get("issuer") or "")[:128],
    }


def verify(data: bytes, fmt: str, anchors: bytes) -> dict[str, Any]:
    try:
        import c2pa  # type: ignore[import-untyped]
    except ImportError:
        raise LocalCheckError(LocalFailure.RUNTIME_MISSING) from None
    settings = {
        "verify": {
            "verify_after_reading": True,
            "verify_trust": True,
            "verify_timestamp_trust": True,
            "ocsp_fetch": False,
            "remote_manifest_fetch": False,
        },
        "trust": {
            "verify_trust_list": True,
            "trust_anchors": anchors.decode(),
            "trust_config": CLAIM_SIGNING,
        },
    }
    try:
        with c2pa.Context.from_dict(settings) as context, BytesIO(data) as stream:
            reader = c2pa.Reader.try_create(f"image/{fmt.lower()}", stream, None, context)
            if reader is None:
                return {"present": False}
            with reader:
                text = reader.json()
    except c2pa.C2paError.RemoteManifest:
        raise LocalCheckError(LocalFailure.REMOTE_MANIFEST_NOT_FETCHED) from None
    if len(text) > MAX_MANIFEST:
        raise LocalCheckError(LocalFailure.OUTPUT_LIMIT)
    return summarize(json.loads(text))


TASKS = {"classify": classify, "verify": verify}


def main(arguments: list[str]) -> int:
    # Native code may print. Keep the result channel private and discard the rest.
    channel = os.dup(1)
    os.dup2(2, 1)
    try:
        task, fmt, path, size, digest = arguments
        resource.setrlimit(resource.RLIMIT_CPU, (CPU_SECONDS, CPU_SECONDS))
        require_blocked_network()
        artifact = read_verified(Path(path), int(size), digest)
        data = sys.stdin.buffer.read(MAX_INPUT + 1)
        if len(data) > MAX_INPUT:
            raise LocalCheckError(LocalFailure.IMAGE_REJECTED)
        result = TASKS[task](data, fmt, artifact)
    except LocalCheckError as error:
        result = {"failure": error.failure.value}
    except Exception:
        # Library messages can contain paths or image details.
        result = {"failure": LocalFailure.RUNTIME_ERROR.value}
    with os.fdopen(channel, "wb") as stream:
        stream.write(json.dumps(result).encode())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
