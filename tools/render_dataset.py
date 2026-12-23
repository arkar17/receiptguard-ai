"""Rebuild pinned PNGs locally. Never overwrite the reviewed manifest."""

import argparse
import hashlib
import io
import json
import re
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from tools.dataset import OUTPUT, V1_OUTPUT, Label, load, recipes

FONTS = {
    "/System/Library/Fonts/NotoSansMyanmar.ttc": (
        "52189a3758c54cb0f37d6452d029d24a866fb1ef89bab970e320fe72cd7b0741"
    ),
    "/System/Library/Fonts/Supplemental/Arial.ttf": (
        "525979822591a3447cfc49d943d6f7683508e25543407871c0ed8fed05fd2bd9"
    ),
}
SIZE = (1040, 760)
WARNING = "TEST ONLY   /   NOT PROOF OF PAYMENT"
MY_WARNING = "စမ်းသပ်ရန်သာ   ငွေပေးချေမှုအထောက်အထားမဟုတ်ပါ"
type Phrase = tuple[str, int]
type Block = tuple[str, int, int, int, str]


def blocks(s: Label) -> list[Block]:
    """Positions are local to two distinct template groups, split before rendering."""
    my = s.language == "my"
    cards = s.partition == "held_out"
    warning = MY_WARNING if my else WARNING
    result: list[Block] = [(warning, 30, 48, 40, "white"), (warning, 30, 48, 720, "white")]
    tx = s.transaction
    if not tx:
        topics = {
            "f09": ("Reading list", "Paper birds", "Night garden"),
            "f10": ("Studio checklist", "Arrange brushes", "Clean the table"),
            "f11": ("စျေးဝယ်စာရင်း", "ပန်းသီး", "ခရမ်းချဉ်သီး"),
            "f12": ("သင်ခန်းစာ", "ပန်းချီဆွဲခြင်း", "သီချင်းဆိုခြင်း"),
        }
        for i, text in enumerate(topics[s.family]):
            y = (197, 398, 547)[i] if s.family == "f11" else 160 + i * 182
            result.append((text, 38, 100 + i * (80 if cards else 0), y, "#243858"))
        return result
    title = "ငွေလွှဲပြေစာ" if s.language != "en" else "Transfer receipt"
    provider_size = 30 if s.family in ("f04", "f05") else 36
    result.extend(
        [
            (tx.provider_name or "", provider_size, 55, 143, "#203455"),
            (title, 32, 605, 143, "#203455"),
        ]
    )
    fields = [
        ("ငွေပမာဏ" if s.language != "en" else "Amount", s.amount_line),
        ("ကိုးကားအမှတ်" if my else "Reference", tx.transaction_reference),
        ("ရက်စွဲ" if my else "Date", tx.original_datetime_text),
    ]
    for i, (key, value) in enumerate(fields):
        if value is None:
            continue
        y = 258 + 149 * i
        result.append((key, 29, 84, y - 24 if cards else y, "#415677"))
        patched = (i == 0 and s.modification == "amount_patch") or (
            i == 1 and s.modification == "reference_patch"
        )
        result.append(
            (
                value,
                37 if patched else 34,
                152 if cards else 437,
                y + (37 if cards else 0) + (4 if patched else 0),
                "#182445" if patched else "#233852",
            )
        )
    return result


def runs(text: str) -> list[str]:
    """Keep Myanmar syllables intact and use the Latin face for ASCII parentheses."""
    return re.findall(r"[()]| |[^() ]+", text)


