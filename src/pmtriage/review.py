"""``pmtriage review`` (ticket 10, slice 15): a person judges a sample of
what an interactive run never shows, one item at a time, and each answer
is recorded at once as annotations through :mod:`pmtriage.annotations`.

Three buckets: ``covered`` case evaluations (does that bug cover this
blockage), failure-extraction answers (excerpt and label), and blocked
packages no case matched (which case should have). An input whose hash
already has an annotation is not offered again.

Measurement only: review builds no Launchpad client and never changes a
decision. A missed blockage is fixed by hand or in the rules; so that it
is not lost, review ends by listing the unreported blockages it recorded.
"""

from __future__ import annotations

import datetime
import os
import random
import shlex
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Literal, get_args

from . import annotations as annotation_writer
from . import buildlog, summary
from .annotations import HUMAN_REVIEWED, Annotation, Assessment, CorrectAnswer, WrongPart
from .interactive import Prompter, TerminalPrompter, ask_bug, ask_note, bug_url, choose
from .partition import MissedBlockage
from .points import bug_coverage, failure_extraction
from .points.bug_coverage import BugCoverageAnswer, BugCoverageInput, CoveringBug
from .points.failure_extraction import FailureExtractionAnswer, FailureExtractionInput, Label
from .store import AnswerRow, CaseRow, Store, StoreError
from .tags import CASE_TAG
from .writer import OWN_RECORD_REASONS

__all__ = ["BUCKETS", "TerminalPrompter", "review", "sample"]

Bucket = Literal["covered", "extraction", "nothing-matched"]
BUCKETS: tuple[Bucket, ...] = get_args(Bucket)
DEFAULT_COUNT = 5
LABELS: tuple[str, ...] = get_args(Label)

Pager = Callable[[str], None]


@dataclass(frozen=True)
class Item:
    """One thing to judge, with its evidence."""

    bucket: Bucket
    source: str
    version: str
    #: ``covered``: the case evaluation; else None.
    case: CaseRow | None = None
    #: ``covered``: the case evaluation's answers; ``extraction``: the one
    #: answer judged.
    answers: list[AnswerRow] = field(default_factory=list)
    #: ``nothing-matched``: the package evaluation judged, and what blocks it.
    package_id: int | None = None
    detail: str = ""
    #: ``extraction``: the whole log, and the 0-based slice of it shown (the
    #: failing stage, or the whole log when it has none). Empty when the
    #: log could not be read from the store.
    log_lines: list[str] = field(default_factory=list)
    shown: tuple[int, int] = (0, 0)

    @property
    def has_stage(self) -> bool:
        """Whether there are log lines to show and select from."""
        return self.shown[0] < self.shown[1]


@dataclass(frozen=True)
class ReviewResult:
    offered: int = 0
    reviewed: int = 0
    unreported: list[str] = field(default_factory=list)


def _sampled(items: list[Item], count: int, rng: random.Random) -> list[Item]:
    return rng.sample(items, min(count, len(items)))


def _covered(store: Store, run_id: int) -> list[Item]:
    done = store.annotated_case_evaluations(run_id)
    return [
        Item("covered", c.source, c.new_version, case=c, answers=store.answers(c.id))
        for c in store.case_evaluations(run_id)
        if c.outcome == "covered" and c.id not in done
    ]


def _log(store: Store, inp: FailureExtractionInput) -> tuple[list[str], tuple[int, int]]:
    try:
        text = buildlog.text(store.read_file(inp.log)).decode("utf-8", "replace")
    except (StoreError, OSError, EOFError):
        return [], (0, 0)
    lines = text.splitlines()
    if inp.stage is None:
        return lines, (0, len(lines))
    return lines, (inp.stage.start, inp.stage.end)


