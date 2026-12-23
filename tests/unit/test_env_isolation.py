"""Regression tests for G1.1-R1 finding R-02 (case-insensitive env isolation).

Variable values below are synthetic. On macOS and Linux, environment variable
names are case-sensitive, so several case variants can coexist.
"""

from __future__ import annotations

import os

import pytest
from app.config import AppSettings

from tests.env_isolation import SETTINGS_ENV_NAMES, remove_settings_env

VARIANTS = {
    "MAX_PDF_PAGES": "2",
    "max_pdf_pages": "7",
    "Max_Pdf_Pages": "9",
    "log_level": "debug",
    "App_Env": "production",
}
UNRELATED = "RECEIPTGUARD_UNRELATED_TEST_VARIABLE"


def test_autouse_fixture_left_no_settings_variables() -> None:
    """Holds even when the suite runs under deliberate env pollution."""
    assert [name for name in os.environ if name.upper() in SETTINGS_ENV_NAMES] == []
    assert AppSettings() == AppSettings(_env_file=None)
    assert AppSettings().max_pdf_pages == 5


def test_lower_and_mixed_case_variables_are_honoured_by_settings() -> None:
    """Precondition proving why isolation must be case-insensitive."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("max_pdf_pages", "7")
        mp.setenv("Log_Level", "debug")
        settings = AppSettings()
    assert settings.max_pdf_pages == 7
    assert settings.log_level == "DEBUG"


def test_remove_settings_env_removes_every_case_variant_and_restores() -> None:
    with pytest.MonkeyPatch.context() as outer:
        for name, value in VARIANTS.items():
            outer.setenv(name, value)
        outer.setenv(UNRELATED, "keep-me")

        with pytest.MonkeyPatch.context() as inner:
            removed = remove_settings_env(inner)

            assert sorted(removed) == sorted(VARIANTS)
            assert not any(name in os.environ for name in VARIANTS)
            assert os.environ[UNRELATED] == "keep-me"
            settings = AppSettings()
            assert settings.max_pdf_pages == 5
            assert settings.log_level == "INFO"
            assert settings.app_env == "development"

        # Leaving the monkeypatch context restores the original variables.
        assert {name: os.environ.get(name) for name in VARIANTS} == VARIANTS
        assert os.environ[UNRELATED] == "keep-me"

    assert not any(name in os.environ for name in [*VARIANTS, UNRELATED])