def shapes(labels: list[Label]) -> dict[Phrase, Image.Image]:
    if sys.platform != "darwin":
        raise RuntimeError("G5.1 requires the reference macOS Core Text environment")
    for path, digest in FONTS.items():
        if hashlib.sha256(Path(path).read_bytes()).hexdigest() != digest:
            raise RuntimeError(f"Unreviewed font: {path}")
    # Separate Latin punctuation from Myanmar runs. Never split a syllable.
    words = sorted(
        {
            (word, size)
            for s in labels
            for text, size, *_ in blocks(s)
            for word in runs(text)
            if word != " "
        }
    )
    batch = [dict(text=word, size=size, myanmar=not word.isascii()) for word, size in words]
    process = subprocess.run(  # noqa: S603 - fixed local Swift source, synthetic stdin only
        [
            "/usr/bin/swift",
            "-module-cache-path",
            str(Path(sys.prefix) / "swift-cache"),
            str(Path(__file__).with_name("shape.swift")),
        ],
        input=json.dumps(batch).encode(),
        stdout=subprocess.PIPE,
        check=True,
        env={"PATH": "/usr/bin:/bin"},
    )
    stride = 960 * 100
    if len(process.stdout) != len(words) * stride:
        raise ValueError("incomplete Core Text rendering")
    masks = {}
    for i, phrase in enumerate(words):
        strip = Image.frombytes("L", (960, 100), process.stdout[i * stride : (i + 1) * stride])
        mask = ImageChops.invert(strip)
        box = mask.getbbox()
        if not box or min(box[:2]) == 0 or box[2] >= 960 or box[3] >= 100:
            raise ValueError("empty or clipped text")
        masks[phrase] = mask.crop((box[0], 0, box[2], 100))
    return masks


def draw(s: Label, masks: dict[Phrase, Image.Image], source: Image.Image | None) -> Image.Image:
    if s.category == "low_quality":
        if source is None:
            raise ValueError("missing control")
        image = source.copy()
        body = image.crop((0, 80, 1040, 680)).resize((312, 180)).resize((1040, 600))
        image.paste(body.filter(ImageFilter.GaussianBlur(1.25)), (0, 80))
        return image
    cards = s.partition == "held_out"
    image = source.copy() if source else Image.new("RGB", SIZE, "#ecf2f8")
    pen = ImageDraw.Draw(image)
    if source:
        y = 258 if s.modification == "amount_patch" else 407
        x, y = (140, y + 37) if cards else (425, y)
        pen.rectangle((x, y - 30, 950, y + 31), "#fff7db")
    else:
        for y in (0, 680):
            pen.rectangle((0, y, 1039, y + 79), "#872349")
        if cards:
            pen.rectangle((0, 80, 25, 679), "#34776c")
        for i in range(3):
            y = 258 + 149 * i
            if cards:
                pen.rounded_rectangle((54, y - 57, 986, y + 82), 18, "white")
            else:
                pen.line((60, y + 68, 980, y + 68), "#8eb2c5", 3)
    for text, size, x, y, color in blocks(s):
        if source and size != 37:
            continue
        right = 575 if (x, y) == (55, 143) else 1000
        for word in runs(text):
            if word == " ":
                x += size // 3
            else:
                mask = masks[word, size]
                if x + mask.width > right:
                    raise ValueError("line exceeds page")
                image.paste(color, (x, y - 50, x + mask.width, y + 50), mask)
                x += mask.width
    return image


def generate() -> dict[str, bytes]:
    # Reuse untouched development families when upgrading an existing build.
    # Fresh checkouts can reconstruct those controls from the same recipes.
    labels = [s for s in recipes() if s.partition == "development"]
    reuse = [s for s in labels if s.family in ("f02", "f09") and V1_OUTPUT.is_dir()]
    labels = [s for s in labels if s not in reuse]
    masks = shapes(labels)
    images = {}
    for s in reuse:
        path = V1_OUTPUT / f"{s.sample_id}.png"
        if path.resolve(strict=True) != path or not path.is_file():
            raise ValueError("invalid original path")
        with path.open("rb") as file:
            images[s.sample_id] = file.read(2**20 + 1)
    controls: dict[str, Image.Image] = {}
    for label in labels:
        image = draw(label, masks, controls[label.parent] if label.parent else None)
        if label.category == "clean":
            controls[label.sample_id] = image
        with io.BytesIO() as buffer:
            image.save(buffer, format="PNG", compress_level=6)
            images[label.sample_id] = buffer.getvalue()
    return images


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--write", action="store_true", help="create the ignored PNG directory once"
    )
    args = parser.parse_args()
    dataset = load()
    images = generate()
    dataset.verify_development(images)
    if args.write:
        OUTPUT.mkdir(mode=0o700)
        for name, data in images.items():
            with (OUTPUT / f"{name}.png").open("xb") as file:
                file.write(data)
    print(f"Verified {len(images)} development images against {dataset.version}")


if __name__ == "__main__":
    main()
