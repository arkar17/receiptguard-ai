"""G5.6 conservative assessment: local quality screen, policy G5.6-v3 and Telegram previews."""

import asyncio
import random
from datetime import date
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest
from app.bot import messages
from app.bot.explain import render_assessment, utf16_length
from app.config import AppSettings
from app.errors import ProcessingError
from app.schemas.enums import (
    AmountCheck,
    AssessmentStatus,
    DecisionReason,
    DocumentFormat,
    DocumentQuality,
    DocumentType,
    EvidenceSource,
    LocalQuality,
    ObservationCategory,
    ObservationIndicator,
    ObservationSeverity,
    ReceiptLanguage,
)
from app.schemas.observation import AIObservation
from app.schemas.provider import ProviderAnalysis
from app.services import local_quality
from app.services.assessment import (
    POLICIES,
    POLICY_V2,
    POLICY_V3,
    POLICY_VERSION,
    ReceiptAssessmentService,
    _assess,
)
from app.services.file_inspection import ReceiptUpload
from app.services.local_quality import QualityScreen, screen_gray, screen_image
from PIL import Image, ImageDraw, ImageFilter
from tools import telegram_preview

from tests.fakes.ai_provider import FakeAIProvider
from tests.unit.test_g54_amount_policy import tx

Q = LocalQuality
Status = AssessmentStatus
Reason = DecisionReason
ROOT = Path(__file__).resolve().parents[2]
PREVIEW = ROOT / "docs/previews/G5.6-telegram-previews.md"
IMAGE = telegram_preview._IMAGE


def text_image(width: int = 1000, height: int = 700, seed: int = 7) -> Image.Image:
    """Synthetic text-like strokes: sharp, high-contrast edges on a white page."""
    rng = random.Random(seed)  # noqa: S311 - deterministic test drawing
    image = Image.new("L", (width, height), 255)
    draw = ImageDraw.Draw(image)
    for row in range(30, height - 30, 34):
        x = 30
        while x < width - 60:
            w = rng.randint(6, 22)
            draw.rectangle((x, row, x + w, row + rng.randint(12, 20)), fill=rng.randint(0, 60))
            x += w + rng.randint(4, 14)
    return image


def encode(image: Image.Image, fmt: str = "PNG", **options: object) -> bytes:
    with BytesIO() as stream:
        image.save(stream, fmt, **options)
        return stream.getvalue()


# --- Local quality screen ------------------------------------------------------------


def test_sharp_text_is_adequate() -> None:
    screen = screen_gray(text_image())
    assert screen.quality is Q.ADEQUATE
    assert screen.busy_tiles >= local_quality.MIN_BUSY_TILES
    assert screen.soft_tiles / screen.busy_tiles < local_quality.SOFT_IMAGE_FRACTION


@pytest.mark.parametrize("radius", [2.0, 3.5])
def test_blurred_text_is_soft(radius: float) -> None:
    screen = screen_gray(text_image().filter(ImageFilter.GaussianBlur(radius)))
    assert screen.quality is Q.SOFT


def test_partly_blurred_text_is_soft() -> None:
    image = text_image()
    lower = image.crop((0, 350, 1000, 700)).filter(ImageFilter.GaussianBlur(3))
    image.paste(lower, (0, 350))
    assert screen_gray(image).quality is Q.SOFT


@pytest.mark.parametrize("quality", [85, 50, 30])
def test_jpeg_compression_alone_stays_adequate(quality: int) -> None:
    # Compression is not evidence of anything and must not trigger the screen.
    data = encode(text_image().convert("RGB"), "JPEG", quality=quality)
    assert screen_image(data, DocumentFormat.JPEG).quality is Q.ADEQUATE


def test_small_and_blank_images() -> None:
    assert screen_gray(text_image(300, 600)).quality is Q.LOW_RESOLUTION
    assert screen_gray(Image.new("L", (800, 800), 255)).quality is Q.NOT_ASSESSED
    noise = Image.effect_noise((800, 800), 4)  # Low-contrast noise has no text edges.
    assert screen_gray(noise).quality is Q.NOT_ASSESSED


def test_undecodable_bytes_not_assessed() -> None:
    assert screen_image(b"\x89PNG\r\n\x1a\nbroken", DocumentFormat.PNG) == QualityScreen(
        Q.NOT_ASSESSED
    )


def test_work_is_bounded() -> None:
    screen = screen_gray(text_image(4000, 3000))
    assert screen.busy_tiles <= local_quality.MAX_TILES
    assert screen.quality is Q.ADEQUATE


