"""The terminal side of an interactive run (tickets 05, 10): showing a
write in full and reading the ``[y/N]`` answer, and on ``n`` what was wrong.

The prompt primitives (``choose``, ``ask_note``, ``ask_bug``) are shared
with ``pmtriage review``. Plain ``input()``; no curses.
"""

from __future__ import annotations

import sys
import termios
import time
from collections.abc import Callable, Sequence
from typing import Protocol

from .annotations import ProposalResponse, WrongPart
from .proposals import (
    CloseBugProposal,
    FileBugProposal,
    TaskProposal,
    UpdateOtherProposal,
    UpdateOwnProposal,
)
from .store import IntentRow

#: The keys an ``n`` offers, with what each says was wrong (ticket 10).
WRONG_KEYS: dict[str, tuple[WrongPart, str]] = {
    "c": ("case", "[c]ase doesn't apply"),
    "b": ("coverage", "[b]ug already covers it"),
    "e": ("excerpt", "[e]xcerpt"),
    "l": ("label", "[l]abel"),
    "o": ("other", "[o]ther"),
}
#: Offered only when the proposal quotes a failure-extraction answer.
_EXTRACTION_KEYS = {"e", "l"}
#: Back to the ``[y/N]`` question, after a slip there.
_REASK = "r"
_REASK_LABEL = "[r]e-ask"


class Prompter(Protocol):
    def show(self, text: str) -> None: ...

    def ask(self, question: str) -> str: ...


#: Said once by a run, before its first prompt (journal #35).
STOP_NOTICE = (
    "pmtriage: Ctrl-C stops this run safely, at a prompt or between them: "
    "answers given are recorded, a write in progress is finished at the next run."
)


