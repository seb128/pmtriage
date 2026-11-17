"""The base class every record class derives from."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class Model(BaseModel):
    """Base for every record class: unknown keys and type coercion are refused."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
