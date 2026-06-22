"""Deterministic build-log error-signature matcher (escalation-ladder tier 1).

Once ``builds.classify_builds`` confirms a genuine FTBFS, this module labels
*why* the build failed by running a small ordered table of regex signatures over
a trimmed build log. It is fast, free, reproducible, and unit-testable against
log fixtures.

When no signature matches (``unknown``), the orchestrator may delegate the
trimmed log to a build-log diagnosis sub-agent (clean context) — that LLM
fallback is documented in ``playbook/ftbfs.md`` and not implemented here. The
label is never required to *file*: an FTBFS bug can always be filed with the
build-log links; the label just enriches the bug body and lets new signatures
accrete over time (the feedback loop).
"""

from __future__ import annotations

import gzip
import os
import re
import urllib.request
from typing import Any

# Ordered (label, pattern, confidence). First/strongest match wins. Patterns are
# matched case-insensitively against the trimmed log tail. Order matters: more
# specific failure classes come before generic ones (e.g. a compiler ``error:``).
SIGNATURES: list[tuple[str, str, float]] = [
    (
        "testsuite-failure",
        r"dh_auto_test|make(\[\d+\])?:\s.*\bError\b.*\bcheck\b|"
        r"\bFAILED\b.*\btests?\b|Test(s)? failed|assert(ion)? failed",
        0.8,
    ),
    (
        "unmet-build-dependency",
        r"Unmet build dependencies|but it is not (installable|going to be installed)|"
        r"E:\s+Unable to (correct problems|locate package)",
        0.9,
    ),
    (
        "dpkg-gensymbols-mismatch",
        r"dpkg-gensymbols:\s*(error|warning):|symbols? file.*doesn't match|"
        r"some symbols or patterns disappeared",
        0.9,
    ),
    (
        "dh-missing-files",
        r"dh_missing.*(not installed|files in debian/tmp)|"
        r"dh_install:.*missing files|cannot copy.*No such file",
        0.85,
    ),
    (
        "missing-library-or-header",
        r"cannot find -l\S+|fatal error:\s.*\.h: No such file|"
        r"No such file or directory.*\.(so|h)\b",
        0.85,
    ),
    (
        "configure-error",
        r"configure:\s*error:|meson\.build:.*ERROR|CMake Error",
        0.8,
    ),
    (
        "compiler-error",
        r"\berror:\s|fatal error:|internal compiler error",
        0.6,
    ),
]

_COMPILED = [(label, re.compile(pat, re.IGNORECASE), conf) for label, pat, conf in SIGNATURES]

# Matcher labels that mean the *candidate's own source is probably fine* — the
# build failed for an external reason — so they are NOT a reportable code FTBFS.
# An unmet build-dependency build is really waiting on its (uninstallable)
# build-deps, not a regression to file against this package.
NON_CODE_FTBFS_LABELS = frozenset({"unmet-build-dependency"})

# "Depends: cargo but it is not going to be installed" -> "cargo".
_UNMET_DEP_RE = re.compile(
    r"Depends:\s*(?P<pkg>[a-z0-9][a-z0-9.+-]*)", re.IGNORECASE
)


def fetch_log(url: str, dest: str | None = None) -> str:
    """Download a (possibly gzipped) build log; cache to ``dest`` when given."""
    if dest and os.path.exists(dest) and os.path.getsize(dest) > 0:
        with open(dest, "r", errors="replace") as handle:
            return handle.read()

    with urllib.request.urlopen(url) as response:  # noqa: S310 - trusted LP URL
        raw = response.read()
    try:
        text = gzip.decompress(raw).decode("utf-8", errors="replace")
    except (OSError, EOFError):
        text = raw.decode("utf-8", errors="replace")

    if dest:
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "w") as handle:
            handle.write(text)
    return text


