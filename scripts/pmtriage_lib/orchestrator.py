"""Invoke the opencode orchestrator for one package.

The wrapper does deterministic prep, then hands off to ``opencode``, which reads
the standing instructions in ``AGENTS.md``, classifies the package against the
playbook, and writes ``report.md`` + ``action.yaml``. The whole tool (prep and
opencode) runs in one place — the dev system or the Workshop container — so
opencode is invoked directly; tests stub this module's functions.
"""

from __future__ import annotations

import os
import subprocess

from . import config
from .status import Status, resolve

OPENCODE_BIN = "opencode"


class OrchestratorError(RuntimeError):
    """Raised when the orchestrator cannot be invoked."""


def build_prompt(package: str) -> str:
    facts = os.path.relpath(config.facts_path(package), config.PROJECT_ROOT)
    report = os.path.relpath(config.report_path(package), config.PROJECT_ROOT)
    action = os.path.relpath(config.action_path(package), config.PROJECT_ROOT)
    return (
        f"Triage the package '{package}' stuck in Ubuntu proposed-migration. "
        f"Read its base facts at {facts} (and the deep facts in "
        f"reports/{package}/builds.yaml if present, for missing-build/FTBFS cases) "
        f"and classify the blockage against the cases in playbook/ (apply "
        f"playbook/rules.md). "
        f"Write a human-readable triage to {report} and a structured, replayable "
        f"action to {action}. Stop at the human gate: do not perform any Launchpad "
        f"write. Follow the standing instructions in AGENTS.md."
    )


def run_orchestrator(
    package: str,
    *,
    cwd: str = config.PROJECT_ROOT,
    check: bool = True,
    status: Status | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run opencode to triage ``package``. Artifacts are written under reports/."""
    log = resolve(status)
    cmd = [OPENCODE_BIN, "run", build_prompt(package)]
    log(f"dispatching to opencode: {OPENCODE_BIN} run (this may take a while)")
    try:
        proc = subprocess.run(cmd, cwd=cwd, text=True, check=False)
    except FileNotFoundError as exc:
        raise OrchestratorError(
            f"opencode command not found: {cmd[0]!r}. Is opencode installed?"
        ) from exc
    if check and proc.returncode != 0:
        raise OrchestratorError(
            f"orchestrator failed for {package!r} (exit {proc.returncode})"
        )
    log(f"opencode finished (exit {proc.returncode})")
    return proc
