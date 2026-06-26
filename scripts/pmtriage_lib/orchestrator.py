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
    builds_yaml = f"reports/{package}/builds.yaml"
    report = os.path.relpath(config.report_path(package), config.PROJECT_ROOT)
    action = os.path.relpath(config.action_path(package), config.PROJECT_ROOT)
    return (
        f"Triage '{package}' stuck in Ubuntu proposed-migration. "
        f"All input files are relative to the current directory ({config.PROJECT_ROOT}). "
        f"Read in this order: AGENTS.md, playbook/rules.md, {facts}, "
        f"{builds_yaml} (if it exists — deep facts for missingbuild/FTBFS cases). "
        f"Select the matching playbook case from playbook/ and apply it. "
        f"For NBS/arch-restriction-nbs cases the LP dedupe bug list is already in "
        f"builds.yaml under classification.lp-bugs — do NOT run lpcli yourself. "
        f"Write the human-readable triage to {report} and the structured replayable "
        f"action to {action}. "
        f"Stop at the human gate: do not perform any Launchpad write."
    )


def _build_cmd(backend: str, prompt: str, model: str = "") -> list[str]:
    if backend == "opencode":
        cmd = [OPENCODE_BIN, "run", "--format", "json"]
        if model:
            cmd += ["--model", model]
        return cmd + [prompt]
    # agy: non-interactive print mode; skip permission prompts so it can write files.
    cmd = [AGY_BIN, "--dangerously-skip-permissions", "--print"]
    if model:
        cmd += ["--model", model]
    return cmd + [prompt]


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
    """Wait for the agy agent process to finish."""
    proc.wait()
    status = "exit 0" if proc.returncode == 0 else f"exit {proc.returncode} (ERROR)"
    log(f"agy finished ({status})")  # type: ignore[operator]

def run_orchestrator(
    package: str,
    *,
    model: str = "",
    cwd: str = config.PROJECT_ROOT,
    check: bool = True,
    status: Status | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run the configured orchestrator to triage ``package``."""
    log = resolve(status)
    backend = _backend()
    effective_model = model or config.MODEL
    prompt = build_prompt(package)
    cmd = _build_cmd(backend, prompt, model=effective_model)
    model_tag = f" [{effective_model}]" if effective_model else ""
    log(f"dispatching to {backend}{model_tag}: {cmd[0]} (this may take a while)")
    try:
        if backend == "opencode":
            # opencode: capture stdout to parse JSON token events.
            proc = subprocess.Popen(
                cmd, cwd=cwd, text=True, stdout=subprocess.PIPE, stderr=None
            )
        else:
            # agy: non-interactive print mode — pass stdout through to terminal
            # so the user sees progress; stderr already inherits.
            proc = subprocess.Popen(
                cmd, cwd=cwd, stdout=None, stderr=None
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


def build_debug_build_prompt(package: str, model: str = "") -> str:
    facts = os.path.relpath(config.facts_path(package), config.PROJECT_ROOT)
    builds = f"reports/{package}/builds.yaml"
    skill = "skills/debug-build/SKILL.md"
    verdict = os.path.relpath(config.debug_build_path(package), config.PROJECT_ROOT)
    model_line = f"patch-model: {model}\n" if model else ""
    return (
        f"Run the debug-build skill for '{package}' stuck in Ubuntu proposed-migration. "
        f"All paths are relative to {config.PROJECT_ROOT}. "
        f"Read {skill} for full instructions. "
        f"Inputs: {facts}, {builds}. "
        f"Write your structured verdict YAML (as documented in {skill}) to {verdict}. "
        f"Include a 'patch-model' field set to {model!r} if you produce a patch. "
        f"{model_line}"
        f"Do NOT write report.md or action.yaml — only the debug_build.yaml verdict."
    )


def run_debug_build(
    package: str,
    *,
    model: str = "",
    cwd: str = config.PROJECT_ROOT,
    check: bool = True,
    status: Status | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run the debug-build skill for ``package`` using the patch model."""
    log = resolve(status)
    backend = _backend()
    effective_model = model or config.PATCH_MODEL
    prompt = build_debug_build_prompt(package, model=effective_model)
    cmd = _build_cmd(backend, prompt, model=effective_model)
    model_tag = f" [{effective_model}]" if effective_model else ""
    log(f"running debug-build skill{model_tag} for {package!r}")
    try:
        if backend == "opencode":
            proc = subprocess.Popen(
                cmd, cwd=cwd, text=True, stdout=subprocess.PIPE, stderr=None
            )
        else:
            proc = subprocess.Popen(cmd, cwd=cwd, stdout=None, stderr=None)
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
            f"debug-build skill failed for {package!r} (exit {proc.returncode})"
        )
    return subprocess.CompletedProcess(cmd, proc.returncode)