def _extractions(store: Store, run_id: int) -> list[Item]:
    done = store.annotated_answers(run_id)
    items = []
    for a in store.answers_for_run(run_id):
        if a.point != failure_extraction.POINT or a.id in done:
            continue
        if not isinstance(a.input, FailureExtractionInput):
            continue
        lines, shown = _log(store, a.input)
        items.append(
            Item(
                "extraction",
                a.input.source,
                a.input.version,
                answers=[a],
                log_lines=lines,
                shown=shown,
            )
        )
    return items


def _nothing_matched(store: Store, run_id: int) -> list[Item]:
    done = store.annotated_packages(run_id)
    ids = {p.source: p.id for p in store.package_evaluations(run_id)}
    return [
        Item("nothing-matched", s.source, s.new_version, package_id=ids[s.source], detail=s.detail)
        for s in summary.load(store, run_id).sources
        if s.placement.place == "nothing matched" and ids[s.source] not in done
    ]


_GATHER: dict[Bucket, Callable[[Store, int], list[Item]]] = {
    "covered": _covered,
    "extraction": _extractions,
    "nothing-matched": _nothing_matched,
}


def sample(
    store: Store, run_id: int, buckets: Sequence[Bucket], count: int, rng: random.Random
) -> list[Item]:
    """Up to ``count`` items per bucket, in the buckets' order."""
    return [
        item
        for bucket in BUCKETS
        if bucket in buckets
        for item in _sampled(_GATHER[bucket](store, run_id), count, rng)
    ]


# Rendering


def _numbered(lines: list[str], start: int, end: int) -> str:
    return "\n".join(f"{n + 1:6}  {lines[n]}" for n in range(start, end))


def _render_covered(item: Item) -> str:
    c = item.case
    assert c is not None
    out = [f"\n[covered] {c.source} {c.new_version}: {c.case}"]
    if c.detail:
        out.append(f"  {c.detail}")
    if c.blockage_start is not None:
        out.append(f"  blockage start {c.blockage_start.isoformat(' ', 'seconds')}")
    if c.bug is not None:
        out.append(f"  covered by LP: #{c.bug}  {bug_url(c.bug)}")
    covers = _answer_about(item.answers, c.bug)
    if covers is not None and isinstance(covers.input, BugCoverageInput):
        bug = covers.input.bug
        out.append(f"  title: {bug.title}")
        out.append(f"  tags: {', '.join(bug.tags) or '(none)'}")
        verdict = covers.answer.verdict if isinstance(covers.answer, BugCoverageAnswer) else "?"
        out.append(f"  answer: {verdict} ({covers.answerer_kind} {covers.answerer_version})")
    elif c.reason in OWN_RECORD_REASONS:
        out.append(f"  covered by pmtriage's own record ({c.reason})")
    else:
        # A bug found by its task, not by an answer: a MIR's or an
        # allowlist request's task on the dependency.
        out.append(f"  covered by an existing task ({c.reason or 'no reason recorded'})")
    return "\n".join(out)


def _extraction_answer(item: Item) -> tuple[AnswerRow, FailureExtractionInput]:
    a = item.answers[0]
    assert isinstance(a.input, FailureExtractionInput)
    return a, a.input


def _line_numbers(item: Item, excerpt: list[str]) -> list[int | None]:
    """Each excerpt line's number in the log. A block's lines follow one
    another, so each is looked for after the one before it: a blank line
    inside a block is not the stage's first blank line."""
    start, end = item.shown
    numbers: list[int | None] = []
    after = start
    for line in excerpt:
        n = next((n for n in range(after, end) if item.log_lines[n] == line), None)
        if n is None:
            n = next((n for n in range(start, end) if item.log_lines[n] == line), None)
        numbers.append(None if n is None else n + 1)
        after = n + 1 if n is not None else after
    return numbers


