"""Interpretation point **failure extraction** (tickets 02, 03): which lines
of a "Failed to build" log say why the package's own build failed, and
what kind of failure it is.

The input is the failing ``build`` stage of the log, with the package,
version and architecture. The answer is *found* (log lines quoted
verbatim and a label from a fixed list) or *unsure*. A found answer must
pass the checks: every line is a whole line of the log, inside the stage.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Literal

from pydantic import Field, model_validator

from ..model import Model

POINT = "failure-extraction"

#: Bumped whenever the heuristic's rules change, so answers can be compared
#: per version (ticket 10).
HEURISTIC_VERSION = "alpha-1"

#: The fixed label list (ticket 02). ``builder-failure`` files nothing.
Label = Literal[
    "testsuite-failure",
    "compiler-error",
    "dpkg-gensymbols-mismatch",
    "configure-error",
    "dh-missing-files",
    "builder-failure",
    "other",
]
BUILDER_FAILURE: Label = "builder-failure"

#: An sbuild stage header's title line, between two ``+---+`` rules.
_HEADER_RE = re.compile(r"^\| (\S.*?)\s{2,}\S.*\|$")
_RULE = "+" + "-" * 78 + "+"
#: The stage whose failure is the package's own (ticket 02).
BUILD_STAGE_TITLE = "Build"


class Stage(Model):
    """A line range of the log, as Python slices it: ``start`` is the line
    after the stage header, ``end`` the next header's first line."""

    start: int
    end: int


def _headers(lines: list[str]) -> list[tuple[int, str]]:
    """Each stage header as (index of its first rule, title)."""
    found = []
    for i in range(len(lines) - 2):
        if lines[i] == _RULE and lines[i + 2] == _RULE:
            m = _HEADER_RE.match(lines[i + 1])
            if m:
                found.append((i, m.group(1)))
    return found


def failing_stage(log: str) -> Stage | None:
    """The ``Build`` stage of an sbuild log; None if the log has none."""
    lines = log.splitlines()
    headers = _headers(lines)
    for n, (at, title) in enumerate(headers):
        if title == BUILD_STAGE_TITLE:
            end = headers[n + 1][0] if n + 1 < len(headers) else len(lines)
            return Stage(start=at + 3, end=end)
    return None


class FailureExtractionInput(Model):
    """What the point is asked about. The log itself is in the store under
    its SHA-256 name; the stage is a line range of it."""

    source: str
    version: str
    architecture: str
    log: str = Field(pattern=r"^[0-9a-f]{64}$")
    #: None when the log has no ``Build`` section: nothing to read.
    stage: Stage | None


class FailureExtractionAnswer(Model):
    """*found*: whole log lines, verbatim, and a label; or *unsure*."""

    outcome: Literal["found", "unsure"]
    label: Label | None = None
    excerpt: list[str] = []

    @model_validator(mode="after")
    def _shape(self) -> FailureExtractionAnswer:
        has_label, has_lines = self.label is not None, bool(self.excerpt)
        if self.outcome == "found" and not (has_label and has_lines):
            raise ValueError("a found answer has a label and lines")
        if self.outcome == "unsure" and (has_label or has_lines):
            raise ValueError("an unsure answer has neither a label nor lines")
        return self


UNSURE = FailureExtractionAnswer(outcome="unsure")

#: (type, loc) pairs, as Pydantic names validation errors (ticket 03).
Errors = list[tuple[str, list[str | int]]]


class Extraction(Model):
    """One answer as recorded: what the answerer said, and why it is unsure
    if it is (it declined, or its answer failed a check)."""

    input: FailureExtractionInput
    answer: FailureExtractionAnswer
    unsure_source: Literal["declined", "check-failed"] | None = None
    errors: Errors | None = None

    @property
    def effective(self) -> FailureExtractionAnswer:
        """The answer the bug is built from: unsure when it failed a check."""
        return UNSURE if self.unsure_source == "check-failed" else self.answer


def in_proposal(answer: FailureExtractionAnswer, unsure_source: str | None) -> bool:
    """Whether a bug proposal quotes this answer: found, passed its checks,
    and not a builder failure (whose architecture is not filed for)."""
    return unsure_source is None and answer.outcome == "found" and answer.label != BUILDER_FAILURE


