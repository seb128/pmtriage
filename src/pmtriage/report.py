"""``pmtriage report``: read-only views of the store (ticket 10).

``accuracy``: per interpretation point and answerer version, raw counts
over the distinct inputs it was asked. ``promotion``: per case and write
kind, one line per run, the figures a promotion commit quotes (ticket 05).
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from typing import get_args

from .model import RunMode, WriteKind
from .store import Store, WriteDecisionRow

#: Runs shown per case and write kind by default (ticket 10).
DEFAULT_RUNS = 10
#: ``wrong`` annotations shown per case and write kind (ticket 10).
WRONG_SHOWN = 5

#: The write kind each proposal class is for (ticket 05).
PROPOSAL_KINDS: dict[str, WriteKind] = {
    "FileBugProposal": "file",
    "CloseBugProposal": "close",
    "UpdateOwnProposal": "update-own",
    "UpdateOtherProposal": "update-other",
}


@dataclass(frozen=True)
class AccuracyLine:
    point: str
    answerer_kind: str
    answerer_version: str
    #: Distinct inputs: an input answered again in a later run counts once.
    inputs: int
    #: Inputs with at least one annotation, unsure ones included.
    annotated: int
    #: Sure answers whose latest annotation is right, or wrong.
    right: int
    wrong: int
    #: Unsure answers (declined, or failed a check): never right or wrong
    #: (ticket 10). Of the annotated ones: unsure rightly, or a missed answer.
    unsure: int = 0
    rightly_unsure: int = 0
    missed: int = 0


_COUNTS = ("inputs", "annotated", "right", "wrong", "unsure", "rightly_unsure", "missed")


def accuracy(store: Store) -> list[AccuracyLine]:
    lines: dict[tuple[str, str, str], dict[str, int]] = {}
    for judged in store.judged_inputs():
        key = (judged.point, judged.answerer_kind, judged.answerer_version)
        counts = lines.setdefault(key, dict.fromkeys(_COUNTS, 0))
        counts["inputs"] += 1
        if judged.unsure:
            counts["unsure"] += 1
        if judged.assessment is None:
            continue
        counts["annotated"] += 1
        if not judged.unsure:
            counts[judged.assessment] += 1
        elif judged.assessment == "right":
            counts["rightly_unsure"] += 1
        else:
            counts["missed"] += 1
    return [
        AccuracyLine(point, kind, version, **counts)
        for (point, kind, version), counts in lines.items()
    ]


def render_accuracy(lines: list[AccuracyLine]) -> str:
    out = ["Accuracy: per interpretation point and answerer version, over distinct inputs"]
    for x in lines:
        out.append(
            f"{x.point} {x.answerer_kind} {x.answerer_version}: {x.inputs} inputs, "
            f"{x.annotated} annotated; right {x.right}, wrong {x.wrong}; unsure {x.unsure} "
            f"(reviewed: {x.rightly_unsure} rightly unsure, {x.missed} missed)"
        )
    if not lines:
        out.append("no interpretation answers recorded yet")
    return "\n".join(out) + "\n"


@dataclass(frozen=True)
class RunLine:
    """One run's record for one case and write kind."""

    run_id: int
    started_at: datetime.datetime
    pipeline_commit: str
    mode: RunMode
    #: An interactive run's answers at the prompt, ``y`` and ``n``, whatever
    #: then happened to the write. 0 in other runs.
    yes: int = 0
    no: int = 0
    #: Writes made, interactive or unattended.
    written: int = 0
    #: Would-writes, whatever held them back: with no earlier would-write
    #: for their key, or still pending from an earlier run (ticket 05).
    new: int = 0
    pending: int = 0
    cap_exceeded: int = 0
    stopped: int = 0


@dataclass(frozen=True)
class WrongLine:
    """A ``wrong`` annotation on a write decision, by its own-bug key."""

    run_id: int
    source: str
    case: str
    blockage_start: datetime.datetime | None
    part: str | None
    note: str | None
    who: str
    created_at: datetime.datetime
    #: For a case with several results per package: what each is about.
    subject: str | None = None


