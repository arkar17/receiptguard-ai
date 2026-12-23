"""G5.1 has no provider, upload, dotenv or customer data input."""

import hashlib
import io
import json
from collections import Counter
from decimal import Decimal
from unittest.mock import patch

import pytest
from app.schemas.enums import DocumentType
from PIL import Image, ImageChops
from pydantic import ValidationError
from tools.dataset import FIELDS_V1, MANIFEST, PINNED, ROOT, V1_MANIFEST, Dataset, load
from tools.render_dataset import MY_WARNING, WARNING, blocks, generate

from tests import reference_fonts


def test_design() -> None:
    samples = load().samples
    assert (
        len(samples)
        == len({s.sample_id for s in samples})
        == len({s.sha256 for s in samples})
        == 24
    )
    assert Counter(s.partition for s in samples) == {"development": 14, "held_out": 10}
    for group, counts in {
        "clean": (3, 3, 2),
        "modified": (3, 3, 2),
        "low_quality": (2, 1, 1),
        "non_receipt": (2, 2, 0),
    }.items():
        actual = Counter(s.language for s in samples if s.category == group)
        assert (actual["en"], actual["my"], actual["mixed"]) == counts


def test_family_isolation() -> None:
    samples = load().samples
    pinned = hashlib.sha256((ROOT / "tests/fixtures/gemini_test_only.png").read_bytes()).hexdigest()
    assert pinned == PINNED
    assert pinned not in {s.sha256 for s in samples}
    roots = {s.family: s for s in samples if not s.parent}
    assert len(roots) == 12
    for s in samples:
        root = roots[s.family]
        assert (s.partition, s.language, s.original_sha256) == (
            root.partition,
            root.language,
            root.sha256,
        )
        if s.parent:
            assert s.parent == root.sample_id
            assert root.category == "clean"
            assert s.transaction
            assert root.transaction
            a, b = s.transaction.model_dump(), root.transaction.model_dump()
            delta = {k for k in a if a[k] != b[k]}
            assert (
                delta
                == {
                    "amount_patch": {"amount", "original_amount_text"},
                    "reference_patch": {"transaction_reference"},
                    None: set(),
                }[s.modification]
            )


def test_transcription_and_absence() -> None:
    scripts = set()
    for s in load().samples:
        assert s.provenance == "programmatic"
        tx = s.transaction
        assert s.missing_fields == tuple(
            name for name in FIELDS_V1 if not tx or getattr(tx, name) is None
        )
        if not tx:
            assert s.document_type == DocumentType.OTHER_DOCUMENT
            assert s.amount_line is None
            continue
        assert s.document_type == DocumentType.PAYMENT_RECEIPT
        assert tx.sender_name is tx.recipient_name is None
        assert tx.provider_name
        assert tx.provider_name.startswith(("Test ", "Demo ", "Mock ", "စမ်းသပ်", "နမူနာ "))
        assert tx.original_amount_text
        assert tx.original_currency_text
        visible = tx.original_amount_text
        assert tx.amount == Decimal(visible.replace(",", ""))
        assert tx.currency == "MMK"
        assert s.amount_line in (
            f"{visible} {tx.original_currency_text}",
            f"{tx.original_currency_text} {visible}",
        )
        if s.language == "my":
            scripts.add(visible.isascii())
            assert tx.original_currency_text == "ကျပ်"
        if tx.transaction_reference:
            assert tx.transaction_reference.startswith("00")
        else:
            assert s.family == "f07"
        if tx.transaction_date:
            assert tx.original_datetime_text == tx.transaction_date.isoformat()
        else:
            assert s.family == "f02"
    assert scripts == {True, False}


@pytest.mark.parametrize(
    ("key", "bad"),
    [
        ("sample_id", "f02-clean"),
        ("partition", "held_out"),
        ("family", "f02"),
        ("original_sha256", "0" * 64),
        ("sha256", PINNED),
        ("missing_fields", []),
        ("provenance", "ai_generated"),
        ("extra", "unknown"),
        ("sha256", "invalid"),
    ],
)
def test_manifest_tampering(key: str, bad: object) -> None:
    manifest = json.loads(MANIFEST.read_bytes())
    manifest["samples"][0][key] = bad
    with pytest.raises(ValidationError):
        Dataset.model_validate_json(json.dumps(manifest))


@pytest.mark.parametrize("amount", ["0", "1460", "123.00"])
def test_financial_tampering(amount: str) -> None:
    manifest = json.loads(MANIFEST.read_bytes())
    manifest["samples"][0]["transaction"]["amount"] = amount
    with pytest.raises(ValidationError):
        Dataset.model_validate_json(json.dumps(manifest))


