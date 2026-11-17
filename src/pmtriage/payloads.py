"""Payload classes stored in the state store, with their schema versions.

Each stored payload carries its class name and schema version. Stored
payloads are never rewritten: reading an old version runs the upgrade chain
up to the current version, then validates with the current class (ticket 03).
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Callable

from pydantic import BaseModel

from .cases.leftover_binary import LeftoverCondition
from .facts import PackageFacts
from .proposals import FileBugProposal

#: class name -> (class, current schema version)
CURRENT: dict[str, tuple[type[BaseModel], int]] = {
    cls.__name__: (cls, 1) for cls in (PackageFacts, LeftoverCondition, FileBugProposal)
}

#: (class name, version) -> step from that version to the next
UPGRADES: dict[tuple[str, int], Callable[[dict[str, Any]], dict[str, Any]]] = {}


class PayloadError(ValueError):
    pass


def dump(model: BaseModel) -> tuple[str, str, int, str]:
    """Return ``(hash, class name, schema version, JSON)`` for ``model``."""
    name = type(model).__name__
    if name not in CURRENT:
        raise PayloadError(f"{name} is not a stored payload class")
    payload = model.model_dump_json()
    version = CURRENT[name][1]
    digest = hashlib.sha256(f"{name}:{version}:{payload}".encode()).hexdigest()
    return digest, name, version, payload


def load(name: str, version: int, payload: str) -> BaseModel:
    if name not in CURRENT:
        raise PayloadError(f"unknown payload class {name}")
    cls, current = CURRENT[name]
    if version > current:
        raise PayloadError(f"{name} v{version} is newer than this code (v{current})")
    data = json.loads(payload)
    while version < current:
        data = UPGRADES[(name, version)](data)
        version += 1
    return cls.model_validate_json(json.dumps(data))
