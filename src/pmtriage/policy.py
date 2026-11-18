"""The policy table: ``policy.toml`` loaded into a strict class.

Any error stops the run before a write (ticket 05).
"""

from __future__ import annotations

import hashlib
import re
import tomllib
from typing import TYPE_CHECKING, Literal, get_args

from pydantic import ConfigDict, Field, ValidationError, field_validator

from .model import Model

if TYPE_CHECKING:
    from .teams import TeamMapping

SCHEMA_VERSION = 1
MIN_CAP = 10

#: Policy row name -> case identifier. Dropped architecture has one row per
#: variant, both for the one case (build plan, decision 1).
ROW_CASES = {
    "leftover-binary": "leftover-binary",
    "dropped-architecture-virtual": "dropped-architecture",
    "dropped-architecture-narrowed": "dropped-architecture",
    "ftbfs": "ftbfs",
    "missing-from-ubuntu": "missing-from-ubuntu",
    "mir-requirement": "mir-requirement",
}

WriteKind = Literal["file", "close", "update-own", "update-other"]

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


#: The mapping's key for packages no team looks after; never a team scope.
UNSUBSCRIBED = "unsubscribed"


class TeamScope(_Strict):
    teams: list[str] = Field(min_length=1)

    @field_validator("teams")
    @classmethod
    def _not_unsubscribed(cls, value: list[str]) -> list[str]:
        if UNSUBSCRIBED in value:
            raise ValueError(f"{UNSUBSCRIBED!r} cannot be opted in")
        return value


class PolicyRow(_Strict):
    """One case's entry; a write kind left out is report-only."""

    scope: Literal["all"] | TeamScope
    wait: str = Field(pattern=_WAIT_RE.pattern)
    file: WriteRule | None = None
    close: WriteRule | None = None
    update_own: WriteRule | None = None
    update_other: WriteRule | None = None

    def rule(self, kind: WriteKind) -> WriteRule | None:
        rule: WriteRule | None = getattr(self, kind.replace("-", "_"))
        return rule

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

    @field_validator("cases")
    @classmethod
    def _known_rows(cls, value: dict[str, PolicyRow]) -> dict[str, PolicyRow]:
        unknown = sorted(set(value) - set(ROW_CASES))
        if unknown:
            raise ValueError(
                f"unknown policy rows {unknown}; known: {', '.join(sorted(ROW_CASES))}"
            )
        return value

    def row(self, name: str) -> PolicyRow | None:
        return self.cases.get(name)

    def automatic_rules(self) -> list[tuple[str, WriteKind]]:
        """Every (row, write kind) set to ``automatic``."""
        return [
            (name, kind)
            for name, row in self.cases.items()
            for kind in get_args(WriteKind)
            if (rule := row.rule(kind)) is not None and rule.mode == "automatic"
        ]

    def check_teams(self, mapping: TeamMapping) -> None:
        """Stop the run if a team scope names a team the mapping lacks (ticket 05)."""
        for name, row in self.cases.items():
            if row.scope == "all":
                continue
            for team in row.scope.teams:
                if not mapping.has_team(team):
                    raise PolicyError(f"{name}: team {team!r} is not in the team mapping")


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