def _render_extraction(item: Item) -> str:
    a, inp = _extraction_answer(item)
    out = [f"\n[extraction] {inp.source} {inp.version} on {inp.architecture}"]
    answer = a.answer if isinstance(a.answer, FailureExtractionAnswer) else None
    unsure = f", unsure: {a.unsure_source}" if a.unsure_source else ""
    out.append(f"  answer ({a.answerer_kind} {a.answerer_version}{unsure}):")
    if answer is None or answer.outcome == "unsure":
        out.append("  no excerpt, no label")
    else:
        out.append(f"  label: {answer.label}")
        out.append("  excerpt:")
        for line, n in zip(answer.excerpt, _line_numbers(item, answer.excerpt), strict=True):
            out.append(f"  {n if n is not None else '?':>6}  {line}")
    if not item.log_lines:
        out.append("  log: not in the store")
    elif not item.has_stage:
        out.append("  failing stage: empty")
    else:
        start, end = item.shown
        what = "failing stage" if inp.stage is not None else "log (no Build stage)"
        out.append(
            f"  {what}: lines {start + 1}-{end}; its last lines, for context, not the answer:"
        )
        out.append(_numbered(item.log_lines, max(start, end - 15), end))
    return "\n".join(out)


def _render_package(item: Item) -> str:
    return f"\n[nothing matched] {item.source} {item.version}\n  {item.detail or '(no detail)'}"


# Asking


def _bug_or_none(prompter: Prompter, judged: int | None) -> int | None:
    while True:
        bug = ask_bug(prompter, "Covering bug number, or none: ", none=True)
        if bug is None or bug != judged:
            return bug
        prompter.show(f"refused: LP: #{judged} is the bug judged covering")


def parse_range(text: str, shown: tuple[int, int]) -> tuple[int, int] | None:
    """A 1-based inclusive line range, ``a`` or ``a-b``, inside the shown
    lines, as a 0-based slice; None if it is not one."""
    parts = text.strip().split("-")
    if len(parts) > 2 or not all(p.strip().isascii() and p.strip().isdigit() for p in parts):
        return None
    first, last = int(parts[0]), int(parts[-1])
    start, end = shown
    if not start < first <= last <= end:
        return None
    return first - 1, last


def _excerpt(prompter: Prompter, item: Item) -> list[str]:
    start, end = item.shown
    while True:
        given = prompter.ask(f"Line range of the right excerpt ({start + 1}-{end}, as 12-15): ")
        found = parse_range(given, item.shown)
        if found is not None:
            return item.log_lines[found[0] : found[1]]
        prompter.show(f"refused: {given.strip()!r} is not a line range within {start + 1}-{end}")


def _label(prompter: Prompter) -> Label:
    given = choose(prompter, f"Right label? {', '.join(LABELS)}: ", LABELS)
    for label in get_args(Label):
        if label == given:
            return label  # type: ignore[no-any-return]
    raise AssertionError(given)


def _answer_about(answers: list[AnswerRow], bug: int | None) -> AnswerRow | None:
    for a in answers:
        if (
            a.point == bug_coverage.POINT
            and isinstance(a.input, BugCoverageInput)
            and a.input.bug.id == bug
        ):
            return a
    return None


@dataclass(frozen=True)
class _Judgement:
    """What one answered item records, and the unreported blockage it
    names if any."""

    annotations: list[Annotation]
    unreported: str | None = None


class _AnnotationFactory:
    def __init__(self, who: str, at: datetime.datetime) -> None:
        self.who, self.at = who, at

    def __call__(
        self,
        assessment: Assessment,
        *,
        part: WrongPart | None = None,
        correct: CorrectAnswer | None = None,
        note: str | None = None,
        answer_id: int | None = None,
        case_evaluation_id: int | None = None,
        package_evaluation_id: int | None = None,
    ) -> Annotation:
        return Annotation(
            answer_id=answer_id,
            case_evaluation_id=case_evaluation_id,
            package_evaluation_id=package_evaluation_id,
            assessment=assessment,
            part=part,
            correct_answer=correct,
            source=HUMAN_REVIEWED,
            who=self.who,
            created_at=self.at,
            note=note,
        )


