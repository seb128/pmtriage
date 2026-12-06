"""``pmtriage report``: read-only views of the store (ticket 10).

``accuracy``: per interpretation point and answerer version, raw counts
over the distinct inputs it was asked. ``promotion``: per case and write
kind, one line per run, the figures a promotion commit quotes (ticket 05).
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from typing import Protocol, get_args

from .model import Answer, RunMode, WriteKind
from .store import MissingFilingRow, Store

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
    #: Writes attempted that Launchpad did not take (``write-failed``).
    write_failed: int = 0


class _Decided(Protocol):
    """A write decision, of a case evaluation or of an own-bug task."""

    @property
    def run_id(self) -> int: ...
    @property
    def run_started_at(self) -> datetime.datetime: ...
    @property
    def run_mode(self) -> RunMode: ...
    @property
    def pipeline_commit(self) -> str: ...
    @property
    def outcome(self) -> str: ...
    @property
    def reason(self) -> str | None: ...
    @property
    def seen_before(self) -> bool: ...
    @property
    def answered(self) -> Answer | None: ...


#: Outcomes of a write made, and of one held back, whatever the record.
_WRITTEN = ("filed", "updated", "closed", "commented")
_HELD = ("would-file", "would-update", "would-close", "would-comment")


@dataclass(frozen=True)
class _ReconstructedFiling:
    """A ``_Decided`` for a filing whose case evaluation a crash or Ctrl-C
    left unwritten (``MissingFilingRow``): always ``filed``, since its bug
    exists on Launchpad; ``seen_before`` does not apply to a write made, so
    it is unused."""

    row: MissingFilingRow

    @property
    def run_id(self) -> int:
        return self.row.run_id

    @property
    def run_started_at(self) -> datetime.datetime:
        return self.row.run_started_at

    @property
    def run_mode(self) -> RunMode:
        return self.row.run_mode

    @property
    def pipeline_commit(self) -> str:
        return self.row.pipeline_commit

    @property
    def outcome(self) -> str:
        return "filed"

    @property
    def reason(self) -> str | None:
        return None

    @property
    def seen_before(self) -> bool:
        return False

    @property
    def answered(self) -> Answer | None:
        return self.row.answered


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
class DeclinedLine:
    """The reason given for an interactive ``n`` on a close or an update
    comment: kept on its check, not as an annotation (slice 17)."""

    run_id: int
    bug: int
    package: str
    note: str
    created_at: datetime.datetime


@dataclass(frozen=True)
class PromotionGroup:
    case: str
    kind: WriteKind
    #: The last runs with a decision for this case and write kind, oldest first.
    lines: list[RunLine] = field(default_factory=list)
    #: The latest ``wrong`` annotations on its decisions, in any run, newest first.
    wrong: list[WrongLine] = field(default_factory=list)
    #: The latest reasons given for an ``n`` on a close or an update
    #: comment, in any run, newest first.
    declined: list[DeclinedLine] = field(default_factory=list)


def promotion(store: Store, runs: int = DEFAULT_RUNS) -> list[PromotionGroup]:
    by_group: dict[tuple[str, WriteKind], dict[int, list[_Decided]]] = {}
    decisions = {}
    for row in store.write_decisions():
        kind = PROPOSAL_KINDS[row.proposal_class]
        by_group.setdefault((row.case, kind), {}).setdefault(row.run_id, []).append(row)
        decisions[row.case_evaluation_id] = (kind, row)
    for missing in store.missing_filing_evaluations():
        # The bug reached Launchpad, but a crash or Ctrl-C left no case
        # evaluation to count it from (backlog "Filings a crash left
        # without a case evaluation"): reconstructed from the intent, whose
        # answer (if any) was committed before any write.
        by_group.setdefault((missing.case, "file"), {}).setdefault(missing.run_id, []).append(
            _ReconstructedFiling(missing)
        )
    declined: dict[tuple[str, WriteKind], list[DeclinedLine]] = {}
    for own in store.own_bug_write_decisions():
        by_group.setdefault((own.case, own.kind), {}).setdefault(own.run_id, []).append(own)
        if own.answered == "no" and own.note:
            declined.setdefault((own.case, own.kind), []).append(
                DeclinedLine(own.run_id, own.bug, own.package, own.note, own.created_at)
            )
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
        # Rows come oldest first: the newest reasons are the last ones.
        reasons = declined.get((case, kind), [])[::-1][:WRONG_SHOWN]
        groups.append(
            PromotionGroup(
                case,
                kind,
                [_run_line(by_run[r]) for r in kept],
                wrong.get((case, kind), []),
                reasons,
            )
        )
    return groups


def _run_line(rows: list[_Decided]) -> RunLine:
    first = rows[0]
    held = [r for r in rows if r.outcome in _HELD]
    written = sum(1 for r in rows if r.outcome in _WRITTEN)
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
        write_failed=sum(1 for r in rows if r.reason == "write-failed"),
    )


#: What a write held back is called, per write kind (a would-comment is
#: an ``update-own`` held back).
_WOULD: dict[WriteKind, str] = {
    "file": "would-file",
    "close": "would-close",
    "update-own": "would-update",
    "update-other": "would-update",
}


def _run_text(line: RunLine, kind: WriteKind) -> str:
    answers = f"y {line.yes}, n {line.no}, " if line.mode == "interactive" else ""
    written = "closed" if kind == "close" else "written"
    return (
        f"  run {line.run_id} {line.started_at.date().isoformat()} {line.mode} "
        f"{line.pipeline_commit}: {answers}{written} {line.written}; "
        f"{_WOULD[kind]} {line.new} new, {line.pending} pending; "
        f"cap-exceeded {line.cap_exceeded}, stopped {line.stopped}, "
        f"write-failed {line.write_failed}"
    )


def _declined_text(d: DeclinedLine) -> str:
    return (
        f"    {d.created_at.date().isoformat()} run {d.run_id}, LP: #{d.bug} {d.package}: {d.note}"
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
        # A close's n is no annotation (slice 17); an update-own is a join,
        # annotated, or a condition comment, whose n is kept on its check.
        if g.kind != "close":
            if g.wrong:
                out.append("  last wrong annotations:")
                out += [_wrong_text(w) for w in g.wrong]
            else:
                out.append("  last wrong annotations: none")
        if g.kind in ("close", "update-own"):
            if g.declined:
                out.append("  last n reasons:")
                out += [_declined_text(d) for d in g.declined]
            else:
                out.append("  last n reasons: none")
    return "\n".join(out) + "\n"