def test_screen_is_deterministic_and_metadata_blind() -> None:
    image = text_image().convert("RGB")
    plain = screen_image(encode(image), DocumentFormat.PNG)
    from PIL.PngImagePlugin import PngInfo

    info = PngInfo()
    info.add_text("Software", "anything")
    assert screen_image(encode(image, pnginfo=info), DocumentFormat.PNG) == plain
    assert screen_image(encode(image), DocumentFormat.PNG) == plain


# --- Policy G5.6-v3 ------------------------------------------------------------------


def analysis(*observations: AIObservation, **fields: object) -> ProviderAnalysis:
    fields = {"transaction_date": date(2025, 1, 11), **fields}
    transaction = None if fields.pop("no_transaction", False) else tx(**fields)
    return ProviderAnalysis(
        document_type=DocumentType.PAYMENT_RECEIPT,
        languages=(ReceiptLanguage.ENGLISH,),
        quality=DocumentQuality.READABLE,
        transaction=transaction,
        observations=observations,
    )


def obs(
    severity: ObservationSeverity,
    indicator: ObservationIndicator,
    category: ObservationCategory = ObservationCategory.VISUAL_INCONSISTENCY,
) -> AIObservation:
    return AIObservation(
        category=category, severity=severity, description="note", indicator=indicator
    )


def assess(claims: ProviderAnalysis, quality: LocalQuality = Q.ADEQUATE) -> tuple[Status, Reason]:
    result = _assess(uuid4(), IMAGE, claims, POLICY_V3, QualityScreen(quality, 50, 0))
    assert result.policy == POLICY_V3
    assert result.local_quality is quality
    assert result.reason is not None
    return result.status, result.reason


def test_policies_versioned() -> None:
    assert POLICIES == ("G4.0-v1", "G5.4-v2", "G5.6-v3", "G5.10-v4")
    assert POLICY_VERSION == "G4.0-v1"  # The historical default never changes.


def test_complete_adequate_evidence_reports_no_indicators() -> None:
    assert assess(analysis()) == (Status.NO_OBVIOUS_ANOMALIES, Reason.NO_OBSERVATIONS)
    informational = obs(
        ObservationSeverity.INFORMATIONAL,
        ObservationIndicator.FORMATTING_VARIATION,
        ObservationCategory.TEXT_INCONSISTENCY,
    )
    assert assess(analysis(informational)) == (
        Status.NO_OBVIOUS_ANOMALIES,
        Reason.BENIGN_NOTES_ONLY,
    )


@pytest.mark.parametrize("quality", [Q.SOFT, Q.LOW_RESOLUTION, Q.NOT_ASSESSED])
def test_poor_or_unknown_image_quality_abstains(quality: LocalQuality) -> None:
    assert assess(analysis(), quality) == (Status.INCONCLUSIVE, Reason.LOCAL_QUALITY_INSUFFICIENT)


@pytest.mark.parametrize(
    "fields",
    [
        {"provider_name": None},  # f05-modified and f04-low_quality in G5.4-DEV-1.
        {"transaction_date": None, "original_datetime_text": None},
        {"original_amount_text": None, "original_amount_line": None},
        {"no_transaction": True},
    ],
)
def test_material_gaps_abstain(fields: dict[str, object]) -> None:
    status, reason = assess(analysis(**fields))
    assert status is Status.INCONCLUSIVE
    assert reason in (Reason.MATERIAL_FIELDS_MISSING, Reason.REQUIRED_FIELDS_MISSING)


def test_printed_date_text_alone_is_enough() -> None:
    claims = analysis(transaction_date=None, original_datetime_text="11 Jan 2025")
    assert assess(claims)[0] is Status.NO_OBVIOUS_ANOMALIES


def test_scale_and_currency_boundary_still_checkable() -> None:
    claims = analysis(original_amount_text="1,460", original_amount_line="1,460 MMK")
    result = _assess(uuid4(), IMAGE, claims, POLICY_V3, QualityScreen(Q.ADEQUATE))
    assert result.amount_check in (
        AmountCheck.CONSISTENT,
        AmountCheck.SCALE_DIFFERENCE,
        AmountCheck.CURRENCY_BOUNDARY,
    )
    assert result.status is Status.NO_OBVIOUS_ANOMALIES


def test_gates_never_create_suspicion_or_lower_thresholds() -> None:
    low_edit = obs(ObservationSeverity.LOW, ObservationIndicator.EDIT_ARTIFACT)
    # The f02-modified outcome: a low-severity edit artifact stays a weak indicator.
    assert assess(analysis(low_edit)) == (Status.INCONCLUSIVE, Reason.WEAK_INDICATOR)
    for quality in Q:
        for fields in ({}, {"provider_name": None}):
            assert assess(analysis(**fields), quality)[0] is not Status.SUSPICIOUS
    high_edit = obs(ObservationSeverity.HIGH, ObservationIndicator.EDIT_ARTIFACT)
    for quality in Q:
        assert assess(analysis(high_edit), quality)[0] is Status.SUSPICIOUS


