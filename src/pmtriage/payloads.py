"""Payload classes stored in the state store, with their schema versions.

Each stored payload carries its class name and schema version. Stored
payloads are never rewritten: reading an old version runs the upgrade chain
up to the current version, then validates with the current class (ticket 03).
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Callable

from pydantic import BaseModel, ValidationError

from .cases.leftover_binary import LeftoverCondition
from .facts import PackageFacts
from .proposals import FileBugProposal

#: class name -> (class, current schema version)
CURRENT: dict[str, tuple[type[BaseModel], int]] = {
    "PackageFacts": (PackageFacts, 1),
    "LeftoverCondition": (LeftoverCondition, 2),
    "FileBugProposal": (FileBugProposal, 1),
}


def _leftover_condition_v1_to_v2(data: dict[str, Any]) -> dict[str, Any]:
    """v2 splits each leftover's ``from_version`` into ``source_version`` and
    ``binary_version``. v1 rows were written on 2026-11-17 and 18 only, for
    sources whose two versions were equal, so the one value stands for both."""
    leftovers = []
    for leftover in data["leftovers"]:
        rest = {k: v for k, v in leftover.items() if k != "from_version"}
        version = leftover["from_version"]
        leftovers.append({**rest, "source_version": version, "binary_version": version})
    return {**data, "leftovers": leftovers}


#: (class name, version) -> step from that version to the next
UPGRADES: dict[tuple[str, int], Callable[[dict[str, Any]], dict[str, Any]]] = {
    ("LeftoverCondition", 1): _leftover_condition_v1_to_v2,
}


class PayloadError(ValueError):
    pass


def dump(model: BaseModel) -> tuple[str, str, int, str]:
    """Return ``(hash, class name, schema version, JSON)`` for ``model``.

    The JSON is validated again with the current class before it is
    returned, so a model built without validation (``model_construct``)
    cannot be stored.
    """
    name = type(model).__name__
    if name not in CURRENT or CURRENT[name][0] is not type(model):
        raise PayloadError(f"{name} is not a stored payload class")
    cls, version = CURRENT[name]
    payload = model.model_dump_json(warnings=False)
    try:
        cls.model_validate_json(payload)
    except ValidationError as exc:
        raise PayloadError(f"{name} refused on write: {exc}") from exc
    digest = hashlib.sha256(f"{name}:{version}:{payload}".encode()).hexdigest()
    return digest, name, version, payload


def load(name: str, version: int, payload: str) -> BaseModel:
    """Read a stored payload: upgrade it to the current version, then validate."""
    if name not in CURRENT:
        raise PayloadError(f"unknown payload class {name}")
    cls, current = CURRENT[name]
    if version > current:
        raise PayloadError(f"{name} v{version} is newer than this code (v{current})")
    stored = version
    data = json.loads(payload)
    while version < current:
        step = UPGRADES.get((name, version))
        if step is None:
            raise PayloadError(f"no upgrade step for {name} v{version}")
        data = step(data)
        version += 1
    try:
        return cls.model_validate_json(json.dumps(data))
    except ValidationError as exc:
        raise PayloadError(f"{name} v{stored} does not load as v{current}: {exc}") from exc
