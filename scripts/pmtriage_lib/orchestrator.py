"""Invoke the AI orchestrator for one package using a Python Dispatcher.

This module parses the base facts and determines which independent issues
need to be investigated. It then invokes the agent (via ``opencode``)
sequentially for each issue, explicitly asking it to run the appropriate
skill, and aggregates the resulting actions.
"""

from __future__ import annotations

import os
import re
import subprocess
from typing import Any

import yaml

from . import config
from .status import Status, resolve

OPENCODE_BIN = "opencode"


class OrchestratorError(RuntimeError):
    """Raised when the orchestrator fails."""


def build_cmd(prompt: str, model: str = "") -> list[str]:
    """Return the ``opencode`` command line for ``prompt``.

    ``--auto`` auto-approves permissions: the skills need to read the report
    files and shell out to ``lpcli``, and the run is non-interactive so there
    is nobody to answer a prompt. Writes to Launchpad still go through the
    human gate in ``pmtriage execute``, never through the agent.
    """
    cmd = [OPENCODE_BIN, "run", "--auto"]
    if model:
        cmd += ["--model", model]
    cmd.append(prompt)
    return cmd


def _extract_yaml(text: str) -> tuple[dict[str, Any], str]:
    """Extract a YAML block from the agent's text response and return (action, remaining_text)."""
    # Look for a yaml code block
    match = re.search(r"```(?:yaml)?\n(.*?)\n```", text, re.DOTALL)
    cleaned_text = text
    if match:
        content = match.group(1)
        # Remove the yaml block from the text for the report
        cleaned_text = text[: match.start()] + text[match.end() :]
    else:
        # Fallback to parsing the whole text
        content = text
    try:
        data = yaml.safe_load(content)
        if isinstance(data, dict):
            return data, cleaned_text.strip()
    except yaml.YAMLError:
        pass

    # Return a fallback action if we couldn't parse
    return {
        "op": "unknown",
        "reason": "Agent produced malformed YAML or no YAML block",
    }, text.strip()


def build_dispatcher_tasks(
    package: str, facts: dict[str, Any], builds: dict[str, Any] | None
) -> list[dict[str, str]]:
    """Determine which skills to run based on the facts snapshot."""
    tasks = []
    reasons = facts.get("reasons", [])

    # 1. Linked Bugs (short-circuit potential)
    if facts.get("linked-bugs"):
        tasks.append(
            {
                "skill": "investigate-bug-already-linked",
                "instruction": "Evaluate if the linked bug covers all current blockers.",
            }
        )

    # 2. Autopkgtest Regressions
    if "autopkgtest" in reasons:
        regressions = facts.get("autopkgtest", {}).get("regressions", [])
        for reg in regressions:
            trigger = reg.get("trigger", "unknown")
            tasks.append(
                {
                    "skill": "investigate-autopkgtest",
                    "instruction": (
                        f"Evaluate ONLY the autopkgtest regression for trigger '{trigger}'."
                    ),
                }
            )

    # 3. Component Mismatches (MIR)
    if facts.get("component-mismatches"):
        mismatches = facts.get("component-mismatches", [])
        for mismatch in mismatches:
            dep = mismatch.get("dep", "unknown")
            tasks.append(
                {
                    "skill": "report-mir",
                    "instruction": f"Evaluate ONLY the component mismatch for dependency '{dep}'.",
                }
            )

    # 4. Unsatisfiable Dependencies
    if facts.get("unsatisfiable-binaries"):
        for binary in facts.get("unsatisfiable-binaries", []):
            tasks.append(
                {
                    "skill": "investigate-unsatisfiable-dep",
                    "instruction": (
                        f"Evaluate ONLY the unsatisfiable dependency for binary '{binary}'."
                    ),
                }
            )

    # 5. Missing Builds / FTBFS / NBS
    if "missingbuild" in reasons:
        sub_verdict = None
        if builds:
            sub_verdict = builds.get("classification", {}).get("sub-verdict")

        if sub_verdict == "nbs":
            tasks.append(
                {
                    "skill": "investigate-nbs",
                    "instruction": "Evaluate the Not Built from Source (NBS) removal.",
                }
            )
        elif sub_verdict == "arch-restriction-nbs":
            tasks.append(
                {
                    "skill": "investigate-arch-restriction-nbs",
                    "instruction": "Evaluate the intentional architecture restriction NBS.",
                }
            )
        else:
            tasks.append(
                {
                    "skill": "investigate-ftbfs",
                    "instruction": "Evaluate the missingbuild as a potential FTBFS.",
                }
            )

    # 6. General Dependencies
    if (
        "depends" in reasons
        and not facts.get("component-mismatches")
        and not facts.get("unsatisfiable-binaries")
    ):
        tasks.append(
            {
                "skill": "investigate-dependencies-only",
                "instruction": "Evaluate the missing dependencies.",
            }
        )

    return tasks