def test_v2_unchanged_by_v3() -> None:
    gap = analysis(provider_name=None)
    v2 = _assess(uuid4(), IMAGE, gap, POLICY_V2)
    assert v2.status is Status.NO_OBVIOUS_ANOMALIES
    assert v2.local_quality is None
    v1 = _assess(uuid4(), IMAGE, gap)
    assert v1.local_quality is None
    assert not any("Local image quality" in e.description for e in v1.evidence)


def test_v3_evidence_states_limits() -> None:
    result = _assess(uuid4(), IMAGE, analysis(), POLICY_V3, QualityScreen(Q.SOFT, 40, 12))
    (local,) = [e for e in result.evidence if "Local image quality screen" in e.description]
    assert local.source is EvidenceSource.DETERMINISTIC_RULE
    assert local.category is ObservationCategory.DOCUMENT_QUALITY
    assert "12 of 40" in local.description
    assert "Not evidence of editing or AI generation" in local.description
    # Missing screen input (e.g. a direct call) is treated as not assessed: abstain.
    direct = _assess(uuid4(), IMAGE, analysis(), POLICY_V3)
    assert direct.local_quality is Q.NOT_ASSESSED
    assert direct.status is Status.INCONCLUSIVE


def test_service_screens_before_provider_call() -> None:
    page = text_image().convert("RGB")
    upload = ReceiptUpload(encode(page), "page.png", "image/png")
    provider = FakeAIProvider(analysis())
    service = ReceiptAssessmentService(provider, AppSettings(_env_file=None), POLICY_V3)
    result = asyncio.run(service.assess(upload))
    assert result.local_quality is Q.ADEQUATE
    assert result.status is Status.NO_OBVIOUS_ANOMALIES
    blurred = encode(page.filter(ImageFilter.GaussianBlur(3)))
    result = asyncio.run(service.assess(ReceiptUpload(blurred, "page.png", "image/png")))
    assert (result.status, result.reason) == (
        Status.INCONCLUSIVE,
        Reason.LOCAL_QUALITY_INSUFFICIENT,
    )
    with pytest.raises(ProcessingError):
        ReceiptAssessmentService(provider, AppSettings(_env_file=None), "G5.6-v9")


# --- Telegram wording and offline previews -------------------------------------------


def test_four_outcomes_distinct() -> None:
    previews = dict(telegram_preview.previews())
    headers = {
        "1. Suspicious indicators found": "Suspicious indicators found",
        "2. Inconclusive — provider name missing": "Inconclusive",
        "3. No suspicious indicators observed": "No suspicious indicators observed",
        "4. Service unavailable (no assessment)": "Service unavailable",
    }
    for title, header in headers.items():
        text = previews[title]
        assert header in text
        assert utf16_length(text) <= 4096
        for other in set(headers.values()) - {header}:
            if other != "Inconclusive" or "Inconclusive" not in header:
                assert other not in text.split("\n", 2)[0]
    for title, text in previews.items():
        assert "Payment remains unverified" in text or "unverified" in text, title
        assert "ငွေပေးချေမှု" in text, title
    assert "No assessment was made" in previews["4. Service unavailable (no assessment)"]
    assert "blurred" in previews["5. Inconclusive — blurred image (variant)"]


def test_banner_only_in_previews() -> None:
    assert "NOT live model output" in telegram_preview.BANNER
    assert "AI မော်ဒယ်၏ တိုက်ရိုက်ရလဒ် မဟုတ်ပါ" in telegram_preview.BANNER
    result = _assess(uuid4(), IMAGE, analysis(), POLICY_V3, QualityScreen(Q.ADEQUATE))
    assert "PREVIEW" not in render_assessment(result)
    assert "PREVIEW" not in messages.PROVIDER_FAILED
    document = telegram_preview.markdown()
    assert document.count(telegram_preview.BANNER) == len(telegram_preview.previews())


def test_preview_document_current() -> None:
    assert PREVIEW.read_text(encoding="utf-8") == telegram_preview.markdown()


def test_preview_cli(capsys: pytest.CaptureFixture[str]) -> None:
    assert telegram_preview.main(["--live"]) == 2
    assert telegram_preview.main([]) == 0
    assert capsys.readouterr().out.endswith(telegram_preview.markdown().split("DISABLED")[-1])
