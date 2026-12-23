"""Test helper: remove ReceiptGuard settings variables from the environment.

pydantic-settings matches environment variable names case-insensitively
(``case_sensitive=False``), so ``max_pdf_pages`` or ``Max_Pdf_Pages`` would
configure ``MAX_PDF_PAGES``. Every case variant must therefore be removed.
Values are never read or printed; only names are compared.
"""

from __future__ import annotations

import os

import pytest
from app.config import AppSettings

SETTINGS_ENV_NAMES: frozenset[str] = frozenset(name.upper() for name in AppSettings.model_fields)


def remove_settings_env(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Delete every case variant of every settings variable; return removed names.

    Deletion goes through ``monkeypatch`` so the original environment is restored
    when the test (or ``MonkeyPatch.context()``) ends. Unrelated variables are kept.
    """
    removed = [name for name in list(os.environ) if name.upper() in SETTINGS_ENV_NAMES]
    for name in removed:
        monkeypatch.delenv(name)
    return removed
