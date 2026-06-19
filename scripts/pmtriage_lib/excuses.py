"""Parsing of ``update_excuses_by_team.yaml``.

The proposed-migration excuses file embeds Python-specific YAML tags (e.g.
``!!python/object`` for ``defaultdict``). We load it with a permissive loader
that ignores those tags and treats the nodes as plain mappings/sequences.
"""

from __future__ import annotations

from typing import Any

import yaml


class _ExcusesLoader(yaml.CSafeLoader):
    """CSafeLoader (libyaml) that tolerates the Python-specific tags in the file."""


def _ignore_python_tag(loader: yaml.Loader, tag_suffix: str, node: yaml.Node) -> Any:
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node)
    return loader.construct_scalar(node)


_ExcusesLoader.add_multi_constructor(
    "tag:yaml.org,2002:python/",
    _ignore_python_tag,
)


def load_excuses(path: str) -> dict[str, Any]:
    """Load and parse the excuses YAML file at ``path``."""
    with open(path, "r") as handle:
        data = yaml.load(handle, Loader=_ExcusesLoader)
    if not isinstance(data, dict):
        raise ValueError(f"excuses file {path!r} did not parse to a mapping")
    return data


def team_entries(data: dict[str, Any], team: str) -> list[dict[str, Any]]:
    """Return the raw entry list for ``team``.

    Raises ``KeyError`` (with the available teams) when the team is absent.
    """
    entries = data.get(team)
    if entries is None:
        available = ", ".join(sorted(data.keys()))
        raise KeyError(f"team {team!r} not found. Available teams: {available}")
    return entries or []


def package_names(data: dict[str, Any], team: str) -> list[str]:
    """List source packages stuck in proposed for ``team`` (kind == package-in-proposed)."""
    return [
        entry["package_in_proposed"]
        for entry in team_entries(data, team)
        if entry.get("kind") == "package-in-proposed"
    ]


def find_package_anywhere(
    data: dict[str, Any], package: str
) -> dict[str, Any] | None:
    """Locate ``package`` across all teams, returning the first matching entry.

    A package may appear under multiple teams (e.g. ``sudo``), but the blockage
    data is identical across them, so the first match is sufficient. Returns
    ``None`` when the package is not in proposed anywhere.
    """
    for team, entries in data.items():
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if (
                isinstance(entry, dict)
                and entry.get("kind") == "package-in-proposed"
                and entry.get("package_in_proposed") == package
            ):
                return entry
    return None


def entry_dictitems(entry: dict[str, Any]) -> dict[str, Any]:
    """Return the normalized ``data.dictitems`` payload of an excuses entry.

    The excuses entries wrap their useful fields inside ``data.dictitems``
    (an artefact of the original ``defaultdict`` serialization).
    """
    data = entry.get("data")
    if isinstance(data, dict):
        items = data.get("dictitems")
        if isinstance(items, dict):
            return items
    return {}
