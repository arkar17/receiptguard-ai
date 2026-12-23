"""G5.6 deterministic local image-quality screen using Pillow only.

The screen answers one narrow question: is the image sharp and large enough for a
"no suspicious indicators observed" outcome to mean anything? It can only make
an assessment more conservative (inconclusive). It never produces suspicion and
is never evidence of editing, authenticity or AI generation.

Method (content-normalized re-blur test): split the grayscale image into 64 px
tiles and keep tiles that contain text or edges (standard deviation >= 20). For
each, compare Laplacian energy before and after a fixed 3x3 box blur. A crisp
edge loses most of its high-frequency energy when blurred; a region that is
already blurred or upscaled from low resolution loses little. A tile is soft
when the blur removes less than half of its energy. The image is SOFT when at
least 20% of the busy tiles are soft.

Known false-positive risks: heavy JPEG or chat-app recompression, photos of
screens, motion blur, deliberately soft design elements and very large fonts can
all make genuine receipts SOFT. The consequence is an abstention, not suspicion.
Thresholds were set from the method, then checked on development images only;
held-out images were not inspected.
"""

from contextlib import closing
from dataclasses import dataclass
from io import BytesIO

from PIL import Image, ImageFilter, ImageStat

from app.schemas.enums import DocumentFormat, LocalQuality

TILE = 64
MAX_TILES = 600
MIN_SHORT_SIDE = 320
MIN_BUSY_TILES = 8
BUSY_STDDEV = 20.0
SOFT_TILE_LOSS = 0.5
SOFT_IMAGE_FRACTION = 0.2
_LAPLACIAN = ImageFilter.Kernel((3, 3), [0, 1, 0, 1, -4, 1, 0, 1, 0], scale=1, offset=128)


@dataclass(frozen=True, slots=True)
class QualityScreen:
    """Counts only. No pixels, coordinates or image content."""

    quality: LocalQuality
    busy_tiles: int = 0
    soft_tiles: int = 0


def _tile_loss(gray: Image.Image, x: int, y: int) -> float | None:
    """Re-blur loss for one tile, measured inside a one-pixel margin."""
    left, top = max(x - 1, 0), max(y - 1, 0)
    region = gray.crop((left, top, min(x + TILE + 1, gray.width), min(y + TILE + 1, gray.height)))
    inner = (x - left, y - top, x - left + TILE, y - top + TILE)
    if ImageStat.Stat(region.crop(inner)).stddev[0] < BUSY_STDDEV:
        return None
    sharp = ImageStat.Stat(region.filter(_LAPLACIAN).crop(inner)).var[0]
    if sharp < 1.0:
        return None
    blurred = ImageStat.Stat(
        region.filter(ImageFilter.BoxBlur(1)).filter(_LAPLACIAN).crop(inner)
    ).var[0]
    return 1.0 - blurred / sharp


def screen_gray(gray: Image.Image) -> QualityScreen:
    if min(gray.size) < MIN_SHORT_SIDE:
        return QualityScreen(LocalQuality.LOW_RESOLUTION)
    columns, rows = gray.width // TILE, gray.height // TILE
    # Sample an even grid so work stays bounded for any permitted image size.
    step = 1
    while (columns // step) * (rows // step) > MAX_TILES:
        step += 1
    busy = soft = 0
    for row in range(0, rows, step):
        for column in range(0, columns, step):
            loss = _tile_loss(gray, column * TILE, row * TILE)
            if loss is None:
                continue
            busy += 1
            soft += loss < SOFT_TILE_LOSS
    if busy < MIN_BUSY_TILES:
        return QualityScreen(LocalQuality.NOT_ASSESSED, busy, soft)
    quality = LocalQuality.SOFT if soft >= SOFT_IMAGE_FRACTION * busy else LocalQuality.ADEQUATE
    return QualityScreen(quality, busy, soft)


def screen_image(content: bytes, fmt: DocumentFormat) -> QualityScreen:
    """Screen bytes that already passed G3 inspection. Any failure is NOT_ASSESSED."""
    if fmt not in (DocumentFormat.PNG, DocumentFormat.JPEG):
        return QualityScreen(LocalQuality.NOT_ASSESSED)
    try:
        with BytesIO(content) as stream, closing(Image.open(stream, formats=[fmt.value])) as image:
            image.load()
            with image.convert("L") as gray:
                return screen_gray(gray)
    except Exception:
        # Decoder details are discarded. The screen can only abstain.
        return QualityScreen(LocalQuality.NOT_ASSESSED)