def _judge_covered(
    prompter: Prompter, item: Item, right: bool, make: _AnnotationFactory
) -> _Judgement:
    c = item.case
    assert c is not None
    covers = _answer_about(item.answers, c.bug)
    if right:
        found = [make("right", case_evaluation_id=c.id)]
        if covers is not None:
            found.append(make("right", answer_id=covers.id))
        return _Judgement(found)
    key = choose(
        prompter,
        "What was wrong? [c]ase doesn't apply, [b]ug: another or none covers it, [o]ther: ",
        ("c", "b", "o"),
    )
    if key != "b":
        part: WrongPart = "case" if key == "c" else "other"
        note = ask_note(prompter)
        return _Judgement([make("wrong", part=part, note=note, case_evaluation_id=c.id)])
    other = _bug_or_none(prompter, c.bug)
    note = ask_note(prompter)
    not_cover = BugCoverageAnswer(verdict="does-not-cover")
    found = []
    if covers is not None:
        found.append(
            make("wrong", part="coverage", correct=not_cover, note=note, answer_id=covers.id)
        )
    if other is None:
        if covers is None:
            found.append(
                make(
                    "wrong", part="coverage", correct=not_cover, note=note, case_evaluation_id=c.id
                )
            )
        unreported = f"{c.source} {c.new_version}: {c.case}, LP: #{c.bug} does not cover it"
        return _Judgement(found, unreported)
    about = _answer_about(item.answers, other)
    if about is not None:
        covering = BugCoverageAnswer(verdict="covers")
        found.append(
            make("wrong", part="coverage", correct=covering, note=note, answer_id=about.id)
        )
    else:
        found.append(
            make(
                "wrong",
                part="coverage",
                correct=CoveringBug(bug=other),
                note=note,
                case_evaluation_id=c.id,
            )
        )
    return _Judgement(found)


def _judge_extraction(
    prompter: Prompter, item: Item, right: bool, make: _AnnotationFactory
) -> _Judgement:
    a, _ = _extraction_answer(item)
    if right:
        return _Judgement([make("right", answer_id=a.id)])
    # A check-failed answer is unsure (ticket 03): nothing of it is kept.
    given = a.answer if isinstance(a.answer, FailureExtractionAnswer) else None
    kept = given if given is not None and a.unsure_source is None else None
    can_select = item.has_stage
    keeps_excerpt = kept is not None and bool(kept.excerpt)
    offered = (("e", can_select), ("l", can_select or keeps_excerpt), ("o", True))
    keys = [k for k, ok in offered if ok]
    menu = {"e": "[e]xcerpt", "l": "[l]abel", "o": "[o]ther"}
    key = choose(prompter, f"What was wrong? {', '.join(menu[k] for k in keys)}: ", keys)
    if key == "o":
        return _Judgement([make("wrong", part="other", note=ask_note(prompter), answer_id=a.id)])
    if key == "e":
        excerpt = _excerpt(prompter, item)
        label = kept.label if kept is not None and kept.label else _label(prompter)
        part: WrongPart = "excerpt"
    else:
        label = _label(prompter)
        excerpt = kept.excerpt if kept is not None and kept.excerpt else _excerpt(prompter, item)
        part = "label"
    correct = FailureExtractionAnswer(outcome="found", label=label, excerpt=excerpt)
    note = ask_note(prompter)
    return _Judgement([make("wrong", part=part, correct=correct, note=note, answer_id=a.id)])


def _judge_package(
    prompter: Prompter, item: Item, right: bool, make: _AnnotationFactory
) -> _Judgement:
    if right:
        return _Judgement([make("right", package_evaluation_id=item.package_id)])
    cases = sorted(CASE_TAG)
    given = choose(
        prompter,
        f"Which case should have matched? {', '.join(cases)}, or none (no case yet): ",
        [*cases, "none"],
    )
    missed = MissedBlockage(case=None if given == "none" else given)
    note = ask_note(prompter)
    annotation = make(
        "wrong", part="case", correct=missed, note=note, package_evaluation_id=item.package_id
    )
    which = missed.case or "no case yet"
    return _Judgement(
        [annotation], f"{item.source} {item.version}: blocked, {which} should have matched"
    )