@dataclass(frozen=True)
class PromotionGroup:
    case: str
    kind: WriteKind
    #: The last runs with a decision for this case and write kind, oldest first.
    lines: list[RunLine] = field(default_factory=list)
    #: The latest ``wrong`` annotations on its decisions, in any run, newest first.
    wrong: list[WrongLine] = field(default_factory=list)


def promotion(store: Store, runs: int = DEFAULT_RUNS) -> list[PromotionGroup]:
    by_group: dict[tuple[str, WriteKind], dict[int, list[WriteDecisionRow]]] = {}
    decisions: dict[int, tuple[WriteKind, WriteDecisionRow]] = {}
    for row in store.write_decisions():
        kind = PROPOSAL_KINDS[row.proposal_class]
        by_group.setdefault((row.case, kind), {}).setdefault(row.run_id, []).append(row)
        decisions[row.case_evaluation_id] = (kind, row)
    wrong: dict[tuple[str, WriteKind], list[WrongLine]] = {}
    for n in store.wrong_annotations():
        if n.case_evaluation_id not in decisions:
            continue
        kind, row = decisions[n.case_evaluation_id]
        shown = wrong.setdefault((row.case, kind), [])
        if len(shown) < WRONG_SHOWN:
            shown.append(
                WrongLine(
                    row.run_id,
                    row.source,
                    row.case,
                    row.blockage_start,
                    n.part,
                    n.note,
                    n.who,
                    n.created_at,
                    row.subject,
                )
            )
    kinds = list(get_args(WriteKind))
    groups = []
    for (case, kind), by_run in sorted(
        by_group.items(), key=lambda g: (g[0][0], kinds.index(g[0][1]))
    ):
        kept = sorted(by_run)[-runs:]
        groups.append(
            PromotionGroup(
                case, kind, [_run_line(by_run[r]) for r in kept], wrong.get((case, kind), [])
            )
        )
    return groups


def _run_line(rows: list[WriteDecisionRow]) -> RunLine:
    first = rows[0]
    held = [r for r in rows if r.outcome in ("would-file", "would-update")]
    written = sum(1 for r in rows if r.outcome in ("filed", "updated"))
    return RunLine(
        first.run_id,
        first.run_started_at,
        first.pipeline_commit,
        first.run_mode,
        yes=sum(1 for r in rows if r.answered == "yes"),
        no=sum(1 for r in rows if r.answered == "no"),
        written=written,
        new=sum(1 for r in held if not r.seen_before),
        pending=sum(1 for r in held if r.seen_before),
        cap_exceeded=sum(1 for r in rows if r.reason == "cap-exceeded"),
        stopped=sum(1 for r in rows if r.reason == "stopped"),
    )


def _run_text(line: RunLine, kind: WriteKind) -> str:
    would = "would-file" if kind == "file" else "would-update"
    answers = f"y {line.yes}, n {line.no}, " if line.mode == "interactive" else ""
    return (
        f"  run {line.run_id} {line.started_at.date().isoformat()} {line.mode} "
        f"{line.pipeline_commit}: {answers}written {line.written}; "
        f"{would} {line.new} new, {line.pending} pending; "
        f"cap-exceeded {line.cap_exceeded}, stopped {line.stopped}"
    )


def _wrong_text(w: WrongLine) -> str:
    start = w.blockage_start.isoformat(" ", "seconds") if w.blockage_start else "no blockage start"
    reason = f"{w.part}: {w.note}" if w.note else f"{w.part}"
    key = " ".join(k for k in (w.source, w.case, w.subject, start) if k)
    return f"    {w.created_at.date().isoformat()} run {w.run_id}, {key}: {reason} ({w.who})"


def render_promotion(groups: list[PromotionGroup], *, runs: int) -> str:
    out = [f"Promotion: per case and write kind, the last {runs} runs with a decision"]
    if not groups:
        out.append("no write decided yet")
    for g in groups:
        out += ["", f"{g.case} {g.kind}"]
        out += [_run_text(line, g.kind) for line in g.lines]
        if g.wrong:
            out.append("  last wrong annotations:")
            out += [_wrong_text(w) for w in g.wrong]
        else:
            out.append("  last wrong annotations: none")
    return "\n".join(out) + "\n"
