"""Experimental local AI-image classifier. Its score never reaches the assessment policy."""

import math
import time
from typing import Protocol

from pydantic import ValidationError

from app.origin.artifacts import DETECTRA, Artifact, LocalCheckError
from app.origin.process import run_worker
from app.schemas.common import Contract
from app.schemas.enums import DocumentFormat
from app.schemas.origin import ClassifierEvidence, ExperimentalSignal, LocalFailure, Score

TIMEOUT = 30.0

# The publisher calls an image AI at 0.65 after its own Platt scaling. This is the same
# rule on the raw logit. It was fitted on general web images, not on payment receipts.
_PLATT_A, _PLATT_B, _PUBLISHED = 1.121656, 0.506874, 0.65
PUBLISHER_THRESHOLD = round((math.log(_PUBLISHED / (1 - _PUBLISHED)) - _PLATT_B) / _PLATT_A, 4)

LIMITATIONS = (
    "Experimental model. Not validated or calibrated for payment receipts.",
    "The raw score is not a probability of fraud, authenticity or AI generation.",
    "Only a reduced centre crop is examined. Screenshots and edits can mislead it.",
    "Either result can be wrong. It does not affect the receipt assessment.",
)


class OriginClassifier(Protocol):
    def classify(self, image: bytes, fmt: DocumentFormat) -> ClassifierEvidence: ...


class _Reading(Contract):
    logit: Score
    load_ms: float
    inference_ms: float
    peak_memory_mb: int


class LocalOnnxClassifier:
    def __init__(
        self,
        model: Artifact = DETECTRA,
        threshold: float = PUBLISHER_THRESHOLD,
        timeout: float = TIMEOUT,
    ) -> None:
        self._model = model
        self._threshold = threshold
        self._timeout = timeout

    def classify(self, image: bytes, fmt: DocumentFormat) -> ClassifierEvidence:
        started = time.perf_counter()
        reading: _Reading | None = None
        failure: LocalFailure | None = None
        try:
            pinned = (self._model.path, self._model.size, self._model.digest)
            raw = run_worker("classify", image, fmt, pinned, self._timeout)
            reading = _Reading.model_validate(raw)
        except LocalCheckError as error:
            failure = error.failure
        except ValidationError:
            failure = LocalFailure.MALFORMED_OUTPUT
        signal = ExperimentalSignal.NOT_ASSESSED
        if reading:
            signal = (
                ExperimentalSignal.AT_OR_ABOVE_PUBLISHER_THRESHOLD
                if reading.logit >= self._threshold
                else ExperimentalSignal.BELOW_PUBLISHER_THRESHOLD
            )
        return ClassifierEvidence(
            model=self._model.name,
            revision=self._model.revision,
            available=reading is not None,
            raw_score=reading.logit if reading else None,
            publisher_threshold=self._threshold,
            signal=signal,
            failure=failure,
            inference_ms=reading.inference_ms if reading else None,
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
            limitations=LIMITATIONS,
        )
