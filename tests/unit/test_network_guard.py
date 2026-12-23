"""Proves the autouse network guard in tests/conftest.py is active."""

from __future__ import annotations

import socket

import pytest


def test_outbound_connections_are_blocked() -> None:
    with pytest.raises(RuntimeError, match="Network access is disabled"):
        socket.create_connection(("api.telegram.org", 443), timeout=1)


def test_dns_resolution_is_blocked() -> None:
    with pytest.raises(RuntimeError, match="Network access is disabled"):
        socket.getaddrinfo("generativelanguage.googleapis.com", 443)


def test_raw_socket_connect_is_blocked() -> None:
    with (
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock,
        pytest.raises(RuntimeError, match="Network access is disabled"),
    ):
        sock.connect(("192.0.2.1", 443))  # TEST-NET-1, never routable
