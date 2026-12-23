"""G5.12 offline end-to-end check through the real combined service and renderer.

    uv run --locked --offline python -m tools.g512_evaluate             # result table
    uv run --locked --offline python -m tools.g512_evaluate --previews  # Markdown

Provenance on the two approved images is real and local. Receipt values come from the
saved G5.10 result or from fixtures that are labelled as mocked. No Gemini, no Telegram.
"""

import asyncio
import json
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from uuid import UUID

from app.bot.combined_report import render_combined
from app.config import AppSettings
from app.errors import ProcessingError, ProcessingErrorCode
from app.kbzpay_records import ROOT as EVALUATIONS
from app.origin.artifacts import TRUST_LIST
from app.origin.provenance import C2PAInspector, ProvenanceInspector, unavailable
from app.provenance_demo_records import DemoRecords
from app.schemas.combined import CombinedAssessment, decide_v5
from app.schemas.document import ReceiptDocument
from app.schemas.enums import LocalQuality, ReceiptLanguage
from app.schemas.origin import AIScope, LocalFailure, ProvenanceEvidence, ProvenanceState
from app.schemas.provider import ProviderAnalysis
from app.services.assessment import POLICY_V4, _assess
from app.services.combined import CombinedAssessmentService
from app.services.file_inspection import ReceiptUpload
from app.services.local_quality import QualityScreen

from tools.telegram_preview import _IMAGE, _claims

REAL = "REAL local provenance check"
SIMULATED = "SIMULATED provenance"
HISTORICAL = "HISTORICAL Gemini result saved in G5.10, not a new request"
MOCKED = "MOCKED receipt values, not a Gemini result"
FAILED = "SIMULATED Gemini failure"
_ANALYSIS_FIELDS = (
    "document_type",
    "languages",
    "quality",
    "transaction",
    "observations",
    "limitations",
)
_FICTIONAL: dict[str, object] = {
    "provider_name": "Example Wallet",
    "original_amount_text": "25,000",
    "original_amount_line": "25,000 MMK",
    "original_currency_text": "MMK",
    "transaction_date": "2025-03-14",
    "original_datetime_text": "14 March 2025",
}
_EDIT = {
    "category": "VISUAL_INCONSISTENCY",
    "severity": "HIGH",
    "indicator": "EDIT_ARTIFACT",
    "description": "Fictional preview observation.",
}


@dataclass(frozen=True, slots=True)
class Outcome:
    title: str
    origin_source: str
    receipt_source: str
    result: CombinedAssessment


class Replay:
    """Returns fixed claims or a fixed failure. Never contacts a provider."""

    def __init__(self, claims: ProviderAnalysis | None) -> None:
        self._claims = claims

    async def analyze(self, document: ReceiptDocument) -> ProviderAnalysis:
        if self._claims is None:
            raise ProcessingError(ProcessingErrorCode.PROVIDER_UNAVAILABLE)
        return self._claims


def saved_claims(root: Path = EVALUATIONS) -> ProviderAnalysis:
    saved = json.loads((root / "g5.10-generated/diagnostics.json").read_text())
    result = saved["validated_result"]
    data = {key: result[key] for key in _ANALYSIS_FIELDS}
    return ProviderAnalysis.model_validate_json(json.dumps(data))


def _mocked(*notes: dict[str, str], **changes: object) -> ProviderAnalysis:
    claims = _claims(list(notes), **{**_FICTIONAL, **changes})
    return claims.model_copy(update={"languages": (ReceiptLanguage.ENGLISH,)})


def _run(
    upload: ReceiptUpload, claims: ProviderAnalysis | None, inspector: ProvenanceInspector
) -> CombinedAssessment:
    service = CombinedAssessmentService(Replay(claims), AppSettings.model_construct(), inspector)
    return asyncio.run(service.assess(upload))


