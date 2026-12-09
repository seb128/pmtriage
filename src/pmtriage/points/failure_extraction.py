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
HEURISTIC_VERSION = "alpha-2"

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

#: The most lines one quoted block holds.
MAX_BLOCK = 20

#: How many characters of one excerpt line a bug quotes (a test's captured
#: output can make a 6 KB line, design journal #24); the answer keeps the
#: whole line, so the verbatim check still holds.
MAX_QUOTED_LINE = 240


def quoted(line: str) -> str:
    """``line`` as a bug quotes it: cut at ``MAX_QUOTED_LINE`` characters."""
    if len(line) <= MAX_QUOTED_LINE:
        return line
    return line[:MAX_QUOTED_LINE] + " [...]"


Block = Callable[[list[str], int], list[str]]


def _one(lines: list[str], i: int) -> list[str]:
    return [lines[i]]


def _continued(lines: list[str], i: int) -> list[str]:
    """The line and the indented lines right after it that continue it
    (``ERROR: Unrecognized options`` and the option it names)."""
    out = [lines[i]]
    for line in lines[i + 1 : i + MAX_BLOCK]:
        if not line.strip() or not line[0].isspace():
            break
        out.append(line)
    return out


def _until(stop: str, *, skip_first: str | None = None) -> Block:
    """A block from the matched line to the line before ``stop``, trailing
    blank lines dropped; a ``skip_first`` line (a separator right below a
    header) is passed over, once, and not quoted."""
    stop_re = re.compile(stop)
    skip_re = re.compile(skip_first) if skip_first else None

    def block(lines: list[str], i: int) -> list[str]:
        out = [lines[i]]
        skipping = skip_re
        for line in lines[i + 1 : i + 1 + 2 * MAX_BLOCK]:
            if skipping is not None and skipping.search(line):
                skipping = None
                continue
            if stop_re.search(line) or len(out) == MAX_BLOCK:
                break
            out.append(line)
        while len(out) > 1 and not out[-1].strip():
            out.pop()
        return out

    return block


_SEPARATOR = r"^(-{20,}|={20,})$"

#: (label, [(pattern, block), ...]) in order: the first label with a
#: matching line wins, so specific kinds come before the generic ones; within
#: a label, the first pattern with a matching line wins, so a block (a test's
#: ``FAIL:`` header and traceback) and an ``error:`` come before a one-line
#: summary or a ``warning:``. Builder failures are looked for apart, first.
SIGNATURES: list[tuple[Label, list[tuple[str, Block]]]] = [
    (
        "testsuite-failure",
        [
            # Python unittest: the header, the test's docstring, traceback.
            (r"^(FAIL|ERROR): \S+ \(", _until(_SEPARATOR, skip_first=_SEPARATOR)),
            # Rust: the failing test's output down to its assertion.
            (
                r"^---- \S+ stdout ----$",
                _until(r"^stack backtrace:|^note: |^failures:$"),
            ),
            # Perl's prove: which test files failed, and how.
            (r"^Test Summary Report$", _until(r"^Files=\d+", skip_first=r"^-+$")),
            # Not ninja's ``FAILED: <object>``: a compile step, not a test.
            (
                r"^(?!FAILED: )(.*\bFAILED\b.*\btests?\b|.*Tests? failed|"
                r".*test\(s\) failed|.*assert(ion)? failed)",
                _one,
            ),
            # Meson's summary line of a failing test.
            (r"^\s*\d+/\d+ \S+\s+FAIL\b", _one),
            # cargo's conclusion, only when no test's own block is found.
            (r"^error: test failed, to rerun pass", _one),
        ],
    ),
    (
        "dpkg-gensymbols-mismatch",
        [
            (r"dpkg-gensymbols:\s*error:", _one),
            (r"some symbols or patterns disappeared|symbols? file.*doesn't match", _one),
            (r"dpkg-gensymbols:\s*warning:", _one),
        ],
    ),
    (
        "dh-missing-files",
        [
            (
                r"dh_missing.*(not installed|files in debian/tmp)|dh_missing: error:|"
                r"dh_install:.*missing files|cannot copy.*No such file",
                _one,
            ),
        ],
    ),
    (
        # The old matcher's missing-library-or-header: a compiler error.
        "compiler-error",
        [
            (
                r"cannot find -l\S+|fatal error:\s.*\.h: No such file|"
                r"No such file or directory.*\.(so|h)\b",
                _one,
            ),
        ],
    ),
    (
        "configure-error",
        [
            # CMake's list of what is missing, down to its CMake Error.
            (
                r"^-- The following REQUIRED packages have not been found:",
                _until(r"^-- |^Call Stack"),
            ),
            (r"CMake Error", _continued),
            (r"configure:\s*error:|meson\.build:.*ERROR", _one),
        ],
    ),
    (
        # A compiler's diagnostic shape only (journal #32): ``file:line:``
        # (gcc, javac, also under an ant ``[javac]`` prefix), ``file(line):``
        # (nvcc), rustc's ``error[E0425]:``, the compiler driver's own.
        "compiler-error",
        [
            (
                r"^\s*(\[[\w:]+\]\s+)?\S+(:\d+(:\d+)?|\(\d+\)): (fatal )?error:|"
                # Case-sensitive: not PHP's ``Fatal error:``.
                r"(?-i:fatal error:)|internal compiler error|^error\[E\d{4}\]:",
                _one,
            ),
            # The linker: the symbol it missed before collect2's summary.
            (r"undefined reference to", _one),
            (
                r"^([\w.-]*-)?(cc1\w*|gcc|g\+\+|clang\+*|<command-line>|collect2)(-\d+)?: error:",
                _one,
            ),
        ],
    ),
    (
        # The catch-all: an error said in any case, or a program's uncaught
        # exception; quoted, but not called a compiler error (journal #32).
        "other",
        [
            (r"\berror:\s", _continued),
            (r"^[A-Za-z_][\w.]*(Error|Exception): ", _one),
        ],
    ),
]

