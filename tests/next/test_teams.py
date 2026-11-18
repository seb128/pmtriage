import io
import os

import pytest

from pmtriage import teams

from .conftest import ROOT

SAMPLE = os.path.join(ROOT, "tests", "fixtures", "team_mapping_sample.json")


@pytest.fixture
def serve(monkeypatch):
    """Answer the next download with ``body``, through the module's opener."""

    def set_body(body):
        def urlopen(url, timeout):
            assert timeout > 0
            return io.BytesIO(body)

        monkeypatch.setattr(teams, "_urlopen", urlopen)

    return set_body


def test_loads_the_sample_mapping():
    mapping = teams.load(SAMPLE)
    assert mapping.teams_of("widget") == {"test-team"}
    assert mapping.teams_of("otherpkg") == {"other-team"}
    assert mapping.teams_of("nowhere") == set()
    assert mapping.has_team("test-team")
    assert not mapping.has_team("debcrafters-packages")


def test_unsubscribed_is_never_a_team_of_a_package():
    mapping = teams.parse(b'{"unsubscribed": ["a"], "t": ["a", "b"]}', what="x")
    assert mapping.teams_of("a") == {"t"}
    assert mapping.teams_of("b") == {"t"}


def test_download_parses_the_body(serve):
    serve(b'{"t": ["a"]}')
    mapping = teams.download(sleep=lambda s: None)
    assert mapping.teams_of("a") == {"t"}


@pytest.mark.parametrize(
    "body",
    [
        b"<html><title>Default page for the haproxy-operator charm</title></html>",
        b'["a", "b"]',
        b'{"t": "a"}',
        b'{"t": [1]}',
        b"{}",
        b"\xff\xfe",
    ],
    ids=["html", "list", "not-a-list", "not-names", "empty", "not-utf8"],
)
def test_a_200_that_is_not_the_mapping_is_a_failed_read(serve, body):
    serve(body)
    with pytest.raises(teams.TeamMappingError):
        teams.download(sleep=lambda s: None)


def test_a_network_failure_is_a_failed_read(monkeypatch):
    def urlopen(url, timeout):
        raise ConnectionRefusedError("refused")

    monkeypatch.setattr(teams, "_urlopen", urlopen)
    with pytest.raises(teams.TeamMappingError):
        teams.download(sleep=lambda s: None)


@pytest.mark.parametrize(
    "body",
    [b'{"t": [' + b"9" * 5000 + b"]}", b"[" * 100000 + b"]" * 100000],
    ids=["huge-int", "deep-nesting"],
)
def test_any_decoder_failure_is_a_failed_read(body):
    with pytest.raises(teams.TeamMappingError):
        teams.parse(body, what="x")