def real_outcomes() -> list[Outcome]:
    records = DemoRecords(EVALUATIONS)
    png, jpeg = (
        ReceiptUpload(records.verified_input(sample), sample.neutral_name, sample.mime)
        for sample in records.samples()
    )
    working = C2PAInspector()
    broken = C2PAInspector(replace(TRUST_LIST, path=TRUST_LIST.path / "missing"))
    history = saved_claims()
    masked = _mocked(transaction_reference=None)
    return [
        Outcome("AI-generated PNG", REAL, HISTORICAL, _run(png, history, working)),
        Outcome("AI-generated PNG, Gemini unavailable", REAL, FAILED, _run(png, None, working)),
        Outcome("Redacted KBZPay JPEG", REAL, MOCKED, _run(jpeg, masked, working)),
        Outcome(
            "AI-generated PNG, trust list missing",
            "REAL provenance run with its trust list removed",
            HISTORICAL,
            _run(png, history, broken),
        ),
    ]


def _simulated(
    state: ProvenanceState, scope: AIScope | None = None, signer: str | None = None
) -> ProvenanceEvidence:
    return ProvenanceEvidence(
        state=state,
        verifier="simulated",
        scope=scope,
        signer=signer,
        duration_ms=0.0,
        limitations=("Simulated result.",),
    )


def simulated_outcomes() -> list[Outcome]:
    states = ProvenanceState
    clean, edited = _mocked(), _mocked(_EDIT)
    cases: tuple[tuple[str, ProvenanceEvidence, ProviderAnalysis | None], ...] = (
        (
            "Verified AI editing",
            _simulated(states.VERIFIED_AI_ORIGIN, AIScope.AI_EDITED, "Example Image Service"),
            clean,
        ),
        (
            "Valid credential without an AI statement",
            _simulated(states.VERIFIED_PROVENANCE_OTHER, signer="Example Camera Maker"),
            clean,
        ),
        ("Untrusted credential", _simulated(states.UNTRUSTED_PROVENANCE), clean),
        ("Invalid credential", _simulated(states.INVALID_PROVENANCE), clean),
        ("No credential, no visible irregularities", _simulated(states.NO_PROVENANCE), clean),
        ("No credential, visible irregularity", _simulated(states.NO_PROVENANCE), edited),
        ("Both checks unavailable", unavailable(LocalFailure.TIMEOUT, 0.0), None),
    )
    outcomes = []
    for title, provenance, claims in cases:
        screen = QualityScreen(LocalQuality.ADEQUATE, 60, 0)
        receipt = (
            _assess(UUID(int=1, version=4), _IMAGE, claims, POLICY_V4, screen) if claims else None
        )
        combined = CombinedAssessment(
            original_sha256="0" * 64,
            finding=decide_v5(receipt, provenance),
            receipt=receipt,
            receipt_failure=None if receipt else ProcessingErrorCode.PROVIDER_UNAVAILABLE,
            provenance=provenance,
        )
        outcomes.append(Outcome(title, SIMULATED, MOCKED if claims else FAILED, combined))
    return outcomes


def markdown() -> str:
    parts = [
        "# G5.12 — Telegram report previews",
        "",
        "> Offline only. No message here came from a live Telegram or Gemini session.",
        "",
        "Generated by `tools/g512_evaluate.py --previews` with the real G5.12-v5 policy and",
        "renderer. Each preview states where its evidence came from. The demo adds one",
        "usage line. All receipt values are fictional, including those on the G5.10 image.",
        "",
        "# Approved images with real provenance checks",
    ]

    def add(outcomes: list[Outcome], start: int) -> None:
        for number, item in enumerate(outcomes, start):
            parts.extend(
                [
                    "",
                    f"## {number}. {item.title}",
                    "",
                    f"- Provenance: **{item.origin_source}**",
                    f"- Receipt values: **{item.receipt_source}**",
                    "",
                    "```html",
                    render_combined(item.result),
                    "```",
                ]
            )

    real = real_outcomes()
    add(real, 1)
    parts.extend(["", "# Simulated evidence states"])
    add(simulated_outcomes(), len(real) + 1)
    return "\n".join(parts) + "\n"


def main(arguments: list[str]) -> int:
    if arguments == ["--previews"]:
        sys.stdout.write(markdown())
        return 0
    if arguments:
        print("usage: python -m tools.g512_evaluate [--previews]")
        return 2
    for item in (*real_outcomes(), *simulated_outcomes()):
        evidence = item.result.provenance
        print(f"{item.title}\n  finding    {item.result.finding}")
        print(f"  provenance {evidence.state} | {item.origin_source}")
        print(f"  receipt    {item.result.recognition} | {item.receipt_source}")
    print("Descriptive only. No accuracy figure and no payment verification.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
