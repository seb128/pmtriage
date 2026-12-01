"""Write proposals: one class per write kind; the writer takes only these."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .model import Model

#: A bug target pmtriage writes on: an Ubuntu source package.
TARGET_PATTERN = r"^ubuntu/\+source/[a-z0-9][a-z0-9+.-]+$"

#: The task statuses a proposal may set: open ones only, so that no
#: proposal can close a task (ticket 05).
TaskStatus = Literal["New", "Incomplete", "Confirmed", "Triaged"]


class TaskProposal(Model):
    """A task added to a bug, on another source package."""

    target: str = Field(pattern=TARGET_PATTERN)
    #: Set once the task is added; None leaves Launchpad's New.
    status: TaskStatus | None = None
    #: Assigned once the task is added; subscribed instead if Launchpad
    #: refuses (ticket 01).
    assignee: str | None = None


class FileBugProposal(Model):
    """``file``: a new bug, complete enough to be filed as is."""

    target: str = Field(pattern=TARGET_PATTERN)
    title: str = Field(min_length=1)
    body: str = Field(min_length=1)
    tags: list[str]
    subscribers: list[str]
    #: Who the bug's task is assigned to; if Launchpad refuses the
    #: assignment, they are subscribed instead (ticket 01).
    assignee: str | None = None
    #: Tasks added on other packages once the bug exists; the task on
    #: ``target`` stays pmtriage's own (ticket 04).
    other_tasks: list[TaskProposal] = []


class CloseBugProposal(Model):
    """``close``: one task of an own bug set Fix Released or Invalid, then
    the comment naming the evidence (ticket 04). Only the task pmtriage
    filed or added for ``target`` is changed."""

    bug: int = Field(gt=0)
    target: str = Field(pattern=TARGET_PATTERN)
    status: Literal["Fix Released", "Invalid"]
    comment: str = Field(min_length=1)


class BugEdit(Model):
    """Edits to an existing bug, made in this order, the comment last;
    never a close (ticket 05)."""

    add_task: TaskProposal | None = None
    subscribers: list[str] = []
    add_tags: list[str] = []
    comment: str | None = None
    #: The task that must still be open for the edits to make sense (a
    #: MIR bug's task on the dependency), checked before the first write:
    #: a closed MIR bug does not count (ticket 01).
    open_task: str | None = Field(default=None, pattern=TARGET_PATTERN)


class UpdateOwnProposal(BugEdit):
    """``update-own``: a later blocked package joins a bug pmtriage filed
    for the same shared key, with its task and a comment (slice 13a); or,
    with the comment alone, the condition-changed comment (slice 18); or a
    package whose task was closed in an earlier blockage reopens it, with
    a comment naming the new upload (slice 18a)."""

    #: None: the bug a would-file of this run proposes, which has no
    #: number; the writer never writes such an edit.
    bug: int | None = Field(default=None, gt=0)
    #: ``Condition.shared_key`` of the bug: checked against the own bug's
    #: record before any write. None for a bug filed for one package.
    shared_key: str | None = Field(default=None, min_length=1)
    #: The package's task to set back to New: closed in an earlier
    #: blockage, the package is blocked again (slice 18a).
    reopen_task: str | None = Field(default=None, pattern=TARGET_PATTERN)

    @property
    def condition_comment(self) -> bool:
        """The condition-changed comment: a comment and no other edit."""
        return (
            self.comment is not None
            and self.add_task is None
            and not self.subscribers
            and not self.add_tags
            and self.open_task is None
            and self.reopen_task is None
        )


class UpdateOtherProposal(BugEdit):
    """``update-other``: edits to a bug pmtriage did not file."""

    bug: int = Field(gt=0)
