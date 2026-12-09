"""Tests cannot reach the network, and the API starts and answers health offline with OIDC on.

The guard (tests/conftest.py) patches Python's socket module in the test process: connect and
connect_ex beyond the loopback interface, and getaddrinfo and gethostbyname for any host name
other than localhost or the empty host (an address literal needs no DNS and is left to connect).
What it does not cover: clients written in C that open their own sockets or resolve names
themselves (a libpq or libcurl binding, for example), code that calls the raw ``_socket`` module
directly, and subprocesses a test starts, which get a fresh interpreter without the patch.
"""

from __future__ import annotations

import importlib
import socket
import sys

import pytest
from fastapi.testclient import TestClient

from tests.conftest import NameResolutionBlockedError, NetworkBlockedError


def test_a_connection_beyond_loopback_is_refused() -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        with pytest.raises(NetworkBlockedError):
            sock.connect(("192.0.2.10", 443))  # TEST-NET-1: never routed
        with pytest.raises(NetworkBlockedError):
            sock.connect_ex(("192.0.2.10", 443))
    finally:
        sock.close()
    with pytest.raises(NetworkBlockedError):
        socket.create_connection(("192.0.2.10", 443), timeout=1)


def test_a_name_beyond_localhost_is_not_resolved() -> None:
    for name in ("example.com", "api.deepseek.com", "db.internal"):
        with pytest.raises(NameResolutionBlockedError):
            socket.getaddrinfo(name, 443)
        with pytest.raises(socket.gaierror):  # what code written for an offline machine catches
            socket.gethostbyname(name)
    with pytest.raises(NameResolutionBlockedError):
        socket.create_connection(("example.com", 443), timeout=1)


def test_local_names_still_resolve() -> None:
    for host in ("localhost", "127.0.0.1", None):
        assert socket.getaddrinfo(host, 80, type=socket.SOCK_STREAM)
    assert socket.gethostbyname("localhost").startswith("127.")


def test_loopback_stays_reachable() -> None:
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    try:
        client = socket.create_connection(server.getsockname(), timeout=2)
        client.close()
    finally:
        server.close()


def test_the_api_serves_health_offline_with_oidc_configured(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    attempts: list[object] = []
    blocked_connect = socket.socket.connect

    def recording_connect(self, address):  # type: ignore[no-untyped-def]
        attempts.append(address)
        return blocked_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", recording_connect)
    monkeypatch.setenv("EUROGAS_NEXUS_OIDC_ISSUER", "https://idp.example.com/realms/desk")
    monkeypatch.setenv("EUROGAS_NEXUS_OIDC_AUDIENCE", "eurogas-nexus-api")
    monkeypatch.setenv("EUROGAS_NEXUS_OIDC_CLIENT_ID", "eurogas-nexus-desktop")
    monkeypatch.delitem(sys.modules, "apps.api.main", raising=False)

    main = importlib.import_module("apps.api.main")
    response = TestClient(main.app).get("/api/health")

    assert response.status_code == 200, response.text
    assert [address for address in attempts if not str(address).startswith("('127.")] == [], (
        "starting the API or answering health must not reach the identity provider"
    )
