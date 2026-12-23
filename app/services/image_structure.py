"""Bound container traversal and identify standard metadata carriers without parsing values."""

import re
from dataclasses import dataclass
from zlib import crc32, decompressobj

from app.errors import ProcessingError, ProcessingErrorCode

_MAX_RECORDS = 4096
_MAX_AUX_BYTES = 2 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class MetadataPresence:
    """Presence of standard top-level carriers only, irrespective of payload validity."""

    exif: bool
    xmp: bool
    icc: bool
    text: bool


def _require(condition: bool) -> None:
    if not condition:
        raise ProcessingError(ProcessingErrorCode.INVALID_DOCUMENT)


def inspect_png(data: bytes) -> MetadataPresence:
    # Pillow verify stops at IEND without checking its CRC. It may also fall
    # back to a static frame for malformed APNG. Check framing independently.
    pos = 8
    aux = compressed = 0
    palette = False
    seen_data = finished_data = text = xmp = exif = icc = False
    view = memoryview(data)
    for index in range(_MAX_RECORDS):
        length = int.from_bytes(data[pos : pos + 4])
        tag = data[pos + 4 : pos + 8]
        start = pos + 8
        end = start + length
        _require(end + 4 <= len(data) and tag.isalpha())
        _require(crc32(view[pos + 4 : end]) == int.from_bytes(data[end : end + 4]))
        _require((index == 0) == (tag == b"IHDR"))
        if tag == b"IHDR":
            _require(length == 13)
            _require(data[26:28] == bytes(2) and data[28] in (0, 1))
        elif tag == b"IEND":
            _require(seen_data and length == 0 and end + 4 == len(data))
            return MetadataPresence(exif, xmp, icc, text)
        elif tag in (b"acTL", b"fcTL", b"fdAT"):
            raise ProcessingError(ProcessingErrorCode.UNSUPPORTED_FILE)
        elif tag == b"IDAT":
            _require(not finished_data and (data[25] != 3 or palette))
            seen_data = True
        else:
            finished_data = seen_data
            if tag == b"PLTE":
                _require(not palette and not seen_data and data[25] not in (0, 4))
                _require(0 < length <= 768 and length % 3 == 0)
                palette = True
            else:
                _require(tag[:1].islower())
            aux += length
            _require(aux <= _MAX_AUX_BYTES)
            if tag in (b"iCCP", b"iTXt", b"zTXt"):
                # Count even uncompressed iTXt against this secondary budget.
                compressed += 1
                _require(compressed <= 8)
            if tag in (b"tEXt", b"iTXt", b"zTXt"):
                text = True
                xmp |= data.startswith(b"XML:com.adobe.xmp\0", start, end)
            exif |= tag == b"eXIf"
            icc |= tag == b"iCCP"
        pos = end + 4
    raise ProcessingError(ProcessingErrorCode.INVALID_DOCUMENT)


def check_png_stream(data: bytes, width: int, height: int) -> None:
    """Check zlib termination even when Pillow stops after the last pixel row.

    Run only after container and dimension validation. Bound both input and
    output slices. Allow 16-bit RGBA plus filter bytes for seven Adam7 passes.
    """
    remaining = (8 * width + 7) * height
    decoder = decompressobj()
    pos = 8
    block = 65536
    while pos < len(data):
        start = pos + 8
        end = start + int.from_bytes(data[pos : pos + 4])
        if data[pos + 4 : start] == b"IDAT":
            for offset in range(start, end, block):
                part = data[offset : min(offset + block, end)]
                while part:
                    remaining -= len(decoder.decompress(part, block))
                    _require(remaining >= 0 and not decoder.unused_data)
                    part = decoder.unconsumed_tail
        pos = end + 4
    _require(decoder.eof)


# Skip stuffed bytes and restart markers within entropy-coded data.
_NEXT_MARKER = re.compile(rb"\xff[^\x00\xff\xd0-\xd7]")


def inspect_jpeg(data: bytes) -> MetadataPresence:
    # A suffix check alone would accept concatenated images. Walk segment
    # lengths so an EOI inside a thumbnail or comment cannot end the image.
    pos = 2
    aux = 0
    scans = 0
    text = xmp = exif = icc = False
    for _ in range(_MAX_RECORDS):
        _require(data[pos : pos + 1] == b"\xff")
        while pos < len(data) and data[pos] == 0xFF:
            pos += 1
        _require(pos < len(data))
        marker = data[pos]
        pos += 1
        if marker == 0xD9:
            _require(scans > 0 and pos == len(data))
            return MetadataPresence(exif, xmp, icc, text)
        _require(marker >= 0xC0 and not 0xD0 <= marker <= 0xD8)
        length = int.from_bytes(data[pos : pos + 2])
        start, end = pos + 2, pos + length
        _require(length >= 2 and end <= len(data))
        if 0xE0 <= marker <= 0xEF or marker == 0xFE:
            aux += length
            _require(aux <= _MAX_AUX_BYTES)
            if marker == 0xE1:
                exif |= data.startswith(b"Exif\0\0", start, end)
                xmp |= data.startswith(
                    (b"http://ns.adobe.com/xap/1.0/\0", b"http://ns.adobe.com/xmp/extension/\0"),
                    start,
                    end,
                )
            elif marker == 0xE2:
                if data.startswith(b"MPF\0", start, end):
                    raise ProcessingError(ProcessingErrorCode.UNSUPPORTED_FILE)
                icc |= data.startswith(b"ICC_PROFILE\0", start, end)
            text |= marker == 0xFE
        pos = end
        if marker == 0xDA:
            scans += 1
            _require(scans <= 64)
            match = _NEXT_MARKER.search(data, end)
            if match is None or match.start() == end:
                raise ProcessingError(ProcessingErrorCode.INVALID_DOCUMENT)
            pos = match.start()
    raise ProcessingError(ProcessingErrorCode.INVALID_DOCUMENT)
