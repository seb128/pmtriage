"""Write proposals: one class per write kind; the writer takes only these."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .model import Model


class FileBugProposal(Model):
    """``file``: a new bug, complete enough to be filed as is."""

    target: str = Field(pattern=r"^ubuntu/\+source/[a-z0-9][a-z0-9+.-]+$")
    title: str = Field(min_length=1)
    body: str = Field(min_length=1)
    tags: list[str]
    subscribers: list[str]
    #: Who the bug's task is assigned to; if Launchpad refuses the
    #: assignment, they are subscribed instead (ticket 01).
    assignee: str | None = None


class CloseBugProposal(Model):
    """``close``: an own bug set Fix Released or Invalid, with its evidence."""

    bug: int = Field(gt=0)
    status: Literal["Fix Released", "Invalid"]
    comment: str = Field(min_length=1)


class UpdateOwnProposal(Model):
    """``update-own``: a condition-changed comment on an own bug."""

    bug: int = Field(gt=0)
    comment: str = Field(min_length=1)


class UpdateOtherProposal(Model):
    """``update-other``: an edit to a bug pmtriage did not file; never a close."""

    bug: int = Field(gt=0)
    comment: str | None = None
    add_tags: list[str] = []
    status: str | None = None