_RENDER: dict[Bucket, Callable[[Item], str]] = {
    "covered": _render_covered,
    "extraction": _render_extraction,
    "nothing-matched": _render_package,
}
_QUESTION: dict[Bucket, str] = {
    "covered": "Does that bug cover this blockage?",
    "extraction": "Are the excerpt and label right?",
    "nothing-matched": "Is it right that no case matched?",
}
#: Each key a question takes, spelled out as the "What was wrong?" menus do.
_KEY_LABELS = {"y": "[y]es", "n": "[n]o", "s": "[s]kip", "q": "[q]uit", "v": "[v]iew stage"}
_JUDGE: dict[Bucket, Callable[[Prompter, Item, bool, _AnnotationFactory], _Judgement]] = {
    "covered": _judge_covered,
    "extraction": _judge_extraction,
    "nothing-matched": _judge_package,
}


def _stage_text(item: Item) -> str:
    _, inp = _extraction_answer(item)
    start, end = item.shown
    header = f"{inp.source} {inp.version} on {inp.architecture}, lines {start + 1}-{end}\n"
    return header + _numbered(item.log_lines, start, end) + "\n"


def page(text: str) -> None:
    """Show ``text`` in ``$PAGER`` (``less`` by default); printed if none runs."""
    command = shlex.split(os.environ.get("PAGER") or "less")
    try:
        subprocess.run(command, input=text, text=True, check=False)
    except OSError:
        print(text)


def review(
    store: Store,
    prompter: Prompter,
    *,
    run_id: int | None = None,
    buckets: Sequence[Bucket] = BUCKETS,
    count: int = DEFAULT_COUNT,
    rng: random.Random | None = None,
    pager: Pager = page,
    who: str | None = None,
    now: Callable[[], datetime.datetime] | None = None,
) -> ReviewResult:
    """Offer the sample of ``run_id`` (the latest by default), recording each
    answer before the next question; ``q`` stops, keeping what was answered."""
    if run_id is None:
        run_id = store.latest_run_id()
        if run_id is None:
            raise StoreError("no run recorded yet")
    items = sample(store, run_id, buckets, count, rng or random.Random())
    who = who or annotation_writer.local_user()
    clock = now or (lambda: datetime.datetime.now(datetime.timezone.utc))
    reviewed = 0
    unreported: list[str] = []
    for n, item in enumerate(items, start=1):
        prompter.show(f"\n({n}/{len(items)})" + _RENDER[item.bucket](item))
        keys = ["y", "n", "s", "q"]
        if item.bucket == "extraction" and item.has_stage:
            keys.append("v")
        question = f"{_QUESTION[item.bucket]} {', '.join(_KEY_LABELS[k] for k in keys)}: "
        while True:
            key = choose(prompter, question, keys)
            if key != "v":
                break
            pager(_stage_text(item))
        if key == "q":
            break
        if key == "s":
            continue
        judgement = _JUDGE[item.bucket](
            prompter, item, key == "y", _AnnotationFactory(who, clock())
        )
        for annotation in judgement.annotations:
            annotation_writer.record(store, annotation)
        reviewed += 1
        if judgement.unreported is not None:
            unreported.append(judgement.unreported)
    return ReviewResult(offered=len(items), reviewed=reviewed, unreported=unreported)


def render_result(result: ReviewResult, run_id: int) -> str:
    if not result.offered:
        return f"Run {run_id}: nothing to review\n"
    out = [f"\nRun {run_id}: {result.reviewed} of {result.offered} reviewed"]
    if result.unreported:
        out.append("Unreported blockages recorded in this review (file or fix by hand):")
        out += [f"  {line}" for line in result.unreported]
    return "\n".join(out) + "\n"