_BUILDER_RE = re.compile(r"E: Build killed with signal|No space left on device", re.I)
_COMPILED = [
    (label, [(re.compile(pattern, re.IGNORECASE), block) for pattern, block in patterns])
    for label, patterns in SIGNATURES
]
_CONCLUSION_RE = re.compile(r"dpkg-buildpackage: error|E: Build failure|Build killed", re.I)
#: debhelper's echo of the command it runs (``   dh_auto_test -a``), or of
#: a rules target it hands over to (``   debian/rules override_dh_auto_test``):
#: where a step starts. debhelper names hold digits and hyphens too
#: (``dh_python3``, ``dh_bash-completion``).
_ECHO_RE = re.compile(r"^   (dh_[\w-]+|debian/rules [\w-]+)(\s|$)")
#: Lines that say a step failed, not why: never evidence (journal #22, #23).
#: ``dh_missing: error:`` says why (files not installed), so it is not one.
_WRAPPER_RE = re.compile(
    r"^\s*(dpkg-buildpackage|dh_(?!missing:)[\w-]+): error:|"
    r"^\s*make(\[\d+\])?: \*\*\* |^E: pybuild "
)
#: Where a step's failure shows first: make giving up on a target (with
#: parallel jobs, the first of several), CMake stopping, or a debhelper
#: command's own error.
_FAILED_RE = re.compile(
    r"^\s*make(\[\d+\])?: \*\*\* .*Error \d+|^-- Configuring incomplete|"
    r"^\s*dh_[\w-]+: error:"
)
_CMAKE_INCOMPLETE_RE = re.compile(r"^-- Configuring incomplete")
_TEST_STEP_RE = re.compile(r"dh_auto_test")


class Window(Model):
    """Where the heuristic looks: the end of the step that failed."""

    lines: list[str]
    #: The step that failed runs the tests (``dh_auto_test`` or its
    #: override), so a failure it cannot otherwise name is the testsuite's.
    test_step: bool


def trim(lines: list[str], max_lines: int = 500, context: int = 150) -> Window:
    """The window of a stage where the root cause sits: the step that
    failed, from ``context`` lines above where its failure first shows (the
    first ``make: ***``, a debhelper ``error:``), never above the step's own
    echo (or, without one, the stage's last ``max_lines``), down to the stage's
    last conclusion line (``dpkg-buildpackage: error``), or its last line: with
    parallel jobs, a compiler's error can come out after make's. CMake's
    ``Configuring incomplete`` ends it, before the ``CMakeCache.txt`` dump
    that follows."""
    if not lines:
        return Window(lines=[], test_step=False)
    offset = max(0, len(lines) - max_lines)
    end = next(
        (i for i in range(len(lines) - 1, offset - 1, -1) if _CONCLUSION_RE.search(lines[i])),
        len(lines) - 1,
    )
    echo = next((i for i in range(end, -1, -1) if _ECHO_RE.match(lines[i])), None)
    # Without an echo (a rules file without dh), the tail bounds the step.
    step_start = offset if echo is None else echo + 1
    failed = next((i for i in range(step_start, end + 1) if _FAILED_RE.search(lines[i])), end)
    stop = next((i for i in range(failed, end + 1) if _CMAKE_INCOMPLETE_RE.match(lines[i])), end)
    window = lines[max(step_start, failed - context) : stop + 1]
    # The step runs the tests if its echo or a line saying it failed names
    # dh_auto_test (make's line can come before ``dh_auto_test: error:``).
    said = [lines[echo]] if echo is not None else []
    said += [line for line in lines[failed : end + 1] if _WRAPPER_RE.search(line)]
    return Window(lines=window, test_step=any(_TEST_STEP_RE.search(line) for line in said))


def heuristic(inp: FailureExtractionInput, log: list[str]) -> FailureExtractionAnswer:
    """The alpha answerer: the regex signatures over the end of the step
    that failed; no match declines (unsure)."""
    if inp.stage is None:
        return UNSURE
    stage = log[inp.stage.start : inp.stage.end]
    for line in stage[-500:]:
        if _BUILDER_RE.search(line):
            return FailureExtractionAnswer(outcome="found", label=BUILDER_FAILURE, excerpt=[line])
    window = trim(stage)
    lines = window.lines
    evidence = [i for i, line in enumerate(lines) if not _evidence_excluded(line)]
    for label, patterns in _COMPILED:
        for pattern, block in patterns:
            for i in evidence:
                if pattern.search(lines[i]):
                    if label == "other" and window.test_step:
                        label = "testsuite-failure"
                    return FailureExtractionAnswer(
                        outcome="found", label=label, excerpt=block(lines, i)
                    )
    return UNSURE


def _evidence_excluded(line: str) -> bool:
    """A command echo or a line saying a step failed: never evidence."""
    return bool(_ECHO_RE.match(line) or _WRAPPER_RE.search(line))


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
