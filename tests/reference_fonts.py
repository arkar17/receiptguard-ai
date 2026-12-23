"""Detect the one host on which the pinned synthetic images can be rebuilt exactly."""

import hashlib
import sys
from pathlib import Path

from tools.render_dataset import FONTS


def available() -> bool:
    """True only on macOS with the exact reviewed system fonts (see evaluations/README.md)."""
    return sys.platform == "darwin" and all(
        Path(path).is_file() and hashlib.sha256(Path(path).read_bytes()).hexdigest() == digest
        for path, digest in FONTS.items()
    )
