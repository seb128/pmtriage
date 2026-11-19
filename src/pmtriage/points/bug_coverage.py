"""Interpretation point **bug coverage** (tickets 02, 04): does this one
candidate bug already report the problem pmtriage is about to file?

The answer is ``covers``, ``does-not-cover`` or ``unsure``. Nothing can
check it, so unsure comes only from the answerer. The alpha answerer is a
heuristic, in order:

1. created before the blockage start, no open development-series task on
   this source, and no mention of the candidate version: ``does-not-cover``;
2. carries the case's tag: ``covers``;
3. anything else: ``unsure``.
"""

from __future__ import annotations

import datetime
import re
from typing import Literal

from pydantic import Field

from .. import tags
from ..lp_read import Bug
from ..model import Model

POINT = "bug-coverage"

#: Bumped whenever the heuristic's rules change, so answers can be compared
#: per version (ticket 10).
HEURISTIC_VERSION = "alpha-4"

Verdict = Literal["covers", "does-not-cover", "unsure"]


class Problem(Model):
    """What pmtriage is about to file."""

    case: str
    source: str
    version: str
    architectures: list[str]


class BugCoverageInput(Model):
    problem: Problem
    bug: Bug
    blockage_start: datetime.datetime
    devel_series: str


class BugCoverageAnswer(Model):
    verdict: Verdict


class CoveringBug(Model):
    """A person's correct coverage answer for a whole case evaluation: the
    bug that already reports the problem (ticket 10, interactive ``b``)."""

    bug: int = Field(gt=0)


def mentions_version(text: str, version: str) -> bool:
    """Whether ``text`` names ``version`` as a whole version (so ``1.2-1`` is
    not found in ``1.2-10`` or ``1.2-1.1``, but is in ``eclib_1.2-1.dsc``),
    with or without its epoch."""
    forms = {version, version.split(":", 1)[1]} if ":" in version else {version}
    for form in forms:
        pattern = r"(?<![A-Za-z0-9.+~:-])" + re.escape(form) + r"(?![A-Za-z0-9+~-]|[.:][0-9])"
        if re.search(pattern, text):
            return True
    return False


def _older_unrelated(inp: BugCoverageInput) -> bool:
    bug = inp.bug
    on_devel = any(
        t.package == inp.problem.source and t.series == inp.devel_series and t.is_open()
        for t in bug.tasks
    )
    mentions = mentions_version(f"{bug.title}\n{bug.description}", inp.problem.version)
    return bug.created < inp.blockage_start and not on_devel and not mentions


def heuristic(inp: BugCoverageInput) -> BugCoverageAnswer:
    if _older_unrelated(inp):
        return BugCoverageAnswer(verdict="does-not-cover")
    if tags.CASE_TAG[inp.problem.case] in inp.bug.tags:
        return BugCoverageAnswer(verdict="covers")
    return BugCoverageAnswer(verdict="unsure")
