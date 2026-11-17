"""Write proposals: one class per write kind; the writer takes only these."""

from __future__ import annotations

from pydantic import Field

from .model import Model


class FileBugProposal(Model):
    """A new bug, complete enough to be filed as is."""

    target: str = Field(pattern=r"^ubuntu/\+source/[a-z0-9][a-z0-9+.-]+$")
    title: str = Field(min_length=1)
    body: str = Field(min_length=1)
    tags: list[str]
    subscribers: list[str]
