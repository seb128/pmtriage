"""The autouse guard in conftest.py fails any test that opens an outbound
connection, and leaves Unix sockets alone."""

import socket

import pytest

# TEST-NET-1 (RFC 5737): never routed, so a missing guard cannot leak a read.
UNROUTABLE = ("192.0.2.1", 9)


def test_create_connection_fails_the_test():
    with pytest.raises(pytest.fail.Exception, match="network"):
        socket.create_connection(UNROUTABLE, timeout=0.01)


def test_inet_connect_fails_the_test():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(0.01)
    try:
        with pytest.raises(pytest.fail.Exception, match="network"):
            s.connect(UNROUTABLE)
        with pytest.raises(pytest.fail.Exception, match="network"):
            s.connect_ex(UNROUTABLE)
    finally:
        s.close()


def test_guard_is_not_caught_by_except_exception():
    """Clients that retry on any Exception must not swallow the failure."""
    with pytest.raises(pytest.fail.Exception):
        try:
            socket.create_connection(UNROUTABLE, timeout=0.01)
        except Exception:
            pass


def test_unix_sockets_still_connect(tmp_path):
    path = str(tmp_path / "sock")
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(path)
    server.listen(1)
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        client.connect(path)
        conn, _ = server.accept()
        client.sendall(b"ok")
        assert conn.recv(2) == b"ok"
        conn.close()
    finally:
        client.close()
        server.close()
