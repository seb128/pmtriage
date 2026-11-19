"""The annotation writer (tickets 03, 10): the one path by which a person's
judgement reaches the store, shared by interactive runs and, later,
``pmtriage review``.

Annotations are append-only: a correction is a new row. An annotation
never changes the answer or the decision it is about.
"""

from __future__ import annotations

import datetime
import getpass
from typing import Literal

from pydantic import Field, model_validator

from .model import Model
from .points import bug_coverage
from .points.bug_coverage import BugCoverageAnswer, CoveringBug
from .store import AnswerRow, Store

#: Which part of a proposal a ``wrong`` annotation says was wrong: the
#: interactive ``n`` keys ``c``, ``b``, ``e``, ``l`` and ``o`` (ticket 10).
WrongPart = Literal["case", "coverage", "excerpt", "label", "other"]

Verdict = Literal["right", "wrong"]

HUMAN_REVIEWED = "human-reviewed"


class Review(Model):
    """A person's answer to one proposal, before it is tied to records."""

    verdict: Verdict
    #: For ``wrong`` only.
    part: WrongPart | None = None
    #: For part ``coverage`` only: the bug that already reports the problem.
    bug: int | None = Field(default=None, gt=0)
    note: str | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Review:
        if (self.verdict == "wrong") != (self.part is not None):
            raise ValueError("a wrong review names the part that was wrong, a right one none")
        if (self.part == "coverage") != (self.bug is not None):
            raise ValueError("a coverage review names the covering bug, and only it does")
        return self


class Annotation(Model):
    """One judgement on exactly one record: an answer or a case evaluation."""

    answer_id: int | None = None
    case_evaluation_id: int | None = None
    verdict: Verdict
    part: WrongPart | None = None
    correct_answer: BugCoverageAnswer | CoveringBug | None = None
    source: Literal["human-reviewed"]
    who: str = Field(min_length=1)
    created_at: datetime.datetime
    note: str | None = None

    @model_validator(mode="after")
    def _one_record(self) -> Annotation:
        if (self.answer_id is None) == (self.case_evaluation_id is None):
            raise ValueError("an annotation is on exactly one record")
        if (self.verdict == "wrong") != (self.part is not None):
            raise ValueError("a wrong annotation names the part that was wrong, a right one none")
        return self


def local_user() -> str:
    """Who an annotation is from: the local user name (no accounts in the alpha)."""
    return getpass.getuser()


def record(store: Store, annotation: Annotation) -> int:
    """Append ``annotation`` to the store; return its id."""
    return store.add_annotation(
        answer_id=annotation.answer_id,
        case_evaluation_id=annotation.case_evaluation_id,
        verdict=annotation.verdict,
        part=annotation.part,
        correct_answer=annotation.correct_answer,
        source=annotation.source,
        who=annotation.who,
        created_at=annotation.created_at,
        note=annotation.note,
    )


def from_review(
    review: Review,
    case_evaluation_id: int,
    answers: list[AnswerRow],
    *,
    who: str,
    at: datetime.datetime,
) -> list[Annotation]:
    """The annotations an interactive answer stands for (ticket 10).

    ``right``: on the case evaluation and on every ``does-not-cover`` answer
    that let the proposal through. ``wrong``: on the record its part names:
    the case evaluation for ``case`` and ``other``; for ``coverage``, the
    answer about the covering bug if there is one (its correct answer
    ``covers``), else the case evaluation with the bug as its correct answer.
    """

    def on_case(**kw: object) -> Annotation:
        return Annotation.model_validate(
            {
                "case_evaluation_id": case_evaluation_id,
                "source": HUMAN_REVIEWED,
                "who": who,
                "created_at": at,
                "note": review.note,
                **kw,
            }
        )

    def on_answer(answer: AnswerRow, **kw: object) -> Annotation:
        return Annotation.model_validate(
            {
                "answer_id": answer.id,
                "source": HUMAN_REVIEWED,
                "who": who,
                "created_at": at,
                "note": review.note,
                **kw,
            }
        )

    coverage = [a for a in answers if a.point == bug_coverage.POINT]
    if review.verdict == "right":
        let_through = [
            a
            for a in coverage
            if isinstance(a.answer, BugCoverageAnswer) and a.answer.verdict == "does-not-cover"
        ]
        return [on_case(verdict="right"), *(on_answer(a, verdict="right") for a in let_through)]
    if review.part in ("case", "other"):
        return [on_case(verdict="wrong", part=review.part)]
    if review.part == "coverage":
        about = [
            a
            for a in coverage
            if isinstance(a.input, bug_coverage.BugCoverageInput) and a.input.bug.id == review.bug
        ]
        if about:
            return [
                on_answer(
                    about[0],
                    verdict="wrong",
                    part="coverage",
                    correct_answer=BugCoverageAnswer(verdict="covers"),
                )
            ]
        assert review.bug is not None  # checked by Review
        return [
            on_case(verdict="wrong", part="coverage", correct_answer=CoveringBug(bug=review.bug))
        ]
    raise ValueError(f"no failure-extraction answer to annotate ({review.part})")
