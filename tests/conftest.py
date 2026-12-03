"""Pytest configuration for the new system: make ``src/`` importable, and
keep every test out of the real state store."""

import os
import socket
import sys
import urllib.error

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


@pytest.fixture(autouse=True)
def _isolate_state_dir(tmp_path, monkeypatch):
    """The store holds history that cannot be regenerated: a test that
    forgets ``--state-dir`` must land in its own temporary directory, never
    in ``~/.cache/pmtriage/state``."""
    monkeypatch.setenv("PMTRIAGE_STATE_DIR", str(tmp_path / "isolated-state"))
    monkeypatch.setenv("HOME", str(tmp_path / "isolated-home"))


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """No test reaches the network: an outbound connection fails the test at
    once. ``pytest.fail`` raises a ``BaseException``, so a client that
    retries on ``Exception`` cannot swallow it. Unix sockets pass through."""
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def refuse(address):
        pytest.fail(f"test tried to reach the network: {address!r}", pytrace=True)

    def connect(self, address):
        if self.family == socket.AF_UNIX:
            return real_connect(self, address)
        refuse(address)

    def connect_ex(self, address):
        if self.family == socket.AF_UNIX:
            return real_connect_ex(self, address)
        refuse(address)

    def create_connection(address, *args, **kwargs):
        refuse(address)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    monkeypatch.setattr(socket, "create_connection", create_connection)


@pytest.fixture(autouse=True)
def _no_team_mapping_download(monkeypatch):
    """No test reads the live team mapping: a download fails as a failed read."""
    from pmtriage import teams

    def offline(url, timeout):
        raise urllib.error.HTTPError(url, 404, "network disabled in tests", {}, None)

    monkeypatch.setattr(teams, "_urlopen", offline)


@pytest.fixture(autouse=True)
def _no_archive_download(monkeypatch):
    """No test reads the live archive indexes: a download fails as a failed read."""
    from pmtriage import archive

    def offline(url, timeout):
        raise urllib.error.HTTPError(url, 404, "network disabled in tests", {}, None)

    monkeypatch.setattr(archive, "_urlopen", offline)
