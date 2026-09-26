"""Append-only run history, kept outside the repository.

The bot had no memory of its own behaviour: ``action.yaml`` is overwritten on
every run and ``reports/`` is disposable, so each run destroyed the previous
one's record.  Questions like "what does the bot actually catch", "how often
does it fail to produce a verdict" and "what does a verdict cost" were
unanswerable -- not because the analysis is hard, but because nothing was
retained.

Two files are kept, answering different questions:

``runs.jsonl``
    One record per triage run: what was blocking, what was decided, how much
    it cost.  The *numerator* -- what the bot saw.

``population.jsonl``
    One record per archive snapshot: how many sources are stuck in proposed
    and on what.  The *denominator* -- what is out there.  Computed from the
    excuses cache in seconds, so it needs no run and no model.

The gap between the two is what the bot is missing.

Both live in the XDG cache rather than the repository: this is operational
data, it grows without bound, and it would bury real changes in the diff.
The cost of that choice is that the data is **not regenerable** -- unlike
``reports/``, wiping it loses history for good.  ``pmtriage metrics --export``
exists to lift it out of a disposable VM before that happens.

Nothing here may break a triage run.  Every write is wrapped: a failure
degrades to a warning, because losing a metrics line must never cost a
verdict.
"""

from __future__ import annotations

import datetime
import json
import os
import subprocess
from typing import Any, Callable

#: Bumped when a record's meaning changes, so old lines stay interpretable.
#: Readers should tolerate unknown fields and missing ones alike.
SCHEMA = 1

RUNS_FILENAME = "runs.jsonl"
POPULATION_FILENAME = "population.jsonl"


def metrics_dir() -> str:
    """Return the metrics directory, honouring ``PMTRIAGE_METRICS_DIR``.

    Defaults under ``~/.cache/pmtriage/``, which already holds the Launchpad
    credentials and launchpadlib cache.
    """
    override = os.environ.get("PMTRIAGE_METRICS_DIR")
    if override:
        return override
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "pmtriage", "metrics")


def runs_path(directory: str | None = None) -> str:
    return os.path.join(directory or metrics_dir(), RUNS_FILENAME)


def population_path(directory: str | None = None) -> str:
    return os.path.join(directory or metrics_dir(), POPULATION_FILENAME)


def utcnow() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _repo_root() -> str:
    here = os.path.abspath(__file__)
    return os.path.dirname(os.path.dirname(os.path.dirname(here)))


def pipeline_commit(cwd: str | None = None) -> str:
    """Return the short commit the code is running from, or ``""``.

    Recorded on every run so a change in behaviour can be attributed to a code
    change rather than blamed on the model.
    """
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=cwd or _repo_root(),
            text=True,
            capture_output=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return proc.stdout.strip() if proc.returncode == 0 else ""


def append(
    path: str, record: dict[str, Any], *, warn: Callable[[str], None] | None = None
) -> bool:
    """Append one JSON record as a line.  Returns whether it was written.

    Never raises: metrics are a side effect of triage, and a failure to record
    one must not cost the verdict that produced it.  A single ``write`` of a
    line under the pipe-buffer size is atomic enough that concurrent runs
    interleave cleanly rather than corrupting each other.
    """
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        line = json.dumps(record, sort_keys=True, default=str) + "\n"
        with open(path, "a") as handle:
            handle.write(line)
        return True
    except (OSError, TypeError, ValueError) as exc:
        if warn:
            warn(f"metrics: could not record to {path}: {exc}")
        return False


def read(path: str) -> list[dict[str, Any]]:
    """Read records, skipping any line that does not parse.

    A truncated final line (killed mid-write) or a line from a future schema
    should cost that one record, not the whole history.
    """
    if not os.path.exists(path):
        return []
    records = []
    with open(path) as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                parsed = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                records.append(parsed)
    return records