class TerminalPrompter:
    """The real terminal. End of input (Ctrl-D) raises ``EOFError``, which
    stops the run as an interrupt would: no answer is ever guessed.

    ``stop_notice``: say ``STOP_NOTICE`` before the first prompt; a run
    asks for it, ``pmtriage review`` does not.

    ``waited``: the seconds spent so far waiting for answers, which the
    progress counter leaves out of its estimate (journal #36)."""

    def __init__(
        self, *, stop_notice: bool = False, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._notice_due = stop_notice
        self._clock = clock
        self.waited = 0.0

    def _notice(self) -> None:
        if self._notice_due:
            self._notice_due = False
            print(STOP_NOTICE, flush=True)

    def show(self, text: str) -> None:
        self._notice()
        print(text, flush=True)

    def ask(self, question: str) -> str:
        self._notice()
        # Keys pressed while the run was silent would answer this question
        # unseen: a ``y`` typed ahead must never write.
        if sys.stdin.isatty():
            termios.tcflush(sys.stdin, termios.TCIFLUSH)
        asked = self._clock()
        try:
            return input(question)
        finally:
            self.waited += self._clock() - asked


def is_terminal() -> bool:
    """Whether a person can answer: stdin is a terminal. Stdout may be
    piped (``| tee log``): ``input()`` writes its prompt there all the same."""
    return sys.stdin.isatty()


def render_file(proposal: FileBugProposal, *, context: str) -> str:
    """Everything a ``y`` files, in full: never a preview."""
    body = "\n".join(f"    {line}" if line else "" for line in proposal.body.splitlines())
    return (
        f"\n{context}\n"
        f"  target: {proposal.target}\n"
        f"  title:  {proposal.title}\n"
        f"  tags:   {', '.join(proposal.tags)}\n"
        f"  subscribers: {', '.join(proposal.subscribers) or '(none)'}\n"
        f"  assignee: {proposal.assignee or '(none)'}\n"
        + "".join(f"  also affects: {_task(t)}\n" for t in proposal.other_tasks)
        + f"  body:\n{body}"
    )


def render_update(
    proposal: UpdateOtherProposal | UpdateOwnProposal, writes: list[str], *, context: str
) -> str:
    """Everything a ``y`` writes on an existing bug, in full; only an
    edit with a bug number is ever asked."""
    assert proposal.bug is not None
    lines = "\n".join(f"    {w}" for w in writes)
    return f"\n{context}\n  update LP: #{proposal.bug}  {bug_url(proposal.bug)}\n{lines}"


def update_question(proposal: UpdateOtherProposal | UpdateOwnProposal, writes: list[str]) -> str:
    whose = (
        "which pmtriage did not file"
        if isinstance(proposal, UpdateOtherProposal)
        else (f"pmtriage's own for {proposal.shared_key}")
    )
    return f"Write this on bug #{proposal.bug}, {whose}, now? [y/N] "


def updated_line(bug: int) -> str:
    return f"updated LP: #{bug}  {bug_url(bug)}"


def render_update_recovery(
    intent: IntentRow, proposal: UpdateOtherProposal | UpdateOwnProposal, follow_ups: list[str]
) -> str:
    left = "; ".join(follow_ups)
    return (
        f"\nRecovery of intent {intent.id}: {intent.kind} on LP: #{proposal.bug} for "
        f"{intent.source} {intent.filed_version}, intent of {intent.created_at}\n"
        f"  left to do: {left}"
    )


def render_close(proposal: CloseBugProposal, *, context: str) -> str:
    """Everything a ``y`` writes to close one task, in full."""
    comment = "\n".join(f"    {line}" if line else "" for line in proposal.comment.splitlines())
    return (
        f"\n{context}\n"
        f"  close LP: #{proposal.bug}  {bug_url(proposal.bug)}\n"
        f"  task:   {proposal.target}, set {proposal.status}\n"
        f"  comment:\n{comment}"
    )


def close_question(proposal: CloseBugProposal) -> str:
    return (
        f"Set {proposal.target} {proposal.status} on bug #{proposal.bug} "
        "and post the comment now? [y/N] "
    )


def render_comment(proposal: UpdateOwnProposal, *, context: str) -> str:
    """Everything a ``y`` writes for a condition comment: the comment, in full."""
    assert proposal.bug is not None and proposal.comment is not None
    comment = "\n".join(f"    {line}" if line else "" for line in proposal.comment.splitlines())
    return (
        f"\n{context}\n"
        f"  comment on LP: #{proposal.bug}  {bug_url(proposal.bug)}\n"
        f"  comment:\n{comment}"
    )


def comment_question(proposal: UpdateOwnProposal) -> str:
    return f"Write this on bug #{proposal.bug}, pmtriage's own, its condition changed, now? [y/N] "


def ask_close(prompter: Prompter, text: str, question: str) -> ProposalResponse:
    """Show ``text``, ask ``question``; a no asks only for a reason: a close,
    or a condition comment, judges no interpretation answer."""
    prompter.show(text)
    if confirmed(prompter, question):
        return ProposalResponse(assessment="right")
    return ProposalResponse(assessment="wrong", part="other", note=ask_note(prompter))


def closed_line(bug: int, status: str) -> str:
    return f"closed ({status}) LP: #{bug}  {bug_url(bug)}"


def render_close_recovery(intent: IntentRow, proposal: CloseBugProposal, left: list[str]) -> str:
    return (
        f"\nRecovery of intent {intent.id}: close on LP: #{proposal.bug} for "
        f"{intent.source}, intent of {intent.created_at}\n"
        f"  left to do: {'; '.join(left)}"
    )


def _task(task: TaskProposal) -> str:
    status = f", set {task.status}" if task.status else ""
    who = f", assigned ~{task.assignee}" if task.assignee else ", unassigned"
    return f"{task.target}{status}{who}"


def bug_url(bug: int) -> str:
    return f"https://bugs.launchpad.net/bugs/{bug}"


def filed_line(bug: int) -> str:
    """Said right after a yes created the bug."""
    return f"filed LP: #{bug}  {bug_url(bug)}"


def file_question(proposal: FileBugProposal) -> str:
    """Say exactly what a yes does, on Launchpad, as the token's owner."""
    subs = ", ".join(f"~{s}" for s in proposal.subscribers)
    extra = f", subscribing {subs}" if subs else ""
    if proposal.assignee:
        extra += f", assigning ~{proposal.assignee} (or subscribing them if Launchpad refuses)"
    for task in proposal.other_tasks:
        extra += f", adding a task on {task.target}"
        if task.status:
            extra += f" set {task.status}"
    return f"File this bug against {proposal.target} on Launchpad now{extra}? [y/N] "


def render_recovery(
    intent: IntentRow,
    proposal: FileBugProposal,
    bug: int,
    follow_ups: list[str],
    *,
    adopted: bool,
) -> str:
    """A filing recovery is about to finish: which bug, and what is left."""
    key = intent.key
    assert key is not None  # a filing intent has its key
    how = "adopted: the one bug found" if adopted else "its number on record"
    left = "; ".join(follow_ups)
    return (
        f"\nRecovery of intent {intent.id}: {key.source} {intent.filed_version}, "
        f"{key.case}, blocked since {key.blockage_start}\n"
        f"  LP: #{bug} ({how}), intent of {intent.created_at}\n"
        f"  title:  {proposal.title}\n"
        f"  left to do: {left}"
    )


def recovery_question(bug: int, follow_ups: list[str]) -> str:
    left = ", ".join(follow_ups)
    return f"Finish bug #{bug} on Launchpad now: {left}? [y/N] "


def confirmed(prompter: Prompter, question: str) -> bool:
    """A ``[y/N]`` answer: ``y`` or ``yes`` is a yes, ``n``, ``no`` or an
    empty answer a no; anything else (``yy``) asks again."""
    while True:
        given = prompter.ask(question).strip().lower()
        if given in ("y", "yes"):
            return True
        if given in ("", "n", "no"):
            return False


def choose(prompter: Prompter, question: str, keys: Sequence[str]) -> str:
    """Ask until the answer is one of ``keys`` (case-insensitive)."""
    while True:
        given = prompter.ask(question).strip().lower()
        if given in keys:
            return given


def ask_note(prompter: Prompter) -> str | None:
    return prompter.ask("Reason (optional): ").strip() or None


def ask_bug(prompter: Prompter, question: str, *, none: bool = False) -> int | None:
    """A bug number (``#`` allowed); with ``none``, the word none is None."""
    while True:
        given = prompter.ask(question).strip().lstrip("#").lower()
        if none and given == "none":
            return None
        # ASCII only: "²" is a digit to isdigit(), not to int().
        if given.isascii() and given.isdigit() and int(given) > 0:
            return int(given)


def ask_proposal(
    prompter: Prompter, text: str, question: str, *, extracted: tuple[str, ...] = ()
) -> ProposalResponse:
    """Show ``text``, ask ``question``; on anything but yes, ask what was
    wrong. ``extracted`` names the architectures whose failure-extraction
    answer the proposal quotes: only then are ``e`` and ``l`` offered.
    ``r`` there asks ``question`` again, for a slip at ``[y/N]``: nothing
    is recorded before this returns."""
    prompter.show(text)
    keys = {k: v for k, v in WRONG_KEYS.items() if extracted or k not in _EXTRACTION_KEYS}
    menu = ", ".join([label for _, label in keys.values()] + [_REASK_LABEL])
    while True:
        if confirmed(prompter, question):
            return ProposalResponse(assessment="right")
        key = choose(prompter, f"What was wrong? {menu}: ", [*keys, _REASK])
        if key != _REASK:
            break
    part = keys[key][0]
    architecture = None
    if key in _EXTRACTION_KEYS:
        architecture = extracted[0] if len(extracted) == 1 else None
        if architecture is None:
            architecture = choose(
                prompter, f"Which architecture? {', '.join(extracted)}: ", extracted
            )
    bug = ask_bug(prompter, "Covering bug number: ") if part == "coverage" else None
    note = ask_note(prompter)
    return ProposalResponse(
        assessment="wrong", part=part, bug=bug, architecture=architecture, note=note
    )
