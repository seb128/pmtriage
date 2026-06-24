"""Invoke the AI orchestrator for one package.

The wrapper does deterministic prep, then hands off to an AI CLI (opencode by
default, or ``agy`` when ``PMTRIAGE_ORCHESTRATOR=agy``), which reads the
standing instructions in ``AGENTS.md``, classifies the package against the
playbook, and writes ``report.md`` + ``action.yaml``.

Select the backend via the ``PMTRIAGE_ORCHESTRATOR`` environment variable:

  PMTRIAGE_ORCHESTRATOR=opencode   (default) opencode run --format json
  PMTRIAGE_ORCHESTRATOR=agy        agy --print --dangerously-skip-permissions

Tests stub this module's functions.
"""

from __future__ import annotations

import json
import os
import subprocess

from . import config
from .status import Status, resolve

OPENCODE_BIN = "opencode"
AGY_BIN = "agy"

_BACKENDS = {"opencode", "agy"}


def _backend() -> str:
    val = os.environ.get("PMTRIAGE_ORCHESTRATOR", "opencode").lower()
    if val not in _BACKENDS:
        raise OrchestratorError(
            f"unknown PMTRIAGE_ORCHESTRATOR {val!r}; supported: {', '.join(sorted(_BACKENDS))}"
        )
    return val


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


def _build_cmd(backend: str, prompt: str) -> list[str]:
    if backend == "opencode":
        return [OPENCODE_BIN, "run", "--format", "json", prompt]
    # agy: non-interactive print mode; skip permission prompts so it can write files
    return [AGY_BIN, "--print", "--dangerously-skip-permissions", prompt]


def _parse_opencode_output(proc: subprocess.Popen[str], log: object) -> None:
    """Stream opencode JSON events and log token stats on completion."""
    in_tok = out_tok = reason_tok = cache_read = cache_write = 0
    cost = 0.0
    assert proc.stdout is not None
    for raw in proc.stdout:
        raw = raw.strip()
        if not raw:
            continue
        try:
            event = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if event.get("type") == "step_finish":
            part = event.get("part", {})
            t = part.get("tokens", {})
            in_tok += t.get("input", 0)
            out_tok += t.get("output", 0)
            reason_tok += t.get("reasoning", 0)
            c = t.get("cache", {})
            cache_read += c.get("read", 0)
            cache_write += c.get("write", 0)
            cost += part.get("cost", 0.0)

    proc.wait()

    parts = [f"in={in_tok:,}", f"out={out_tok:,}"]
    if reason_tok:
        parts.append(f"reasoning={reason_tok:,}")
    if cache_read:
        parts.append(f"cache_read={cache_read:,}")
    generated = in_tok + out_tok + reason_tok
    parts.append(f"generated={generated:,}")
    processed = generated + cache_read + cache_write
    if processed != generated:
        parts.append(f"processed={processed:,}")
    parts.append(f"cost=${cost:.4f}")
    log(f"opencode finished (exit {proc.returncode}) — tokens: {', '.join(parts)}")  # type: ignore[operator]


def _drain_agy_output(proc: subprocess.Popen[str], log: object) -> None:
    """Drain agy stdout (plain text) and wait for the process."""
    assert proc.stdout is not None
    for _ in proc.stdout:
        pass  # agy writes its progress/output to stdout; discard here
    proc.wait()
    log(f"agy finished (exit {proc.returncode})")  # type: ignore[operator]


def run_orchestrator(
    package: str,
    *,
    cwd: str = config.PROJECT_ROOT,
    check: bool = True,
    status: Status | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run the configured orchestrator to triage ``package``."""
    log = resolve(status)
    backend = _backend()
    prompt = build_prompt(package)
    cmd = _build_cmd(backend, prompt)
    log(f"dispatching to {backend}: {cmd[0]} (this may take a while)")
    try:
        proc = subprocess.Popen(
            cmd, cwd=cwd, text=True, stdout=subprocess.PIPE, stderr=None
        )
    except FileNotFoundError as exc:
        raise OrchestratorError(
            f"{backend} command not found: {cmd[0]!r}. Is {backend} installed?"
        ) from exc

    if backend == "opencode":
        _parse_opencode_output(proc, log)
    else:
        _drain_agy_output(proc, log)

    if check and proc.returncode != 0:
        raise OrchestratorError(
            f"orchestrator failed for {package!r} (exit {proc.returncode})"
        )
    return subprocess.CompletedProcess(cmd, proc.returncode)