def test_no_font_substitution() -> None:
    with (
        patch("tools.render_dataset.sys.platform", "darwin"),
        patch("pathlib.Path.read_bytes", return_value=b"unknown"),
        patch("subprocess.run") as run,
        pytest.raises(RuntimeError, match="Unreviewed font"),
    ):
        generate()
    run.assert_not_called()


@pytest.mark.skipif(not reference_fonts.available(), reason="reviewed macOS fonts required")
def test_regenerate_offline() -> None:
    dataset = load()
    images = generate()
    dataset.verify_development(images)
    with pytest.raises(ValueError, match="unexpected image set"):
        dataset.verify_files(images)
    assert images == generate()
    pages = {}
    for s in dataset.samples:
        if s.partition != "development":
            continue
        data = images[s.sample_id]
        assert data.startswith(b"\x89PNG\r\n\x1a\n")
        with Image.open(io.BytesIO(data)) as page:
            page.load()
            assert page.format == "PNG"
            assert page.size == (1040, 760)
            assert not page.info
            pages[s.sample_id] = page.copy()
            warning = MY_WARNING if s.language == "my" else WARNING
            assert [b[0] for b in blocks(s)[:2]] == [warning, warning]
            top = page.crop((0, 0, 1040, 80))
            assert top.getchannel("R").getextrema()[1] == 255
            assert top.tobytes() == page.crop((0, 680, 1040, 760)).tobytes()
            if s.parent:
                diff = ImageChops.difference(page, pages[s.parent]).getbbox()
                assert diff
                assert diff[1] >= 80
                assert diff[3] <= 680
                if s.modification:
                    assert diff[3] - diff[1] <= 75
    images["f01-clean"] += b"!"
    with pytest.raises(ValueError, match="digest mismatch"):
        dataset.verify_development(images)


def test_r1_provenance_and_partition_freeze() -> None:
    original = V1_MANIFEST.read_bytes()
    assert hashlib.sha256(original).hexdigest() == (
        "fd7631406a9a9e753f3452effeb7049aebed0a507e34a2339df257546b5ba899"
    )
    before = json.loads(original)["samples"]
    after = load()
    assert after.version == "G5.1-R1"
    changed = 0
    for old, s in zip(before, after.samples, strict=True):
        current = s.model_dump(mode="json")
        if current["transaction"]:
            # Optional extraction-v2 field; never part of the frozen G5.1 design.
            assert current["transaction"].pop("original_amount_line") is None
        if old["partition"] == "held_out" or old["family"] in {"f02", "f09"}:
            assert current == old
            continue
        assert old["sha256"] != s.sha256
        assert old["original_sha256"] != s.original_sha256
        changed += 1
        old.update(sha256=s.sha256, original_sha256=s.original_sha256)
        if old["transaction"]:
            tx = old["transaction"]
            for field in ("transaction_date", "original_datetime_text"):
                assert tx[field].startswith("2032-")
                tx[field] = "2025" + tx[field][4:]
            if s.family in {"f04", "f05"}:
                tx["provider_name"] = {"f04": "နမူနာ ငွေလွှဲဝန်ဆောင်မှု (က)", "f05": "နမူနာ ငွေလွှဲဝန်ဆောင်မှု (ခ)"}[
                    s.family
                ]
        assert current == old
    assert changed == 11


def test_intentional_absences_and_wording() -> None:
    for s in load().samples:
        if s.family == "f07":
            assert s.transaction
            assert s.transaction.transaction_reference is None
            assert "transaction_reference" in s.missing_fields
            text = [b[0] for b in blocks(s)]
            assert text[2:5] == ["Test Pebble", "ငွေလွှဲပြေစာ", "ငွေပမာဏ"]
            assert "Reference" not in text
            assert "Date" in text
        elif s.family == "f11":
            assert s.document_type == DocumentType.OTHER_DOCUMENT
            assert s.transaction is None
            assert [b[0] for b in blocks(s)[2:]] == ["စျေးဝယ်စာရင်း", "ပန်းသီး", "ခရမ်းချဉ်သီး"]


@pytest.mark.skipif(not reference_fonts.available(), reason="reviewed macOS fonts required")
def test_r1_clearance() -> None:
    images = generate()
    for sample in load().samples:
        if sample.family not in {"f04", "f05", "f11"}:
            continue
        with Image.open(io.BytesIO(images[sample.sample_id])) as page:
            if sample.family == "f11":
                # Empty margins on each side of every divider.
                for y in (326, 475, 624):
                    for offset in (-12, 12):
                        margin = page.crop((80, y + offset, 960, y + offset + 1))
                        assert margin.getcolors() == [(880, (236, 242, 248))]
            else:
                gap = page.crop((575, 96, 590, 195))
                assert gap.getcolors() == [(gap.width * gap.height, (236, 242, 248))]
