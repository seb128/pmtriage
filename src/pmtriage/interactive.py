"""The terminal side of an interactive run (tickets 05, 10): showing a
write in full and reading the ``[y/N]`` answer, and on ``n`` what was wrong.

Shared later with ``pmtriage review``. Plain ``input()``; no curses.
"""

from __future__ import annotations

import sys
from typing import Protocol

from .annotations import Review, WrongPart
from .proposals import FileBugProposal

#: The keys an ``n`` offers, with what each says was wrong (ticket 10).
#: ``e`` (excerpt) and ``l`` (label) join them with failure extraction.
WRONG_KEYS: dict[str, tuple[WrongPart, str]] = {
    "c": ("case", "[c]ase doesn't apply"),
    "b": ("coverage", "[b]ug already covers it"),
    "o": ("other", "[o]ther"),
}


class Prompter(Protocol):
    def show(self, text: str) -> None: ...

    def ask(self, question: str) -> str: ...


class TerminalPrompter:
    """The real terminal. End of input (Ctrl-D) raises ``EOFError``, which
    stops the run as an interrupt would: no answer is ever guessed."""

    def show(self, text: str) -> None:
        print(text, flush=True)

    def ask(self, question: str) -> str:
        return input(question)


def is_terminal() -> bool:
    """Whether a person can answer: both stdin and stdout are a terminal."""
    return sys.stdin.isatty() and sys.stdout.isatty()


def render_file(proposal: FileBugProposal, *, context: str) -> str:
    """Everything a ``y`` files, in full: never a preview."""
    body = "\n".join(f"    {line}" if line else "" for line in proposal.body.splitlines())
    return (
        f"\n{context}\n"
        f"  target: {proposal.target}\n"
        f"  title:  {proposal.title}\n"
        f"  tags:   {', '.join(proposal.tags)}\n"
        f"  subscribers: {', '.join(proposal.subscribers) or '(none)'}\n"
        f"  body:\n{body}"
    )


def file_question(proposal: FileBugProposal) -> str:
    """Say exactly what a yes does, on Launchpad, as the token's owner."""
    subs = ", ".join(f"~{s}" for s in proposal.subscribers)
    extra = f", subscribing {subs}" if subs else ""
    return f"File this bug against {proposal.target} on Launchpad now{extra}? [y/N] "


def confirmed(prompter: Prompter, question: str) -> bool:
    """A ``[y/N]`` answer: only ``y`` or ``yes`` is a yes."""
    return prompter.ask(question).strip().lower() in ("y", "yes")


def review(prompter: Prompter, text: str, question: str) -> Review:
    """Show ``text``, ask ``question``; on anything but yes, ask what was wrong."""
    prompter.show(text)
    if confirmed(prompter, question):
        return Review(verdict="right")
    menu = ", ".join(label for _, label in WRONG_KEYS.values())
    while True:
        key = prompter.ask(f"What was wrong? {menu}: ").strip().lower()
        if key in WRONG_KEYS:
            break
    part = WRONG_KEYS[key][0]
    bug = None
    if part == "coverage":
        while bug is None:
            given = prompter.ask("Covering bug number: ").strip().lstrip("#")
            if given.isdigit() and int(given) > 0:
                bug = int(given)
    note = prompter.ask("Reason (optional): ").strip() or None
    return Review(verdict="wrong", part=part, bug=bug, note=note)
