"""Content Credentials verification of the untouched original image bytes.

Cryptography is done by the official C2PA library in the isolated child. This
module only maps its conclusions to closed states. AI origin needs a trusted
signer, an intact content binding and a signed source-type statement.
"""

import json
import time
from typing import Annotated, Any, Protocol

from pydantic import Field, ValidationError

from app.origin.artifacts import TRUST_LIST, Artifact, LocalCheckError
from app.origin.process import run_worker
from app.schemas.common import Contract
from app.schemas.enums import DocumentFormat
from app.schemas.origin import AIScope, LocalFailure, ProvenanceEvidence, ProvenanceState

VERIFIER = "c2pa-python 0.39.2"
TIMEOUT = 20.0

_GENERATED = "trainedAlgorithmicMedia"
_COMPOSITE = "compositeWithTrainedAlgorithmicMedia"
_BINDINGS = frozenset({"assertion.dataHash.match", "assertion.boxesHash.match"})
_REQUIRED = frozenset({"signingCredential.trusted", "claimSignature.validated"})

_ALWAYS = "Provenance does not show whether a payment took place."
_LIMITS = {
    ProvenanceState.VERIFIED_AI_ORIGIN: "The signed statement is only as reliable as its signer.",
    ProvenanceState.VERIFIED_PROVENANCE_OTHER: (
        "The credential is valid but does not state AI origin. AI use is not ruled out."
    ),
    ProvenanceState.UNTRUSTED_PROVENANCE: (
        "The signer is not on the pinned trust list. Its statements are not used."
    ),
    ProvenanceState.INVALID_PROVENANCE: (
        "The credential does not match this file. This has ordinary causes and proves nothing."
    ),
    ProvenanceState.NO_PROVENANCE: (
        "Most images have no credential, and it is easily removed. Absence proves nothing."
    ),
    ProvenanceState.CHECK_UNAVAILABLE: "The provenance check did not complete.",
}
_EARLIER = "An earlier version of this image is described as AI-made. That was not verified."
_GATHERED = "An AI statement is present but the signer does not vouch for it."

_Code = Annotated[str, Field(max_length=80)]


class ProvenanceInspector(Protocol):
    def inspect(self, image: bytes, fmt: DocumentFormat) -> ProvenanceEvidence: ...


class _Source(Contract):
    action: _Code
    source: _Code
    attested: bool


class _Facts(Contract):
    present: bool
    state: str = Field(default="", max_length=32)
    success: tuple[_Code, ...] = Field(default=(), max_length=256)
    failure_codes: tuple[_Code, ...] = Field(default=(), max_length=256)
    sources: tuple[_Source, ...] = Field(default=(), max_length=256)
    earlier_sources: tuple[_Source, ...] = Field(default=(), max_length=256)
    signer: str = Field(default="", max_length=128)


def _scope(sources: tuple[_Source, ...]) -> AIScope | None:
    stated = {(item.action, item.source) for item in sources if item.attested}
    if ("c2pa.created", _GENERATED) in stated:
        return AIScope.FULLY_GENERATED
    if any(source in (_GENERATED, _COMPOSITE) for _, source in stated):
        return AIScope.AI_EDITED
    return None


def _state(facts: _Facts) -> ProvenanceState:
    if not facts.present:
        return ProvenanceState.NO_PROVENANCE
    codes = frozenset(facts.success)
    trust_failures = {"signingCredential.untrusted"}
    if facts.state == "Invalid" or set(facts.failure_codes) - trust_failures:
        return ProvenanceState.INVALID_PROVENANCE
    if facts.state == "Valid":
        return ProvenanceState.UNTRUSTED_PROVENANCE
    # "Trusted" alone is not enough. Require the individual checks to be reported.
    if (
        facts.state != "Trusted"
        or facts.failure_codes
        or not codes >= _REQUIRED
        or not codes & _BINDINGS
    ):
        raise LocalCheckError(LocalFailure.INCONSISTENT_RESULT)
    if _scope(facts.sources):
        return ProvenanceState.VERIFIED_AI_ORIGIN
    return ProvenanceState.VERIFIED_PROVENANCE_OTHER


def interpret(raw: dict[str, Any], duration_ms: float) -> ProvenanceEvidence:
    try:
        # Strict JSON types, with JSON arrays read as tuples.
        facts = _Facts.model_validate_json(json.dumps(raw))
    except (ValidationError, ValueError):
        raise LocalCheckError(LocalFailure.MALFORMED_OUTPUT) from None
    state = _state(facts)
    limitations = [_LIMITS[state], _ALWAYS]
    signer = None
    if state in (ProvenanceState.VERIFIED_AI_ORIGIN, ProvenanceState.VERIFIED_PROVENANCE_OTHER):
        signer = " ".join(facts.signer.split()) or None
        if signer and not signer.isprintable():
            signer = None
    if state is ProvenanceState.VERIFIED_PROVENANCE_OTHER:
        ai = (_GENERATED, _COMPOSITE)
        if any(item.source in ai for item in facts.sources):
            limitations.append(_GATHERED)
        if any(item.source in ai for item in facts.earlier_sources):
            limitations.append(_EARLIER)
    return ProvenanceEvidence(
        state=state,
        verifier=VERIFIER,
        scope=_scope(facts.sources) if state is ProvenanceState.VERIFIED_AI_ORIGIN else None,
        signer=signer,
        duration_ms=duration_ms,
        limitations=tuple(limitations),
    )


def unavailable(failure: LocalFailure, duration_ms: float) -> ProvenanceEvidence:
    state = ProvenanceState.CHECK_UNAVAILABLE
    return ProvenanceEvidence(
        state=state,
        verifier=VERIFIER,
        failure=failure,
        duration_ms=duration_ms,
        limitations=(_LIMITS[state], _ALWAYS),
    )


class C2PAInspector:
    def __init__(self, trust: Artifact = TRUST_LIST, timeout: float = TIMEOUT) -> None:
        self._trust = trust
        self._timeout = timeout

    def inspect(self, image: bytes, fmt: DocumentFormat) -> ProvenanceEvidence:
        started = time.perf_counter()

        def elapsed() -> float:
            return round((time.perf_counter() - started) * 1000, 1)

        try:
            pinned = (self._trust.path, self._trust.size, self._trust.digest)
            facts = run_worker("verify", image, fmt, pinned, self._timeout)
            return interpret(facts, elapsed())
        except LocalCheckError as error:
            return unavailable(error.failure, elapsed())
