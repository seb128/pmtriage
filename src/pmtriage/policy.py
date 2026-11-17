"""The policy table: ``policy.toml`` loaded into a strict class.

Any error stops the run before a write (ticket 05).
"""

from __future__ import annotations

import hashlib
import re
import tomllib
from typing import Literal

from pydantic import ConfigDict, Field, ValidationError, field_validator

from .model import Model

SCHEMA_VERSION = 1
MIN_CAP = 10

_WAIT_RE = re.compile(r"^(\d+)([hd])$")


class PolicyError(ValueError):
    """The policy file is missing or invalid."""


class _Strict(Model):
    """A record read from TOML: the field ``update_own`` is the key ``update-own``."""

    model_config = ConfigDict(alias_generator=lambda name: name.replace("_", "-"))


class WriteRule(_Strict):
    """Mode and per-run cap for one write kind of one case."""

    mode: Literal["dry-run", "automatic"]
    cap: int = Field(ge=MIN_CAP)


class TeamScope(_Strict):
    teams: list[str] = Field(min_length=1)


class PolicyRow(_Strict):
    """One case's entry; a write kind left out is report-only."""

    scope: Literal["all"] | TeamScope
    wait: str = Field(pattern=_WAIT_RE.pattern)
    file: WriteRule | None = None
    close: WriteRule | None = None
    update_own: WriteRule | None = None
    update_other: WriteRule | None = None

    @property
    def wait_days(self) -> float:
        m = _WAIT_RE.match(self.wait)
        assert m is not None  # checked by the field pattern
        amount = int(m.group(1))
        return amount / 24 if m.group(2) == "h" else float(amount)


class Policy(_Strict):
    # An int, then checked: Literal[1] compares by equality and lets
    # ``true`` and ``1.0`` through.
    schema_version: int
    cases: dict[str, PolicyRow]
    config_hash: str = Field(default="", exclude=True)

    @field_validator("schema_version")
    @classmethod
    def _known_schema(cls, value: int) -> int:
        if value != SCHEMA_VERSION:
            raise ValueError(
                f"unsupported schema-version {value}; this code reads {SCHEMA_VERSION}"
            )
        return value

    def row(self, case: str) -> PolicyRow | None:
        return self.cases.get(case)


def load(path: str) -> Policy:
    """Read and validate the policy table at ``path``."""
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
        data = tomllib.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise PolicyError(f"{path}: {exc}") from exc
    data["config-hash"] = hashlib.sha256(raw).hexdigest()
    try:
        return Policy.model_validate(data)
    except ValidationError as exc:
        raise PolicyError(f"{path}: {exc}") from exc