def record_run(
    *,
    package: str,
    reasons: list[str] | None = None,
    candidate_version: str | None = None,
    devel_series: str = "",
    sub_verdict: str | None = None,
    duration_s: float = 0.0,
    outcome: str = "ok",
    tasks: list[dict[str, Any]] | None = None,
    package_op: str | None = None,
    unaddressed: list[str] | None = None,
    directory: str | None = None,
    warn: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Record one triage run.  Returns the record, written or not.

    No untrusted free text is ever stored -- no log excerpts, no bug bodies,
    no agent prose.  Only counts, enums and identifiers.  That keeps the file
    small and shareable, and means a hostile build log cannot write into the
    history that is used to judge the bot.
    """
    tasks = tasks or []
    record = {
        "schema": SCHEMA,
        "ts": utcnow(),
        "package": package,
        "candidate-version": candidate_version,
        "devel-series": devel_series,
        "pipeline-commit": pipeline_commit(),
        "reasons": sorted(reasons or []),
        "sub-verdict": sub_verdict,
        "duration-s": round(duration_s, 1),
        "outcome": outcome,
        "counts": {
            "tasks": len(tasks),
            "agent-calls": sum(1 for t in tasks if not t.get("resolved-without-agent")),
            "deterministic": sum(1 for t in tasks if t.get("resolved-without-agent")),
        },
        "tasks": tasks,
        # The reducer's package-level verdict and what nothing triaged.
        "package-op": package_op,
        "unaddressed": sorted(unaddressed or []),
    }
    append(runs_path(directory), record, warn=warn)
    return record


def record_gate(
    *,
    package: str,
    decisions: list[dict[str, Any]],
    directory: str | None = None,
    warn: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Record what a human decided at the approval gate.

    Kept as its own record rather than folded into the run: the gate happens in
    a separate ``pmtriage execute`` invocation, often much later, and may never
    happen at all.  Recorded only -- nothing consumes these yet.  They are the
    seed for a feedback mechanism, and the point of writing them now is that a
    feedback loop designed without data would be guesswork.
    """
    record = {
        "schema": SCHEMA,
        "ts": utcnow(),
        "package": package,
        "kind": "gate",
        "pipeline-commit": pipeline_commit(),
        "decisions": decisions,
    }
    append(runs_path(directory), record, warn=warn)
    return record


def population_stats(sources: list[dict[str, Any]], routed: set[str]) -> dict[str, Any]:
    """Summarise what the whole archive is blocked on.

    ``routed`` is the set of blocking reasons the dispatcher has a branch for,
    so the snapshot records not just what is out there but how much of it the
    bot can currently say anything about.

    Two numbers here are worth more than the raw histogram.  ``multi-reason``
    counts sources with more than one blocker, which is the population the
    missing reducer cannot serve.  ``unroutable`` counts sources whose *every*
    reason is unrouted -- distinct from merely having an unrouted reason, since
    those still get a partial verdict from their other blockers.
    """
    reasons: dict[str, int] = {}
    multi = 0
    unroutable = 0
    for source in sources:
        rs = set(source.get("reason") or [])
        for reason in rs:
            reasons[reason] = reasons.get(reason, 0) + 1
        if len(rs) > 1:
            multi += 1
        if rs and not (rs & routed):
            unroutable += 1

    return {
        "sources-in-proposed": len(sources),
        "reasons": dict(sorted(reasons.items(), key=lambda kv: -kv[1])),
        "unrouted-reasons": sorted(set(reasons) - routed),
        "multi-reason": multi,
        "unroutable": unroutable,
    }


def record_population(
    *,
    stats: dict[str, Any],
    directory: str | None = None,
    warn: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Record one archive-wide snapshot of what is stuck in proposed."""
    record = {"schema": SCHEMA, "ts": utcnow(), **stats}
    append(population_path(directory), record, warn=warn)
    return record


def latest_population_age_hours(directory: str | None = None) -> float | None:
    """Hours since the last population snapshot, or ``None`` if there is none."""
    records = read(population_path(directory))
    if not records:
        return None
    try:
        last = datetime.datetime.fromisoformat(records[-1]["ts"])
    except (KeyError, ValueError):
        return None
    now = datetime.datetime.now(datetime.timezone.utc)
    return (now - last).total_seconds() / 3600.0


def summarise(runs: list[dict[str, Any]], population: dict[str, Any] | None) -> dict[str, Any]:
    """Aggregate the run history into the six questions the trail exists for.

    Gate records are counted separately from triage runs: they arrive from a
    later ``pmtriage execute`` and would otherwise inflate the run count and
    skew every per-run average.
    """
    triage = [r for r in runs if r.get("kind") != "gate"]
    gates = [r for r in runs if r.get("kind") == "gate"]

    tasks = [t for r in triage for t in (r.get("tasks") or [])]
    agent_tasks = [t for t in tasks if not t.get("resolved-without-agent")]

    by_reason: dict[str, dict[str, int]] = {}
    for run in triage:
        for reason in run.get("reasons") or []:
            bucket = by_reason.setdefault(reason, {"runs": 0, "agent-calls": 0})
            bucket["runs"] += 1
            bucket["agent-calls"] += (run.get("counts") or {}).get("agent-calls", 0)

    ops: dict[str, int] = {}
    parses: dict[str, int] = {}
    for task in tasks:
        op = str(task.get("op") or "none")
        ops[op] = ops.get(op, 0) + 1
    models: dict[str, int] = {}
    for task in agent_tasks:
        parse = str(task.get("parse") or "unrecorded")
        parses[parse] = parses.get(parse, 0) + 1
        # Records before pinning carry "" -- opencode chose, unrecorded.
        model = str(task.get("model") or "unrecorded")
        models[model] = models.get(model, 0) + 1

    cost = sum(float(t.get("cost") or 0.0) for t in agent_tasks)
    tokens = sum(
        sum(int(v or 0) for v in (t.get("tokens") or {}).values()) for t in agent_tasks
    )

    decisions: dict[str, int] = {}
    for gate in gates:
        for decision in gate.get("decisions") or []:
            key = str(decision.get("decision") or "unknown")
            decisions[key] = decisions.get(key, 0) + 1

    packages = {r.get("package") for r in triage if r.get("package")}
    in_proposed = (population or {}).get("sources-in-proposed") or 0

    return {
        "runs": len(triage),
        "packages": len(packages),
        "tasks": len(tasks),
        "agent-calls": len(agent_tasks),
        # Journal #4's metric: verdicts decided by Python rather than a model.
        # The number that says whether model churn is becoming less of a risk.
        "deterministic-share": (
            round((len(tasks) - len(agent_tasks)) / len(tasks), 3) if tasks else None
        ),
        "by-reason": dict(sorted(by_reason.items(), key=lambda kv: -kv[1]["runs"])),
        "ops": dict(sorted(ops.items(), key=lambda kv: -kv[1])),
        "parse": dict(sorted(parses.items(), key=lambda kv: -kv[1])),
        "models": dict(sorted(models.items(), key=lambda kv: -kv[1])),
        "cost": round(cost, 4),
        "tokens": tokens,
        "gate-decisions": dict(sorted(decisions.items(), key=lambda kv: -kv[1])),
        "coverage": round(len(packages) / in_proposed, 4) if in_proposed else None,
        "in-proposed": in_proposed or None,
    }


def latest_population(directory: str | None = None) -> dict[str, Any] | None:
    records = read(population_path(directory))
    return records[-1] if records else None


def export(dest: str, directory: str | None = None) -> list[str]:
    """Copy the metrics files to ``dest``.  Returns what was written.

    The cache is not regenerable: unlike ``reports/``, wiping it loses history
    for good, and it lives inside a disposable VM.  This is how the data gets
    out before the VM is recreated.

    Appends rather than overwrites when ``dest`` already holds an export, so
    repeated exports from successive VMs accumulate into one history instead
    of the newest clobbering the rest.
    """
    os.makedirs(dest, exist_ok=True)
    written = []
    for filename in (RUNS_FILENAME, POPULATION_FILENAME):
        source = os.path.join(directory or metrics_dir(), filename)
        if not os.path.exists(source):
            continue
        target = os.path.join(dest, filename)
        seen = {json.dumps(r, sort_keys=True) for r in read(target)}
        added = 0
        with open(target, "a") as handle:
            for record in read(source):
                line = json.dumps(record, sort_keys=True)
                if line in seen:
                    continue
                handle.write(line + "\n")
                seen.add(line)
                added += 1
        written.append(f"{target} (+{added})")
    return written
