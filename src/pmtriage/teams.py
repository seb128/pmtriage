"""The package-team mapping, read each run as a fact (ticket 05).

``package-team-mapping.json`` maps a team key to its source packages. A
read that fails, or that returns something other than the mapping (as on
2026-11-12, when the URL answered 200 with a charm's default page), is a
failed read: ``TeamMappingError``. It is never turned into "no teams".
"""

from __future__ import annotations

import json
import time
import urllib.request
from collections.abc import Callable
from typing import IO

from pydantic import Field

from . import fetch
from .model import Model
from .policy import UNSUBSCRIBED

TEAM_MAPPING_URL = "https://static-reports.ubuntu.com/package-team-mapping.json"
TIMEOUT_S = 60


#: The default opener; tests replace it so that none reads the live file.
_urlopen: Callable[..., IO[bytes]] = urllib.request.urlopen


class TeamMappingError(RuntimeError):
    """The team mapping could not be read."""


class TeamMapping(Model):
    teams: dict[str, list[str]] = Field(min_length=1)

    def has_team(self, team: str) -> bool:
        return team in self.teams

    def teams_of(self, source: str) -> set[str]:
        """The teams ``source`` belongs to; ``unsubscribed`` is not a team."""
        return {
            team
            for team, packages in self.teams.items()
            if team != UNSUBSCRIBED and source in packages
        }


def parse(data: bytes, *, what: str) -> TeamMapping:
    try:
        raw = json.loads(data.decode("utf-8"))
        return TeamMapping.model_validate({"teams": raw})
    # ValueError covers JSONDecodeError, UnicodeDecodeError, Pydantic's
    # ValidationError and the integer-digits limit; RecursionError, nesting.
    except (ValueError, RecursionError) as exc:
        raise TeamMappingError(f"{what} is not a package-team mapping: {exc}") from exc


def load(path: str) -> TeamMapping:
    try:
        with open(path, "rb") as handle:
            data = handle.read()
    except OSError as exc:
        raise TeamMappingError(f"cannot read the team mapping: {exc}") from exc
    return parse(data, what=path)


def download(
    url: str = TEAM_MAPPING_URL,
    timeout: float = TIMEOUT_S,
    opener: Callable[..., IO[bytes]] | None = None,
    sleep: Callable[[float], object] = time.sleep,
) -> TeamMapping:
    open_url = opener or _urlopen

    def attempt() -> bytes:
        with open_url(url, timeout=timeout) as response:
            body: bytes = response.read()
            return body

    try:
        data = fetch.retrying(attempt, what="the team mapping", sleep=sleep)
    except fetch.FetchError as exc:
        raise TeamMappingError(str(exc)) from exc
    return parse(data, what=url)
