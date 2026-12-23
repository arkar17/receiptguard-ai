"""Pinned local artifacts. The application verifies them and never downloads them."""

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from app.schemas.origin import LocalFailure

ROOT = Path(__file__).resolve().parents[2]
MODELS = ROOT / "models"


class LocalCheckError(Exception):
    """A sanitized failure code. Never carries library text or paths."""

    def __init__(self, failure: LocalFailure) -> None:
        super().__init__(failure.value)
        self.failure = failure


@dataclass(frozen=True, slots=True)
class Artifact:
    name: str
    revision: str
    size: int
    digest: str
    path: Path
    url: str

    def read(self) -> bytes:
        """Return the exact verified bytes, so callers never reopen the path."""
        return read_verified(self.path, self.size, self.digest)


def read_verified(path: Path, size: int, digest: str) -> bytes:
    try:
        with path.open("rb") as stream:
            data = stream.read(size + 1)
    except OSError:
        raise LocalCheckError(LocalFailure.ARTIFACT_MISSING) from None
    if len(data) != size or sha256(data).hexdigest() != digest:
        raise LocalCheckError(LocalFailure.ARTIFACT_MISMATCH)
    return data


_MODEL_REVISION = "2bbc31161daa46932e05ee6f96e7016ee817bbde"
_TRUST_REVISION = "66f63032dfa8c78d1fb9c8422ec38589ed673488"

DETECTRA = Artifact(
    name="TensorFold/detectra-v1 (Detectra v3, ViT-S/16 384, fp16 ONNX)",
    revision=_MODEL_REVISION,
    size=43_684_258,
    digest="1414b9aafaa01a644ed706224973f09b53a1388282104409862df9893b1b962b",
    path=MODELS / "detectra-v1" / _MODEL_REVISION / "model.onnx",
    url=f"https://huggingface.co/TensorFold/detectra-v1/resolve/{_MODEL_REVISION}/model.onnx",
)
TRUST_LIST = Artifact(
    name="C2PA Trust List",
    revision=_TRUST_REVISION,
    size=48995,
    digest="95df1be27ad4a45f498855baadd2050de1e3e0aa04ed2a23fc3ff79c60fa4ca3",
    path=MODELS / "c2pa-trust-list" / _TRUST_REVISION / "trust-list.pem",
    url=(
        "https://raw.githubusercontent.com/c2pa-org/conformance-public/"
        f"{_TRUST_REVISION}/trust-list/C2PA-TRUST-LIST.pem"
    ),
)
