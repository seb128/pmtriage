"""Pytest configuration: make the project's scripts/ importable."""

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)


@pytest.fixture(autouse=True)
def _isolate_metrics_cache(tmp_path, monkeypatch):
    """Keep every test out of the developer's real metrics cache.

    Metrics are append-only and not regenerable, so a test that forgets to
    pass an explicit directory would permanently contaminate real history
    with fixture data.  Redirecting the whole suite makes that impossible
    rather than merely discouraged.
    """
    monkeypatch.setenv("PMTRIAGE_METRICS_DIR", str(tmp_path / "metrics"))
