"""G5.11 offline evaluation on approved development inputs only. Real local inference.

    uv run --locked --offline python -m tools.g511_evaluate

Ground truth lives here and in the G5.1-R1 manifest. The detectors receive only the
original bytes and the file format. Private results go to a git-ignored folder.
"""

import json
import statistics
import sys
from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
from pathlib import Path
from typing import Any

from app.origin.classifier import LocalOnnxClassifier, OriginClassifier
from app.origin.provenance import C2PAInspector, ProvenanceInspector
from app.schemas.enums import DocumentFormat
from app.schemas.origin import ExperimentalSignal, ProvenanceState

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "evaluations/g5.11-origin/results.json"
MANIFEST = ROOT / "evaluations/g5.1-r1.json"


class Truth(StrEnum):
    GENERATED = "known generative-AI image"
    REAL_REDACTED = "owner-provided real receipt with privacy redactions"
    RENDERED = "programmatically rendered non-generative fixture"
    MODIFIED = "programmatically modified fixture"
    DEGRADED = "degraded image"
    NON_RECEIPT = "non-receipt"


_FIXTURE = {
    "clean": Truth.RENDERED,
    "modified": Truth.MODIFIED,
    "low_quality": Truth.DEGRADED,
    "non_receipt": Truth.NON_RECEIPT,
}


@dataclass(frozen=True, slots=True)
class Sample:
    label: str
    path: Path
    digest: str
    fmt: DocumentFormat
    truth: Truth


def samples() -> list[Sample]:
    """The approved list. Held-out records are dropped before any path is built."""
    inputs = ROOT / "evaluations"
    approved = [
        Sample(
            "g5.10-generated",
            inputs / "g5.10-input/ai-generated-01.png",
            "cdcb7883e55636c3adc1864782620b06b709a9c510b9e6159577246941a25a7e",
            DocumentFormat.PNG,
            Truth.GENERATED,
        ),
        Sample(
            "g5.9-kbzpay-redacted",
            inputs / "g5.9-input/kbzpay-redacted.jpeg",
            "f2759a55970265f4bfa6402b1d07d02b6b307d5768ac19a334a2b3fc5204902e",
            DocumentFormat.JPEG,
            Truth.REAL_REDACTED,
        ),
    ]
    records = json.loads(MANIFEST.read_text())["samples"]
    for record in records:
        if record["partition"] != "development":
            continue
        name = record["sample_id"]
        approved.append(
            Sample(
                name,
                inputs / "generated-g5.1-r1" / f"{name}.png",
                record["sha256"],
                DocumentFormat.PNG,
                _FIXTURE[record["category"]],
            )
        )
    return approved


def compare(truth: Truth, signal: ExperimentalSignal) -> str:
    """Describe one outcome. Never aggregated into an accuracy figure."""
    if signal is ExperimentalSignal.NOT_ASSESSED:
        return "unavailable"
    above = signal is ExperimentalSignal.AT_OR_ABOVE_PUBLISHER_THRESHOLD
    if truth is Truth.GENERATED:
        return "flagged" if above else "MISS"
    return "FALSE POSITIVE" if above else "not flagged"


def evaluate(
    sample: Sample, classifier: OriginClassifier, provenance: ProvenanceInspector
) -> dict[str, Any]:
    data = sample.path.read_bytes()
    if sha256(data).hexdigest() != sample.digest:
        raise SystemExit(f"REFUSED | {sample.label} does not match its approved hash")
    origin = provenance.inspect(data, sample.fmt)
    model = classifier.classify(data, sample.fmt)
    if sha256(sample.path.read_bytes()).hexdigest() != sample.digest:
        raise SystemExit(f"REFUSED | {sample.label} changed during evaluation")
    return {
        "sample": sample.label,
        "truth": sample.truth.value,
        "provenance": origin.model_dump(mode="json"),
        "classifier": model.model_dump(mode="json"),
        "outcome": compare(sample.truth, model.signal),
    }


def main() -> int:
    classifier, provenance = LocalOnnxClassifier(), C2PAInspector()
    results = [evaluate(sample, classifier, provenance) for sample in samples()]
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(results, indent=2) + "\n")
    print("EXPERIMENTAL | raw logit, not a probability | threshold not validated for receipts")
    for item in results:
        model, origin = item["classifier"], item["provenance"]
        score = "n/a" if model["raw_score"] is None else f"{model['raw_score']:+.3f}"
        note = model["failure"] or origin["failure"] or ""
        print(
            f"{item['sample']:<22}{origin['state']:<26}{score:>8}  {item['outcome']:<15}"
            f"{item['truth']} {note}".rstrip()
        )
    for name, key in (("classifier", "inference_ms"), ("classifier", "duration_ms")):
        values = [item[name][key] for item in results if item[name][key] is not None]
        if values:
            print(f"{key}: median {statistics.median(values):.0f}, max {max(values):.0f}")
    checks = [item["provenance"]["duration_ms"] for item in results]
    print(f"provenance ms: median {statistics.median(checks):.0f}, max {max(checks):.0f}")
    print("Descriptive only. These samples cannot establish an accuracy rate.")
    failed = any(
        item["classifier"]["failure"]
        or item["provenance"]["state"] == ProvenanceState.CHECK_UNAVAILABLE
        for item in results
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