Answerer = Callable[[FailureExtractionInput, list[str]], FailureExtractionAnswer]

#: (label, pattern) in order: the first label with a matching line wins, so
#: specific kinds come before the generic compiler ``error:``. Builder
#: failures come first: a full disk or a killed build makes other errors.
SIGNATURES: list[tuple[Label, str]] = [
    (
        BUILDER_FAILURE,
        r"E: Build killed with signal|No space left on device",
    ),
    (
        "testsuite-failure",
        r"dh_auto_test|make(\[\d+\])?:\s.*\bError\b.*\bcheck\b|"
        r"\bFAILED\b.*\btests?\b|Test(s)? failed|assert(ion)? failed",
    ),
    (
        "dpkg-gensymbols-mismatch",
        r"dpkg-gensymbols:\s*(error|warning):|symbols? file.*doesn't match|"
        r"some symbols or patterns disappeared",
    ),
    (
        "dh-missing-files",
        r"dh_missing.*(not installed|files in debian/tmp)|dh_missing: error:|"
        r"dh_install:.*missing files|cannot copy.*No such file",
    ),
    (
        # The old matcher's missing-library-or-header: a compiler error.
        "compiler-error",
        r"cannot find -l\S+|fatal error:\s.*\.h: No such file|"
        r"No such file or directory.*\.(so|h)\b",
    ),
    (
        "configure-error",
        r"configure:\s*error:|meson\.build:.*ERROR|CMake Error",
    ),
    (
        # Not the wrapper lines saying a step failed (``dh_auto_build: error:
        # make returned exit code 2``): they say that it failed, not why.
        "compiler-error",
        r"^(?!\s*(dpkg-buildpackage|dh_[a-z_]+): error:).*"
        r"(\berror:\s|fatal error:|internal compiler error)",
    ),
]

_COMPILED = [(label, re.compile(pattern, re.IGNORECASE)) for label, pattern in SIGNATURES]
_CONCLUSION_RE = re.compile(r"dpkg-buildpackage: error|E: Build failure|Build killed", re.I)


def trim(lines: list[str], max_lines: int = 500, context: int = 150) -> list[str]:
    """The failure-relevant end of a stage: a window reaching ``context``
    lines back from its last conclusion line (``dpkg-buildpackage: error``),
    where the root cause sits; the last ``max_lines`` if there is none."""
    tail = lines[-max_lines:]
    for i in range(len(tail) - 1, -1, -1):
        if _CONCLUSION_RE.search(tail[i]):
            return tail[max(0, i - context) : i + 5]
    return tail


def heuristic(inp: FailureExtractionInput, log: list[str]) -> FailureExtractionAnswer:
    """The alpha answerer: the regex signatures over the trimmed stage; no
    match declines (unsure)."""
    if inp.stage is None:
        return UNSURE
    window = trim(log[inp.stage.start : inp.stage.end])
    for label, pattern in _COMPILED:
        for line in window:
            if pattern.search(line):
                return FailureExtractionAnswer(outcome="found", label=label, excerpt=[line])
    return UNSURE


def check(inp: FailureExtractionInput, log: list[str], answer: FailureExtractionAnswer) -> Errors:
    """Every excerpt line is a whole line of the log, inside the stage."""
    everywhere = set(log)
    inside = set(log[inp.stage.start : inp.stage.end]) if inp.stage else set()
    errors: Errors = []
    for i, line in enumerate(answer.excerpt):
        if line not in everywhere:
            errors.append(("not_verbatim", ["excerpt", i]))
        elif line not in inside:
            errors.append(("outside_stage", ["excerpt", i]))
    return errors


def extract(
    inp: FailureExtractionInput, log: str, *, answerer: Answerer = heuristic
) -> Extraction:
    """Ask ``answerer`` about ``log`` and check what it says."""
    lines = log.splitlines()
    answer = answerer(inp, lines)
    if answer.outcome == "unsure":
        return Extraction(input=inp, answer=answer, unsure_source="declined")
    errors = check(inp, lines, answer)
    if errors:
        return Extraction(input=inp, answer=answer, unsure_source="check-failed", errors=errors)
    return Extraction(input=inp, answer=answer)
