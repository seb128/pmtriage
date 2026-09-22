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

from . import config, findings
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


def builds_match_facts(facts: dict[str, Any], builds: dict[str, Any] | None) -> bool:
    """Return True when ``builds.yaml`` describes the same candidate as ``facts.yaml``.

    The two files are written separately, and ``write_builds`` failures are
    logged rather than raised, so a stale ``builds.yaml`` describing an earlier
    candidate can easily outlive the facts beside it -- reports here have been
    seen with facts at 51.0-1 and builds still at 50.0-2.

    Its ``sub-verdict`` decides between the ftbfs/nbs/arch-restriction skills,
    so trusting a mismatched file would route on a build classification for a
    version that is no longer the candidate. When in doubt, fall through to the
    FTBFS skill, which re-reads the build records itself.
    """
    if not builds:
        return False
    recorded = builds.get("candidate-version")
    expected = facts.get("candidate-version")
    if recorded is None or expected is None:
        return True  # nothing to check against; assume the pair is consistent
    return str(recorded) == str(expected)


def _no_live_regressions_task(facts: dict[str, Any], deferred: list[str]) -> dict[str, Any]:
    """Build the deterministic verdict for "autopkgtest blocks, but nothing is live".

    Distinguishes the two ways this happens, because they need different
    follow-up: regressions superseded by a later run or still in flight want a
    re-check, whereas an excuse listing no genuine REGRESSION at all is either
    a stale snapshot or an already-resolved blocker.
    """
    counts = (facts.get("autopkgtest") or {}).get("counts") or {}
    if deferred:
        sources = ", ".join(deferred)
        return {
            "skill": "investigate-autopkgtest",
            "summary": (
                f"Every autopkgtest regression ({sources}) has a more recent run "
                "that passed or is still in progress. Determined from the history "
                "pages alone; no agent investigation was needed."
            ),
            "action": {
                "op": "nothing-to-do",
                "reason": (
                    "All autopkgtest regressions are superseded by a later passing "
                    f"run or still running: {sources}."
                ),
                "notes": ["Re-check once the in-flight autopkgtest runs finish."],
            },
        }

    seen = ", ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "none recorded"
    return {
        "skill": "investigate-autopkgtest",
        "summary": (
            "The excuse lists autopkgtest as a blocker, but no entry is a genuine "
            f"REGRESSION (results seen: {seen}). ALWAYSFAIL and RUNNING results do "
            "not block migration."
        ),
        "action": {
            "op": "nothing-to-do",
            "reason": (
                "No genuine autopkgtest REGRESSION among the recorded results "
                f"({seen}); pre-existing failures and in-flight runs do not block."
            ),
            "notes": ["Re-run prep to confirm against a fresh excuses snapshot."],
        },
    }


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

    # 2. Autopkgtest Regressions, grouped into findings (one per trigger source).
    #    The per-arch entries of a single trigger share a root cause and a fix,
    #    so they are one investigation, not one per architecture.
    if "autopkgtest" in reasons:
        atp_findings, deferred = findings.autopkgtest_findings(facts)
        for finding in atp_findings:
            source = finding["source"]
            arches = ", ".join(finding["arches"])
            tasks.append(
                {
                    "skill": "investigate-autopkgtest",
                    "instruction": (
                        f"Evaluate ONLY the autopkgtest regressions triggered by "
                        f"'{source}' (failing on: {arches}). Treat them as ONE finding "
                        f"with one root cause unless the logs prove otherwise, and "
                        f"propose a single action covering all of those architectures."
                    ),
                }
            )
        if not atp_findings:
            # The excuse blames autopkgtest but nothing is left to investigate:
            # every entry was either superseded by a later run, still in
            # flight, or never a genuine REGRESSION to begin with. That is a
            # real verdict reachable without an agent call -- and emitting
            # nothing here would let the package fall through to a misleading
            # "no recognizable issues found".
            tasks.append(_no_live_regressions_task(facts, deferred))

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
        if builds_match_facts(facts, builds):
            sub_verdict = (builds or {}).get("classification", {}).get("sub-verdict")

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

        # Tasks that carry an "action" were decided deterministically by the
        # dispatcher. Invoking the agent to restate a conclusion we already
        # hold would cost a model call and risk contradicting it.
        if "action" in task:
            action = task["action"]
            log(f"{package}: resolved '{skill}' deterministically; skipping agent call.")
            actions.append(action)
            report_lines.append(f"## {skill}")
            report_lines.append(task.get("summary", ""))
            report_lines.append(f"\n**Action Proposed:** `{action.get('op', 'unknown')}`\n")
            continue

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
