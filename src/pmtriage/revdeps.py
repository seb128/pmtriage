"""Reverse dependencies, from ubuntu-dev-tools' ``reverse-depends``
(copied from ``scripts/pmtriage_lib/revdeps.py``, typed).

A hard reverse dependency (``Depends``, ``Build-Depends``) has to be dealt
with before an archive admin removes a binary; a soft one (``Recommends``,
``Suggests``) does not. Only a real answer counts: a failed command,
"Unknown package" or any other output is a ``LookupFailedError``, never
"nothing depends on it".
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable

from .lp_read import LookupFailedError
from .model import Model

TIMEOUT_S = 60

_HARD = {"Reverse-Depends", "Reverse-Build-Depends"}
_SOFT = {"Reverse-Recommends", "Reverse-Suggests"}
_NONE = "No reverse dependencies found"


class ReverseDependencies(Model):
    """One ``reverse-depends`` query: the command, its output verbatim, and
    the packages it names."""

    command: str
    output: str
    hard: list[str]
    soft: list[str]


def run_command(cmd: list[str]) -> str:
    """The command's output; its stderr when stdout is empty, because
    ``reverse-depends`` reports conditions such as "Package not published
    in specified release" there. A command that could not run, or exited
    non-zero, raises ``LookupFailedError`` whatever it wrote: no output of
    a failed command is an answer ("No reverse dependencies found" exits 0)."""
    command = " ".join(cmd)
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT_S)
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise LookupFailedError(f"{command}: failed to run: {exc}") from exc
    if result.returncode != 0:
        raise LookupFailedError(
            f"{command}: exit status {result.returncode}: {result.stderr.strip()[:200]}"
        )
    return result.stdout.strip() or result.stderr.strip()


def _parse(raw: str) -> tuple[list[str], list[str]] | None:
    """(hard, soft) package names; None when ``raw`` is no answer."""
    hard: set[str] = set()
    soft: set[str] = set()
    current: set[str] | None = None
    answered = _NONE in raw
    for line in raw.splitlines():
        stripped = line.rstrip()
        if stripped in _HARD:
            current, answered = hard, True
        elif stripped in _SOFT:
            current, answered = soft, True
        elif stripped.startswith("* ") and current is not None:
            # The name is the token before any "[arch]" or "(for binary)".
            name = stripped[2:].split("[")[0].split("(")[0].strip()
            if name:
                current.add(name)
    return (sorted(hard), sorted(soft)) if answered else None


def query(
    source: str,
    series: str,
    *,
    architecture: str | None = None,
    build: bool = False,
    run: Callable[[list[str]], str] = run_command,
) -> ReverseDependencies:
    """Who depends on the binaries of ``source`` in ``series`` (its release
    pocket): at run time on ``architecture``, or with ``build`` at build
    time. ``src:`` is required: a bare name is looked up as a binary."""
    cmd = ["reverse-depends", "-r", series]
    if build:
        cmd.append("-b")
    elif architecture is not None:
        cmd += ["-a", architecture]
    cmd.append(f"src:{source}")
    output = run(cmd).strip()
    parsed = _parse(output)
    command = " ".join(cmd)
    if parsed is None:
        raise LookupFailedError(f"{command}: no answer ({output[:200] or 'no output'})")
    hard, soft = parsed
    return ReverseDependencies(command=command, output=output, hard=hard, soft=soft)
