"""Replay the curated fixture corpus through the deterministic dispatcher.

Each fixture is a real package snapshot frozen with the dispatch result it
produced.  These tests fail whenever that result changes, which is the
point: a behaviour change should be visible as a reviewed diff in
``corpus/*/expected.yaml`` rather than discovered later on live data.

Re-bless with ``./pmtriage corpus --bless`` once a change is confirmed
intentional.
"""

from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

from pmtriage_lib import corpus  # noqa: E402

FIXTURES = corpus.iter_fixtures()
IDS = [os.path.basename(p) for p in FIXTURES]


def test_corpus_is_not_empty():
    """A corpus that quietly disappeared would make every test below vacuous."""
    assert FIXTURES, "no fixtures found in corpus/"


@pytest.mark.parametrize("path", FIXTURES, ids=IDS)
def test_fixture_has_a_golden_file(path):
    _, _, expected = corpus.load_fixture(path)
    assert expected is not None, (
        f"{os.path.basename(path)} has no expected.yaml; run './pmtriage corpus --bless'"
    )


@pytest.mark.parametrize("path", FIXTURES, ids=IDS)
def test_dispatch_matches_golden_file(path):
    facts, builds, expected = corpus.load_fixture(path)
    if expected is None:
        pytest.skip("no golden file")
    package = facts.get("package") or os.path.basename(path)
    assert corpus.dispatch_snapshot(package, facts, builds) == expected


@pytest.mark.parametrize("path", FIXTURES, ids=IDS)
def test_dispatch_is_deterministic(path):
    """Two runs over the same input must agree.

    Task order feeds the report and the golden file, so any set iteration
    leaking into it would make diffs noisy and untrustworthy.
    """
    facts, builds, _ = corpus.load_fixture(path)
    package = facts.get("package") or os.path.basename(path)
    assert corpus.dispatch_snapshot(package, facts, builds) == corpus.dispatch_snapshot(
        package, facts, builds
    )


@pytest.mark.parametrize("path", FIXTURES, ids=IDS)
def test_no_agent_call_is_dispatched_for_a_resolved_task(path):
    """A task carrying a precomputed action must not also carry an instruction."""
    facts, _, expected = corpus.load_fixture(path)
    if expected is None:
        pytest.skip("no golden file")
    for task in expected["tasks"]:
        if task.get("resolved-without-agent"):
            assert "instruction" not in task
            assert task.get("op")


@pytest.mark.parametrize("path", FIXTURES, ids=IDS)
def test_agent_call_count_matches_the_task_list(path):
    facts, _, expected = corpus.load_fixture(path)
    if expected is None:
        pytest.skip("no golden file")
    counted = sum(1 for t in expected["tasks"] if not t.get("resolved-without-agent"))
    assert expected["agent-calls"] == counted


def test_fixtures_are_keyed_by_candidate_version():
    """The same package at two candidate versions is two different fixtures."""
    for path in FIXTURES:
        facts, _, _ = corpus.load_fixture(path)
        version = facts.get("candidate-version")
        if version is None:
            continue
        expected_name = corpus.fixture_name(facts["package"], version)
        assert os.path.basename(path) == expected_name