def trim(log: str, max_lines: int = 500, context: int = 150) -> str:
    """Return the failure-relevant slice of a build log.

    Build logs end with launchpad-buildd **teardown** noise (build summary,
    ``scan-for-processes`` …) that comes *after* the actual error, so naively
    keeping the last N lines misses the root cause. Instead we locate the
    definitive failure *conclusion* (``dpkg-buildpackage: error`` / ``E: Build
    failure``) and return a window ending just after it and reaching ``context``
    lines back to capture the root cause (the ``make: *** Error`` /
    ``dh_auto_test: error`` etc. that sit just above the conclusion).
    """
    lines = log.splitlines()
    tail = lines[-max_lines:]
    conclusion = re.compile(
        r"dpkg-buildpackage: error|E: Build failure|Build killed", re.IGNORECASE
    )
    end_idx = None
    for i in range(len(tail) - 1, -1, -1):
        if conclusion.search(tail[i]):
            end_idx = i
            break
    if end_idx is None:
        return "\n".join(tail)
    start = max(0, end_idx - context)
    end = min(len(tail), end_idx + 5)
    return "\n".join(tail[start:end])


def classify_log(text: str) -> dict[str, Any]:
    """Label why a build failed. Returns ``label``, ``confidence``, ``evidence``.

    No signature match -> ``{"label": "unknown", "confidence": 0.0}`` (the cue to
    escalate to the LLM build-log diagnosis sub-agent).
    """
    for label, pattern, confidence in _COMPILED:
        match = pattern.search(text)
        if match:
            line = _evidence_line(text, match.start())
            return {"label": label, "confidence": confidence, "evidence": line}
    return {"label": "unknown", "confidence": 0.0, "evidence": None}


def diagnose_url(url: str, *, fetcher: Any = fetch_log) -> dict[str, Any]:
    """Fetch, trim, and classify a single build log. Network/parse errors -> unknown."""
    try:
        text = trim(fetcher(url))
    except Exception:  # noqa: BLE001 - a fetch failure must not break prep
        return {"label": "unknown", "confidence": 0.0, "evidence": None}
    return classify_log(text)


def diagnose_failures(
    buildlog_urls: dict[str, str],
    arches: list[str],
    *,
    fetcher: Any = fetch_log,
) -> dict[str, Any]:
    """Diagnose the failing build logs for ``arches`` (the regressing ones).

    Tier-1 deterministic diagnosis: runs the signature matcher over each arch's
    build log and returns a structured block. The *headline* (``label`` /
    ``confidence`` / ``evidence``) is the strongest per-arch match (highest
    confidence, breaking ties toward a known label over ``unknown``), so the
    orchestrator can drop it straight into the bug body instead of inventing one.
    A headline ``unknown`` is the cue to escalate to the LLM diagnosis sub-agent.
    """
    per_arch: dict[str, dict[str, Any]] = {}
    for arch in arches:
        url = buildlog_urls.get(arch)
        if not url:
            continue
        per_arch[arch] = diagnose_url(url, fetcher=fetcher)

    headline = {"label": "unknown", "confidence": 0.0, "evidence": None}
    for result in per_arch.values():
        better_conf = result["confidence"] > headline["confidence"]
        breaks_unknown = (
            headline["label"] == "unknown" and result["label"] != "unknown"
        )
        if better_conf or breaks_unknown:
            headline = result

    return {**headline, "per-arch": per_arch}


def extract_unmet_build_deps(diagnosis: dict[str, Any]) -> list[str]:
    """Uninstallable build-dependency package names from an unmet-dep diagnosis.

    Scans the headline + per-arch evidence lines (e.g. ``Depends: cargo but it is
    not going to be installed``) and returns sorted, unique package names. This is
    what makes the ``nothing-to-do`` (build-dependency-wait) report actionable —
    and seeds the future installability-watcher feature.
    """
    lines: list[str] = []
    if diagnosis.get("evidence"):
        lines.append(diagnosis["evidence"])
    for result in (diagnosis.get("per-arch") or {}).values():
        if result.get("evidence"):
            lines.append(result["evidence"])

    deps: set[str] = set()
    for line in lines:
        for match in _UNMET_DEP_RE.finditer(line):
            deps.add(match.group("pkg"))
    return sorted(deps)


def _evidence_line(text: str, pos: int) -> str:
    """Return the full log line containing ``pos`` (for the bug body / report)."""
    start = text.rfind("\n", 0, pos) + 1
    end = text.find("\n", pos)
    if end == -1:
        end = len(text)
    return text[start:end].strip()
