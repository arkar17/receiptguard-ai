"""Shared test fixtures.

Every test automatically:

* runs with every case variant of every ReceiptGuard configuration variable
  removed from the process environment (settings names are case-insensitive),
  so the developer's real shell environment cannot leak in;
* runs from an empty temporary working directory, so the project's real
  ``.env`` file is never read;
* has Python-level outbound network access blocked (``socket`` connect, DNS
  lookup), so no test can reach Telegram, Gemini or any other service. This
  does not cover native extensions or child processes; OS-level isolation is
  verified separately (see docs/reports).
"""

from __future__ import annotations

import socket
from pathlib import Path
from typing import Any, NoReturn

import pytest

from tests.env_isolation import remove_settings_env


class NetworkAccessBlockedError(RuntimeError):
    """Raised when a test attempts a network connection."""


def _blocked(*_args: Any, **_kwargs: Any) -> NoReturn:
    raise NetworkAccessBlockedError("Network access is disabled during tests.")


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    remove_settings_env(monkeypatch)
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture(autouse=True)
def block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)
    monkeypatch.setattr(socket, "getaddrinfo", _blocked)
