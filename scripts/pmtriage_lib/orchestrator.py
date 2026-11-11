"""Invoke the AI orchestrator for one package using a Python Dispatcher.

This module parses the base facts and determines which independent issues
need to be investigated. It then invokes the agent (via ``opencode``)
sequentially for each issue, explicitly asking it to run the appropriate
skill, and aggregates the resulting actions.
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import time
from typing import Any

import yaml

from . import config, findings, reduce, usage
from .status import Status, resolve

OPENCODE_BIN = "opencode"

#: Blocking reasons ``build_dispatcher_tasks`` has a branch for.  Declared
#: rather than inferred so the metrics snapshot can report what fraction of
#: the archive the dispatcher can say anything about at all -- and so adding a
#: branch without updating this shows up as a failing test.
ROUTED_REASONS = frozenset({"autopkgtest", "depends"}) | config.BUILD_REASONS


class OrchestratorError(RuntimeError):
    """Raised when the orchestrator fails."""


class AgentTimeoutError(OrchestratorError):
    """An agent call exceeded its wall-clock limit and was killed."""


def _run_agent(cmd: list[str], *, cwd: str, timeout: int, capture: bool):
    """Run an agent command, killing its whole process group on timeout.

    ``subprocess.run(timeout=)`` only kills the direct child; opencode spawns
    its own children (tools, sub-agents), which would otherwise outlive the
    limit.  A new session makes the group killable as one.
    """
    kwargs: dict[str, Any] = {"cwd": cwd, "text": True, "start_new_session": True}
    if capture:
        kwargs.update(stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    proc = subprocess.Popen(cmd, **kwargs)
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.communicate()
        raise AgentTimeoutError(f"agent call exceeded {timeout}s and was killed") from None
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


def build_cmd(prompt: str, model: str = "", title: str = "") -> list[str]:
    """Return the ``opencode`` command line for ``prompt``.

    ``--auto`` auto-approves permissions: the skills need to read the report
    files and shell out to ``lpcli``, and the run is non-interactive so there
    is nobody to answer a prompt. Writes to Launchpad still go through the
    human gate in ``pmtriage execute``, never through the agent.
    """
    cmd = [OPENCODE_BIN, "run", "--auto"]
    if model:
        cmd += ["--model", model]
    if title:
        # Unique per call, so usage.session_usage can find the session.
        cmd += ["--title", title]
    cmd.append(prompt)
    return cmd


#: Marker keys of a backend error payload.  ``opencode`` exits 0 when its
#: backend fails and prints a JSON error object; JSON is a YAML subset, so it
#: parses as a perfectly good mapping and must not be mistaken for a verdict.
_ERROR_KEYS = ("Error", "error", "errors")

#: Every fenced block, with its info string.  The agent's report routinely
#: quotes log lines in bare fences *before* its verdict, so which fence is the
#: verdict cannot be decided by position alone (adwaita-icon-theme, 51.0-1).
_FENCE_RE = re.compile(r"^```[ \t]*([\w+-]*)[^\n]*\n(.*?)^```[ \t]*$", re.DOTALL | re.MULTILINE)


def classify_parse(action: Any) -> str:
    """Classify a parsed candidate block.

    ``ok``
        A mapping carrying a non-empty string ``op``.
    ``no-yaml``
        Not a mapping at all (nothing parseable, or a scalar/list).
    ``backend-error``
        An error payload from the backend -- an outage, not a verdict.
    ``no-op-field``
        A mapping, but with no usable ``op``.
    """
    if not isinstance(action, dict):
        return "no-yaml"
    op = action.get("op")
    if isinstance(op, str) and op.strip():
        return "ok"
    if any(key in action for key in _ERROR_KEYS):
        return "backend-error"
    return "no-op-field"


def _safe_load(content: str) -> Any:
    try:
        return yaml.safe_load(content)
    except yaml.YAMLError:
        return None


def extract_action(text: str) -> tuple[dict[str, Any] | None, str, str, str]:
    """Extract the agent's verdict from its reply, failing closed.

    Returns ``(action, explanation, parse, source)``.  ``action`` is ``None``
    unless ``parse == "ok"``: an unparseable reply is never turned into a
    verdict.  ``source`` says where an accepted verdict came from
    (``yaml-block`` / ``bare-block`` / ``whole-text``) or is ``none``.

    Selection, in order:

    1. the **last** fence tagged ``yaml``/``yml`` that holds a mapping with an
       ``op`` -- the prompt asks for the verdict *after* the reasoning;
    2. else the last untagged fence that does;
    3. else the whole reply, if it is itself such a mapping.

    When nothing qualifies, ``parse`` reports the most informative failure
    seen: a backend error payload beats a mapping without ``op``, which beats
    no mapping at all.
    """
    fences = [(m.group(1).lower(), m.group(2), m) for m in _FENCE_RE.finditer(text)]
    tagged = [f for f in fences if f[0] in ("yaml", "yml")]
    bare = [f for f in fences if f[0] == ""]

    seen: list[str] = []
    for source, group in (("yaml-block", tagged), ("bare-block", bare)):
        for _tag, content, match in reversed(group):
            data = _safe_load(content)
            status = classify_parse(data)
            if status == "ok":
                explanation = text[: match.start()] + text[match.end() :]
                return data, explanation.strip(), "ok", source
            seen.append(status)

    data = _safe_load(text)
    status = classify_parse(data)
    if status == "ok":
        return data, "", "ok", "whole-text"
    seen.append(status)

    for worst in ("backend-error", "no-op-field"):
        if worst in seen:
            return None, text.strip(), worst, "none"
    return None, text.strip(), "no-yaml", "none"


def invalid_action(parse: str) -> dict[str, Any]:
    """The placeholder recorded when the agent's reply could not be parsed.

    It is deliberately *not* a verdict: its op is outside every executable
    set, so ``validate_action``/``execute_action`` refuse it, and
    ``prep.outputs_up_to_date`` treats an ``action.yaml`` carrying one as
    stale so the next run retries instead of serving it from cache.
    """
    from .actions import INVALID_OP

    return {
        "op": INVALID_OP,
        "parse": parse,
        "reason": f"agent reply could not be parsed ({parse}); no verdict recorded",
    }


def parse_agent_output(stdout: str) -> tuple[str, dict[str, Any]]:
    """Split agent stdout into assistant text and token usage.

    Two shapes are handled, sniffed rather than configured:

    **NDJSON** -- what ``opencode --format json`` emits: one JSON event per
    line, carrying token counts and cost that are otherwise invisible.

    **Plain text** -- what a bare ``opencode run`` emits, and what every
    existing verdict has been parsed from.

    The fallback is permanent, not transitional.  Token accounting is worth
    having but it is not worth a run: if the event stream is not what we
    expect -- a backend change, a different tool, an error payload -- the text
    path still yields a verdict, just without the numbers.  It is also what
    makes swapping the backend possible later.
    """
    empty: dict[str, Any] = {}
    if not stdout or not stdout.strip():
        return stdout, empty

    first = stdout.strip().splitlines()[0]
    try:
        probe = json.loads(first)
    except (json.JSONDecodeError, ValueError):
        return stdout, empty
    if not isinstance(probe, dict) or "type" not in probe:
        # Valid JSON but not an event stream -- most likely a backend error
        # payload, which the caller still needs to see as text so that
        # classify_parse can recognise it.
        return stdout, empty

    return _parse_ndjson(stdout)


#: Event fields that have carried assistant text across opencode versions.
#: Tried in order; the first non-empty one wins.
_TEXT_FIELDS = ("text", "content", "message")


def _parse_ndjson(stdout: str) -> tuple[str, dict[str, Any]]:
    """Reassemble assistant text and sum token usage from an event stream."""
    chunks: list[str] = []
    tokens = {"input": 0, "output": 0, "reasoning": 0, "cache-read": 0, "cache-write": 0}
    cost = 0.0
    saw_usage = False

    for raw in stdout.splitlines():
        raw = raw.strip()
        if not raw:
            continue
        try:
            event = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            continue
        if not isinstance(event, dict):
            continue

        kind = event.get("type", "")
        part = event.get("part") if isinstance(event.get("part"), dict) else {}

        if kind == "step_finish" or "tokens" in part:
            counts = part.get("tokens") or {}
            cache = counts.get("cache") or {}
            tokens["input"] += counts.get("input", 0) or 0
            tokens["output"] += counts.get("output", 0) or 0
            tokens["reasoning"] += counts.get("reasoning", 0) or 0
            tokens["cache-read"] += cache.get("read", 0) or 0
            tokens["cache-write"] += cache.get("write", 0) or 0
            cost += part.get("cost", 0.0) or 0.0
            saw_usage = True
            continue

        # Text may live on the event or on its part, under any of several
        # names depending on the version -- take the first that has content.
        for source in (part, event):
            for field in _TEXT_FIELDS:
                value = source.get(field)
                if isinstance(value, str) and value:
                    chunks.append(value)
                    break
            else:
                continue
            break

    totals: dict[str, Any] = {}
    if saw_usage:
        totals = {"tokens": tokens, "cost": round(cost, 6)}

    text = "".join(chunks)
    # An event stream we could not pull text from is worse than useless for
    # the verdict, so hand back the raw stdout and let the text path try.
    return (text or stdout), totals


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


def autopkgtest_waits_on_build(facts: dict[str, Any]) -> bool:
    """True when autopkgtest blocks only because binaries are missing.

    With a build reason present and no genuine regression, the tests are
    merely delayed ("nothing built yet, autopkgtest delayed", mokomaze) or
    cannot run at all ("has no binaries on any arch").  Triaging that
    separately wastes a step and misleads: the root cause is the build.
    """
    if not config.BUILD_REASONS & set(facts.get("reasons") or []):
        return False
    return not findings.genuine_regressions(facts)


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

    # 0. Debian removed the package: removal may make every other blocker moot,
    #    so it is weighed first (emoslib, journal #11).
    status = (facts.get("debian-status") or {}).get("status")
    if status in ("removed-from-debian", "removed-from-testing"):
        tasks.append(
            {
                "skill": "investigate-debian-removal",
                "instruction": (
                    f"Debian status is '{status}' (see facts.yaml debian-status and "
                    f"reverse-depends). Decide whether to propose removing the package "
                    f"per the skill; quote both reverse-depends outputs verbatim in any "
                    f"bug. The package's other blockers are triaged separately."
                    + (" Its autopkgtest blocker only waits on the missing builds: "
                       "describe the package as failing to build, not as blocked by "
                       "autopkgtest." if autopkgtest_waits_on_build(facts) else "")
                ),
            }
        )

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
    if "autopkgtest" in reasons and autopkgtest_waits_on_build(facts):
        # Nothing to test until the package builds: the autopkgtest blocker is
        # a consequence of the build one, not a finding of its own.  No task,
        # so no verdict that could be read as "autopkgtest is fine".
        pass
    elif "autopkgtest" in reasons:
        atp_findings, deferred = findings.autopkgtest_findings(facts)
        for finding in atp_findings:
            arches = ", ".join(finding["arches"])
            if finding.get("shared-failure"):
                sources = ", ".join(f"'{s}'" for s in finding["sources"])
                instruction = (
                    f"Evaluate ONLY the autopkgtest regressions triggered by "
                    f"{sources} (failing on: {arches}). Prep found the same failure "
                    f"line in all of their logs (shared `failure-fingerprint`), so "
                    f"treat them as ONE finding with one root cause and propose a "
                    f"single action covering every one of those tested packages -- "
                    f"if a bug is warranted, ONE bug listing all of them. If the "
                    f"logs show they are in fact unrelated, say so in the report."
                )
            else:
                instruction = (
                    f"Evaluate ONLY the autopkgtest regressions triggered by "
                    f"'{finding['source']}' (failing on: {arches}). Treat them as ONE "
                    f"finding with one root cause unless the logs prove otherwise, and "
                    f"propose a single action covering all of those architectures."
                )
            tasks.append({"skill": "investigate-autopkgtest", "instruction": instruction})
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
    if config.BUILD_REASONS & set(reasons):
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
) -> list[dict[str, Any]]:
    """Run the orchestrator sequentially for all issues in facts.yaml.

    Returns one record per dispatched task -- skill, op, parse quality, model,
    duration and token usage -- for the metrics trail.  The file writes are
    unchanged; the return value is additive, and callers that ignore it behave
    exactly as before.
    """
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
        summary = reduce.summarise(facts.get("reasons") or [], [], [])
        with open(config.action_path(package), "w") as f:
            yaml.dump({"summary": summary, "actions": []}, f, sort_keys=False)
        return []

    effective_model = model or config.MODEL
    recorded_model = effective_model or config.OPENCODE_DEFAULT
    log(f"{package}: triage model {recorded_model}")

    actions = []
    records: list[dict[str, Any]] = []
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
            records.append(
                {
                    "skill": skill,
                    "resolved-without-agent": True,
                    "op": action.get("op"),
                }
            )
            report_lines.append(f"## {skill}")
            report_lines.append(task.get("summary", ""))
            report_lines.append(f"\n**Action Proposed:** `{action.get('op', 'unknown')}`\n")
            continue

        instruction = task["instruction"]
        log(f"Dispatching skill '{skill}' for {package}...")

        prompt = (
            f"Triage '{package}' stuck in Ubuntu proposed-migration.\n"
            f"All inputs are relative to {config.PROJECT_ROOT}.\n"
            f"Read skills/orchestrator.md for global rules, then read "
            f"reports/{package}/facts.yaml (and builds.yaml if applicable).\n\n"
            f"CRITICAL: You are to use the '{skill}' skill.\n"
            f"{instruction}\n\n"
            f"Do NOT write any files to disk. Instead, output your final structured action "
            f"as a YAML code block in your response. The rest of your response will be saved "
            f"as the human-readable report. Explain your reasoning before the YAML block."
        )

        title = usage.new_title(package, skill)
        cmd = build_cmd(prompt, effective_model, title)
        started = time.monotonic()

        try:
            # We capture stdout to parse the YAML codeblock.
            try:
                proc = _run_agent(cmd, cwd=cwd, timeout=config.AGENT_TIMEOUT_S, capture=True)
            except AgentTimeoutError as exc:
                # A timeout is not a verdict: record the fail-closed
                # placeholder and move on to the package's other findings.
                log(f"WARNING: {package}: '{skill}' {exc}")
                action = invalid_action("timeout")
                actions.append(action)
                records.append({
                    "skill": skill, "resolved-without-agent": False,
                    "op": action["op"], "parse": "timeout", "verdict-source": "none",
                    "model": recorded_model, "exit-code": None,
                    "duration-s": round(time.monotonic() - started, 1),
                    # A killed call still spent money; the session has it.
                    **usage.session_usage(title),
                })
                report_lines.append(f"## {skill}")
                report_lines.append(f"Agent call timed out after {config.AGENT_TIMEOUT_S}s; "
                                    f"no verdict recorded.")
                report_lines.append(f"\n**Action Proposed:** `{action['op']}`\n")
                continue

            if proc.returncode != 0:
                log(f"WARNING: agent returned {proc.returncode}. Stderr: {proc.stderr}")
                if check:
                    raise OrchestratorError(f"Agent failed (exit {proc.returncode})")

            text, stream_usage = parse_agent_output(proc.stdout)
            call_usage = stream_usage or usage.session_usage(title)
            parsed, explanation, parse, source = extract_action(text)
            if parsed is None:
                log(f"WARNING: {package}: '{skill}' reply could not be parsed ({parse}); "
                    f"no verdict recorded")
            action = parsed if parsed is not None else invalid_action(parse)
            actions.append(action)
            records.append(
                {
                    "skill": skill,
                    "resolved-without-agent": False,
                    "op": action.get("op"),
                    "parse": parse,
                    "verdict-source": source,
                    "model": recorded_model,
                    "exit-code": proc.returncode,
                    "duration-s": round(time.monotonic() - started, 1),
                    **call_usage,
                }
            )

            report_lines.append(f"## {skill}")
            report_lines.append(explanation)
            report_lines.append(f"\n**Action Proposed:** `{action.get('op', 'unknown')}`\n")

        except FileNotFoundError as exc:
            raise OrchestratorError(
                f"Command not found: {cmd[0]!r}. Is opencode installed?"
            ) from exc

    if dupes := flag_duplicate_bugs(actions):
        log(f"WARNING: {package}: {dupes} file-bug proposals share a target")

    # One action per task, so skills and actions line up for the reducer.
    skills = [t["skill"] for t in tasks]
    if moved := reduce.apply_removal_precedence(skills, actions):
        log(f"{package}: removal proposed; {moved} other proposal(s) set aside")
    summary = reduce.summarise(
        facts.get("reasons") or [], skills, actions,
        follows_build=autopkgtest_waits_on_build(facts),
    )
    if not summary["complete"]:
        log(f"WARNING: {package}: unaddressed blocking reason(s): "
            f"{', '.join(summary.get('unaddressed', []))}")

    # Write the batch results to action.yaml
    action_path = config.action_path(package)
    os.makedirs(os.path.dirname(action_path), exist_ok=True)
    with open(action_path, "w") as f:
        yaml.dump({"summary": summary, "actions": actions}, f, sort_keys=False)
    log(f"Wrote {len(actions)} actions to {action_path}")

    # Write the combined report.md
    report_path = config.report_path(package)
    with open(report_path, "w") as f:
        f.write("\n".join(report_lines))
    log(f"Wrote combined report to {report_path}")

    return records


def flag_duplicate_bugs(actions: list[dict[str, Any]]) -> int:
    """Note on every ``file-bug`` that shares its target with another.

    The safety net behind ``findings.merge_shared_failures``: findings that
    share a cause but not a detectable failure line still come back as
    separate bug proposals.  Merging bug bodies automatically could lose a
    genuinely separate issue, so this only makes the duplication visible at
    the human gate.  Returns the number of actions flagged.
    """
    by_target: dict[str, list[dict[str, Any]]] = {}
    for action in actions:
        if action.get("op") == "file-bug" and action.get("target"):
            by_target.setdefault(str(action["target"]), []).append(action)
    flagged = 0
    for target, group in by_target.items():
        if len(group) < 2:
            continue
        for action in group:
            notes = list(action.get("notes") or [])
            notes.append(
                f"{len(group)} file-bug proposals in this run target {target}; "
                f"check whether they are one root cause and file a single bug."
            )
            action["notes"] = notes
            flagged += 1
    return flagged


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
        f"Include a 'patch-model' field set to "
        f"{(effective_model or config.OPENCODE_DEFAULT)!r} if you produce a patch.\n"
        f"Do NOT write report.md or action.yaml — only the debug_build.yaml verdict."
    )

    cmd = build_cmd(prompt, effective_model)

    log(f"Running debug-build skill for {package} "
        f"[{effective_model or config.OPENCODE_DEFAULT}]...")
    try:
        proc = _run_agent(cmd, cwd=cwd, timeout=config.PATCH_TIMEOUT_S, capture=False)
        if check and proc.returncode != 0:
            raise OrchestratorError(f"debug-build skill failed (exit {proc.returncode})")
    except FileNotFoundError as exc:
        raise OrchestratorError(f"Command not found: {cmd[0]!r}. Is opencode installed?") from exc
