"""The annotation writer (tickets 03, 10): the one path by which a person's
judgement reaches the store, shared by interactive runs and
``pmtriage review``.

Annotations are append-only: a correction is a new row. An annotation
never changes the answer or the decision it is about.
"""

from __future__ import annotations

import datetime
import getpass
from typing import Final, Literal

from pydantic import Field, model_validator

from .model import Model
from .partition import MissedBlockage
from .points import bug_coverage, failure_extraction
from .points.bug_coverage import BugCoverageAnswer, CoveringBug
from .points.failure_extraction import FailureExtractionAnswer, FailureExtractionInput
from .store import AnswerRow, Store

#: Which part of a proposal a ``wrong`` annotation says was wrong: the
#: interactive ``n`` keys ``c``, ``b``, ``e``, ``l`` and ``o`` (ticket 10).
WrongPart = Literal["case", "coverage", "excerpt", "label", "other"]

#: Whether the record judged was right (GLOSSARY.md, *Annotation*); stored
#: in the ``verdict`` column, named before the glossary settled the word.
Assessment = Literal["right", "wrong"]

HUMAN_REVIEWED: Final = "human-reviewed"

#: Where an interactive ``n`` lands (``from_response``): the parts it puts
#: on the case evaluation, and those on the failure-extraction answer.
#: ``coverage`` goes on either: the answer about the covering bug, if one was
#: asked. What an annotation may be on is ``Annotation._fits``'s: ``other``
#: may also judge an answer (review's ``o`` on an extraction).
_INTERACTIVE_ON_CASE: set[str] = {"case", "other"}
_ON_ANSWER: set[str] = {"excerpt", "label"}


def _check_part(assessment: Assessment, part: WrongPart | None) -> None:
    if (assessment == "wrong") != (part is not None):
        raise ValueError("a wrong assessment names the part that was wrong, a right one none")


class ProposalResponse(Model):
    """A person's answer to one proposal in an interactive run, before it
    is tied to the records it judges."""

    assessment: Assessment
    #: For ``wrong`` only.
    part: WrongPart | None = None
    #: For part ``coverage`` only: the bug that already reports the problem.
    bug: int | None = Field(default=None, gt=0)
    #: For parts ``excerpt`` and ``label`` only: whose extraction answer.
    architecture: str | None = None
    note: str | None = None

    @model_validator(mode="after")
    def _consistent(self) -> ProposalResponse:
        _check_part(self.assessment, self.part)
        if (self.part == "coverage") != (self.bug is not None):
            raise ValueError("a coverage response names the covering bug, and only it does")
        if (self.part in _ON_ANSWER) != (self.architecture is not None):
            raise ValueError(
                "an excerpt or label response names its architecture, and only it does"
            )
        return self


CorrectAnswer = BugCoverageAnswer | CoveringBug | FailureExtractionAnswer | MissedBlockage


class Annotation(Model):
    """One judgement on exactly one record: an answer, a case evaluation,
    or a package evaluation (a blocked package no case matched)."""

    answer_id: int | None = None
    case_evaluation_id: int | None = None
    package_evaluation_id: int | None = None
    assessment: Assessment
    part: WrongPart | None = None
    correct_answer: CorrectAnswer | None = None
    source: Literal["human-reviewed"]
    who: str = Field(min_length=1)
    created_at: datetime.datetime
    note: str | None = None

    @model_validator(mode="after")
    def _fits(self) -> Annotation:
        records = (self.answer_id, self.case_evaluation_id, self.package_evaluation_id)
        if sum(r is not None for r in records) != 1:
            raise ValueError("an annotation is on exactly one record")
        _check_part(self.assessment, self.part)
        if self.assessment == "right" and self.correct_answer is not None:
            raise ValueError("a right annotation has no correct answer")
        if self.package_evaluation_id is not None:
            # Judged as a whole: which case should have matched.
            if self.assessment == "wrong" and (
                self.part != "case" or not isinstance(self.correct_answer, MissedBlockage)
            ):
                raise ValueError("a wrong package evaluation names the case that should match")
            return self
        if isinstance(self.correct_answer, MissedBlockage):
            raise ValueError("a missed blockage corrects only a package evaluation")
        on_case = self.case_evaluation_id is not None
        if self.part == "case" and not on_case:
            # ``other`` goes on either: review's ``o`` on an extraction
            # answer judges the answer (slice 15 review).
            raise ValueError("a wrong case is judged on the case evaluation")
        if self.part in _ON_ANSWER and on_case:
            raise ValueError(f"a wrong {self.part} is judged on its answer")
        if self.part == "coverage":
            # A coverage answer is about one candidate; a case evaluation's
            # coverage is the bug that covers it, or ``does-not-cover`` when
            # none does (review of a ``covered``, slice 15).
            answer = self.correct_answer
            if on_case:
                fits = isinstance(answer, CoveringBug) or (
                    isinstance(answer, BugCoverageAnswer) and answer.verdict == "does-not-cover"
                )
                if not fits:
                    raise ValueError(
                        "a coverage correction on a case evaluation is a CoveringBug "
                        "or does-not-cover"
                    )
            elif not isinstance(answer, BugCoverageAnswer):
                raise ValueError("a coverage correction on this record is a BugCoverageAnswer")
        elif isinstance(self.correct_answer, (BugCoverageAnswer, CoveringBug)):
            raise ValueError("a coverage answer corrects only a coverage part")
        elif isinstance(self.correct_answer, FailureExtractionAnswer) and (
            self.part not in _ON_ANSWER
        ):
            raise ValueError("an extraction answer corrects only an excerpt or label part")
        return self


