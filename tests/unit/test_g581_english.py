"""Current Telegram copy, validated language projection and untrusted receipt fields."""

import re
from uuid import uuid4

import pytest
from app.bot import explain, messages
from app.schemas.enums import (
    AmountCheck,
    AssessmentStatus,
    DecisionReason,
    LocalQuality,
    ObservationIndicator,
    ObservationSeverity,
    ReceiptLanguage,
)
from app.schemas.transaction import ExtractedTransaction
from app.services.assessment import POLICY_V3, _assess
from app.services.local_quality import QualityScreen
from tools.telegram_preview import _IMAGE, _claims

from tests.unit.test_g54_explain import EXCERPT, LIMIT, PROSE, observation, result

MYANMAR = re.compile(r"[\u1000-\u109f\uaa60-\uaa7f\ua9e0-\ua9ff]")
HEADINGS = {
    AssessmentStatus.SUSPICIOUS: "🔴 Suspicious receipt",
    AssessmentStatus.NO_OBVIOUS_ANOMALIES: "🟢 No suspicious indicators observed",
    AssessmentStatus.INCONCLUSIVE: "🟡 Inconclusive",
}


def check_interface(text: str) -> None:
    assert not MYANMAR.search(re.sub(r"<code>[^<>]*</code>", "", text))
    assert not re.search(r"<(?!/?(?:b|code)>)", text)
    assert text.count("<b>") == text.count("</b>")
    assert text.count("<code>") == text.count("</code>")
    assert explain.utf16_length(text) <= 4096
    for private in (PROSE, EXCERPT, LIMIT, "PRIVATE-SENDER", "PRIVATE-RECIPIENT"):
        assert private not in text


def test_all_static_copy_is_english() -> None:
    for text in (
        *messages.COMMANDS.values(),
        messages.demo_usage(2, 3, 1),
        *(v for k, v in vars(messages).items() if k.isupper() and isinstance(v, str)),
    ):
        check_interface(text)
        assert not MYANMAR.search(text)
        if not isinstance(text, messages.Html):
            assert "<" not in text
    assert "synthetic" in messages.DEMO_HELP.lower()
    assert "customer receipts" in messages.DEMO_HELP
    assert "PDF" in messages.TRIAL_HELP


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        (AssessmentStatus.SUSPICIOUS, DecisionReason.SUSPICIOUS_INDICATOR),
        (AssessmentStatus.INCONCLUSIVE, DecisionReason.NOT_FULLY_READABLE),
        (AssessmentStatus.NO_OBVIOUS_ANOMALIES, DecisionReason.NO_OBSERVATIONS),
    ],
)
def test_sections_and_verdict(status: AssessmentStatus, reason: DecisionReason) -> None:
    text = messages.assessment_text(result(status, reason))
    assert isinstance(text, messages.Html)
    check_interface(text)
    assert text.splitlines()[0] == f"<b>{HEADINGS[status]}</b>"
    sections = text.split("\n\n")
    assert [section.splitlines()[0] for section in sections[1:4]] == [
        "<b>Receipt details</b>",
        "<b>Analysis</b>",
        "<b>Recommended action</b>",
    ]
    assert "bank or wallet app" in sections[3]
    assert "Payment remains unverified" in sections[4]
    assert "AI-generated" in sections[4]
    assert "Not found" not in text
    assert "confidence" not in text.lower()


@pytest.mark.parametrize("reason", list(DecisionReason))
def test_translated_reason_never_leaks_into_interface(reason: DecisionReason) -> None:
    text = explain.render_assessment(result(AssessmentStatus.INCONCLUSIVE, reason))
    assert "<b>Analysis</b>" in text
    check_interface(text)


def test_myanmar_values_and_language_survive_real_policy() -> None:
    claims = _claims([])
    assessed = _assess(uuid4(), _IMAGE, claims, POLICY_V3, QualityScreen(LocalQuality.ADEQUATE))
    assert assessed.policy == "G5.6-v3"
    assert assessed.languages == (ReceiptLanguage.BURMESE,)
    assert assessed.transaction == claims.transaction
    text = messages.assessment_text(assessed)
    check_interface(text)
    assert "Language: Myanmar" in text
    assert "<code>နမူနာ ငွေလွှဲဝန်ဆောင်မှု</code>" in text
    assert "<code>၂၅,၀၀၀ ကျပ်</code>" in text  # noqa: RUF001 - original Myanmar digits
    assert "<code>0099001234</code>" in text
    mixed = assessed.model_copy(
        update={"languages": (ReceiptLanguage.BURMESE, ReceiptLanguage.ENGLISH)}
    )
    assert "Language: English and Myanmar" in messages.assessment_text(mixed)


@pytest.mark.parametrize(
    ("missing", "label", "reason"),
    [
        ("provider_name", "Provider:", "provider name"),
        ("transaction_reference", "Reference:", "transaction reference"),
    ],
)
def test_actual_missing_field(missing: str, label: str, reason: str) -> None:
    claims = _claims([], **{missing: None})
    assessed = _assess(uuid4(), _IMAGE, claims, POLICY_V3, QualityScreen(LocalQuality.ADEQUATE))
    text = messages.assessment_text(assessed)
    assert text.startswith("<b>🟡 Inconclusive</b>")
    assert label not in text
    assert f"Could not read the {reason}." in text
    assert "clearer image" in text
    assert "<code>25000 MMK</code>" in text


def test_non_receipt_without_fields() -> None:
    res = result(AssessmentStatus.INCONCLUSIVE, DecisionReason.NOT_A_RECEIPT, amount=None)
    text = messages.assessment_text(res.model_copy(update={"transaction": None}))
    assert "payment receipt" in text
    assert "Receipt details" not in text
    assert "Not found" not in text
    assert "AI observation" not in text


def test_unsafe_values_and_length_with_session_footer() -> None:
    tx = ExtractedTransaction.model_validate(
        {
            "provider_name": "</code><b>X&Y</b>\u202e",
            "transaction_reference": "0001" + "9" * 120,
            "original_amount_text": "&" * 200,
            "sender_name": "PRIVATE-SENDER",
            "recipient_name": "PRIVATE-RECIPIENT",
        }
    )
    notes = tuple(observation(ObservationSeverity.LOW, i) for i in ObservationIndicator)
    res = result(transaction=tx, evidence=(*notes, observation()), amount=AmountCheck.AMBIGUOUS)
    text = messages.assessment_text(res)
    check_interface(text + "\n\n" + messages.DEMO_FOOTER + "\n" + messages.demo_usage(3, 3, 0))
    assert "&lt;/code&gt;&lt;b&gt;X&amp;Y&lt;/b&gt;" in text
    assert "\u202e" not in text
    assert "9" * 64 not in text
    assert "Possible editing marks (high)" in text
    assert "more findings" in text


@pytest.mark.parametrize("failure", [messages.PROVIDER_FAILED, messages.DOWNLOAD_FAILED])
def test_unavailable_is_not_an_assessment(failure: str) -> None:
    check_interface(failure)
    assert isinstance(failure, messages.Html)
    assert failure.startswith("<b>⚪ Analysis unavailable</b>")
    assert "No assessment was performed." in failure
    assert "bank or wallet app" in failure
    assert "Payment remains unverified" in failure
    for term in ("suspicious", "genuine", "inconclusive", "receipt details"):
        assert term not in failure.lower()