def run_orchestrator(
    package: str,
    *,
    model: str = "",
    cwd: str = config.PROJECT_ROOT,
    check: bool = True,
    status: Status | None = None,
) -> None:
    """Run the orchestrator sequentially for all issues in facts.yaml."""
    log = resolve(status)
    facts_path = config.facts_path(package)
    builds_path = os.path.join(config.PROJECT_ROOT, "reports", package, "builds.yaml")

    with open(facts_path, "r") as f:
        facts = yaml.safe_load(f)

    builds = None
    if os.path.exists(builds_path):
        with open(builds_path, "r") as f:
            builds = yaml.safe_load(f)

    tasks = build_dispatcher_tasks(package, facts, builds)

    if not tasks:
        log(f"{package}: No recognizable issues found in facts.yaml to dispatch.")
        # Fallback to an empty action file so the executor doesn't crash
        os.makedirs(os.path.dirname(config.action_path(package)), exist_ok=True)
        with open(config.action_path(package), "w") as f:
            yaml.dump({"actions": []}, f, sort_keys=False)
        return

    effective_model = model or config.MODEL

    actions = []
    report_lines = [f"# Triage Report for {package}\n"]

    for idx, task in enumerate(tasks):
        skill = task["skill"]
        instruction = task["instruction"]
        log(f"Dispatching skill '{skill}' for {package}...")

        prompt = (
            f"Triage '{package}' stuck in Ubuntu proposed-migration.\n"
            f"All inputs are relative to {config.PROJECT_ROOT}.\n"
            f"Read AGENTS.md for global rules, then read reports/{package}/facts.yaml "
            f"(and builds.yaml if applicable).\n\n"
            f"CRITICAL: You are to use the '{skill}' skill.\n"
            f"{instruction}\n\n"
            f"Do NOT write any files to disk. Instead, output your final structured action "
            f"as a YAML code block in your response. The rest of your response will be saved "
            f"as the human-readable report. Explain your reasoning before the YAML block."
        )

        cmd = build_cmd(prompt, effective_model)

        try:
            # We capture stdout to parse the YAML codeblock.
            proc = subprocess.run(cmd, cwd=cwd, text=True, capture_output=True)

            if proc.returncode != 0:
                log(f"WARNING: agent returned {proc.returncode}. Stderr: {proc.stderr}")
                if check:
                    raise OrchestratorError(f"Agent failed (exit {proc.returncode})")

            action, explanation = _extract_yaml(proc.stdout)
            actions.append(action)

            report_lines.append(f"## {skill}")
            report_lines.append(explanation)
            report_lines.append(f"\n**Action Proposed:** `{action.get('op', 'unknown')}`\n")

        except FileNotFoundError as exc:
            raise OrchestratorError(
                f"Command not found: {cmd[0]!r}. Is opencode installed?"
            ) from exc

    # Write the batch results to action.yaml
    action_path = config.action_path(package)
    os.makedirs(os.path.dirname(action_path), exist_ok=True)
    with open(action_path, "w") as f:
        yaml.dump({"actions": actions}, f, sort_keys=False)
    log(f"Wrote {len(actions)} actions to {action_path}")

    # Write the combined report.md
    report_path = config.report_path(package)
    with open(report_path, "w") as f:
        f.write("\n".join(report_lines))
    log(f"Wrote combined report to {report_path}")


def run_debug_build(
    package: str,
    *,
    model: str = "",
    cwd: str = config.PROJECT_ROOT,
    check: bool = True,
    status: Status | None = None,
) -> None:
    """Run the debug-build skill for ``package`` using the patch model."""
    log = resolve(status)
    effective_model = model or config.PATCH_MODEL

    prompt = (
        f"Run the debug-build skill for '{package}' stuck in Ubuntu proposed-migration. "
        f"All paths are relative to {config.PROJECT_ROOT}. "
        f"Read skills/debug-build/SKILL.md for full instructions. "
        f"Inputs: reports/{package}/facts.yaml, reports/{package}/builds.yaml. "
        f"Write your structured verdict YAML (as documented in the skill) to "
        f"reports/{package}/debug_build.yaml. "
        f"Include a 'patch-model' field set to {effective_model!r} if you produce a patch.\n"
        f"Do NOT write report.md or action.yaml — only the debug_build.yaml verdict."
    )

    cmd = build_cmd(prompt, effective_model)

    log(f"Running debug-build skill for {package}...")
    try:
        proc = subprocess.run(cmd, cwd=cwd, text=True, stdout=None, stderr=None)
        if check and proc.returncode != 0:
            raise OrchestratorError(f"debug-build skill failed (exit {proc.returncode})")
    except FileNotFoundError as exc:
        raise OrchestratorError(f"Command not found: {cmd[0]!r}. Is opencode installed?") from exc