def local_user() -> str:
    """Who an annotation is from: the local user name (no accounts in the alpha)."""
    return getpass.getuser()


def record(store: Store, annotation: Annotation) -> int:
    """Append ``annotation`` to the store; return its id."""
    return store.add_annotation(
        answer_id=annotation.answer_id,
        case_evaluation_id=annotation.case_evaluation_id,
        package_evaluation_id=annotation.package_evaluation_id,
        assessment=annotation.assessment,
        part=annotation.part,
        correct_answer=annotation.correct_answer,
        source=annotation.source,
        who=annotation.who,
        created_at=annotation.created_at,
        note=annotation.note,
    )


def from_response(
    response: ProposalResponse,
    case_evaluation_id: int,
    answers: list[AnswerRow],
    *,
    who: str,
    at: datetime.datetime,
) -> list[Annotation]:
    """The annotations an interactive answer stands for (ticket 10).

    ``right``: on the case evaluation, on every ``does-not-cover`` answer
    that let the proposal through, and on every failure-extraction answer
    the proposal quotes. ``wrong``: on the record its part names: the case
    evaluation for ``case`` and ``other``; for ``coverage``, the answer
    about the covering bug if there is one (its correct answer ``covers``),
    else the case evaluation with the bug as its correct answer; for
    ``excerpt`` and ``label``, the extraction answer of its architecture.
    """

    def annotation(
        *,
        case_evaluation_id: int | None = None,
        answer_id: int | None = None,
        correct_answer: BugCoverageAnswer | CoveringBug | None = None,
    ) -> Annotation:
        return Annotation(
            case_evaluation_id=case_evaluation_id,
            answer_id=answer_id,
            assessment=response.assessment,
            part=response.part,
            correct_answer=correct_answer,
            source=HUMAN_REVIEWED,
            who=who,
            created_at=at,
            note=response.note,
        )

    coverage = [a for a in answers if a.point == bug_coverage.POINT]
    quoted = [
        a
        for a in answers
        if a.point == failure_extraction.POINT
        and isinstance(a.answer, FailureExtractionAnswer)
        and failure_extraction.in_proposal(a.answer, a.unsure_source)
    ]
    if response.assessment == "right":
        let_through = [
            a
            for a in coverage
            if isinstance(a.answer, BugCoverageAnswer) and a.answer.verdict == "does-not-cover"
        ]
        return [
            annotation(case_evaluation_id=case_evaluation_id),
            *(annotation(answer_id=a.id) for a in let_through),
            *(annotation(answer_id=a.id) for a in quoted),
        ]
    if response.part in _ON_ANSWER:
        about = [
            a
            for a in quoted
            if isinstance(a.input, FailureExtractionInput)
            and a.input.architecture == response.architecture
        ]
        if not about:
            raise ValueError(f"no extraction answer quoted for {response.architecture}")
        return [annotation(answer_id=about[0].id)]
    if response.part in _INTERACTIVE_ON_CASE:
        return [annotation(case_evaluation_id=case_evaluation_id)]
    if response.part == "coverage":
        assert response.bug is not None  # checked by ProposalResponse
        about = [
            a
            for a in coverage
            if isinstance(a.input, bug_coverage.BugCoverageInput)
            and a.input.bug.id == response.bug
        ]
        if about:
            covers = BugCoverageAnswer(verdict="covers")
            return [annotation(answer_id=about[0].id, correct_answer=covers)]
        covering = CoveringBug(bug=response.bug)
        return [annotation(case_evaluation_id=case_evaluation_id, correct_answer=covering)]
    raise AssertionError(f"unknown part {response.part}")
