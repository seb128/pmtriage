"""Reverse-dependency lookups for archive-admin removal bugs.

Runs ``reverse-depends`` for a package and parses the output into structured
data that the orchestrator can embed verbatim in bug reports.  Two queries are
performed:

  reverse-depends -r <series> <pkg>           — runtime reverse-deps
  reverse-depends -r <series> -b <pkg>        — build reverse-deps

The parsed result distinguishes hard ``Depends`` / ``Build-Depends`` (which
need investigation before the old binaries can be removed) from
``Recommends``/``Suggests`` (which are fine — removing the binary is safe
without touching them).
"""

from __future__ import annotations

import subprocess
from typing import Any

# Section headings that the reverse-depends tool emits.
_DEPENDS_SECTIONS = {"Reverse-Depends"}
_RECOMMENDS_SECTIONS = {"Reverse-Recommends"}
_SUGGESTS_SECTIONS = {"Reverse-Suggests"}
_BUILD_SECTIONS = {"Reverse-Build-Depends"}

_KNOWN_SECTIONS = _DEPENDS_SECTIONS | _RECOMMENDS_SECTIONS | _SUGGESTS_SECTIONS | _BUILD_SECTIONS


def _run(cmd: list[str]) -> str:
    """Run *cmd* and return its output; stderr is appended when stdout is empty.

    ``reverse-depends`` reports conditions such as "Package not published in
    specified release" on stderr, and those belong in the bug body verbatim.
    """
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        return (result.stdout.strip() or result.stderr.strip())
    except (subprocess.TimeoutExpired, OSError):
        return ""


def _parse_output(raw: str) -> dict[str, list[str]]:
    """Parse ``reverse-depends`` output into per-section package lists.

    Returns a dict with keys ``depends``, ``recommends``, ``suggests``,
    ``build-depends``, each a sorted list of package names.
    """
    result: dict[str, list[str]] = {
        "depends": [],
        "recommends": [],
        "suggests": [],
        "build-depends": [],
    }
    current: str | None = None
    for line in raw.splitlines():
        # Detect section headings (followed by a separator line of = chars).
        stripped = line.rstrip()
        if stripped in _DEPENDS_SECTIONS:
            current = "depends"
        elif stripped in _RECOMMENDS_SECTIONS:
            current = "recommends"
        elif stripped in _SUGGESTS_SECTIONS:
            current = "suggests"
        elif stripped in _BUILD_SECTIONS:
            current = "build-depends"
        elif stripped.startswith("* ") and current is not None:
            # Extract the package name: the token before any "[" or "(" qualifier.
            name = stripped[2:].split("[")[0].split("(")[0].strip()
            if name and name not in result[current]:
                result[current].append(name)
    for key in result:
        result[key].sort()
    return result


def fetch_reverse_depends(pkg: str, series: str, arch: str | None = None) -> dict[str, Any]:
    """Return structured reverse-dependency data for *pkg* in *series*.

    When *arch* is given (e.g. ``"armhf"``), the runtime query is scoped to
    that architecture with ``-a <arch>``.  This is important for NBS removal
    bugs: we want to know what depends on the binary on the *excluded* arch,
    not on all arches.  The build-depends query is always arch-independent.

    Returns a dict::

        {
            "runtime": {
                "command": "reverse-depends -r <series> [-a <arch>] <pkg>",
                "raw": "<raw output>",
                "depends": [...],
                "recommends": [...],
                "suggests": [...],
            },
            "build": {
                "command": "reverse-depends -r <series> -b <pkg>",
                "raw": "<raw output>",
                "build-depends": [...],
            },
            "has-strong-dependents": bool,   # True if depends or build-depends non-empty
        }
    """
    # ``src:`` is required: a bare source name is looked up as a *binary*,
    # and for a source with no same-named binary the service answers
    # "Unknown package" -- which used to parse as "no reverse dependencies"
    # and made any such source look safe to remove.
    target = pkg if pkg.startswith("src:") else f"src:{pkg}"
    runtime_args = ["reverse-depends", "-r", series]
    if arch:
        runtime_args += ["-a", arch]
    runtime_args.append(target)
    runtime_cmd = " ".join(runtime_args)

    build_args = ["reverse-depends", "-r", series, "-b", target]
    build_cmd = " ".join(build_args)
    runtime_raw = _run(runtime_args)
    build_raw = _run(build_args)

    runtime_parsed = _parse_output(runtime_raw)
    build_parsed = _parse_output(build_raw)

    has_strong = bool(runtime_parsed["depends"] or build_parsed["build-depends"])
    # Only a positive answer counts as clean; a failed or unknown lookup
    # must never read as "nothing depends on it".
    known = _answered(runtime_raw) and _answered(build_raw)

    return {
        "runtime": {
            "command": runtime_cmd,
            "raw": runtime_raw,
            "depends": runtime_parsed["depends"],
            "recommends": runtime_parsed["recommends"],
            "suggests": runtime_parsed["suggests"],
        },
        "build": {
            "command": build_cmd,
            "raw": build_raw,
            "build-depends": build_parsed["build-depends"],
        },
        "has-strong-dependents": has_strong,
        "lookup-ok": known,
        "clean": known and not has_strong,
        # Only in -proposed: nothing in the release pocket can depend on it.
        "not-in-release": _NOT_IN_RELEASE in runtime_raw.lower(),
    }


_NOT_IN_RELEASE = "not published in specified release"


def _answered(raw: str) -> bool:
    """True if ``raw`` is a real answer: sections, or an explicit "none found"."""
    if not raw or "unknown package" in raw.lower():
        return False
    return "No reverse dependencies found" in raw or any(
        line.rstrip() in _KNOWN_SECTIONS for line in raw.splitlines()
    )
