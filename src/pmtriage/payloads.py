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

from .cases.allowlist_needed import AllowlistNeededCondition
from .cases.dropped_architecture import DroppedArchitectureCondition
from .cases.ftbfs import FtbfsCondition
from .cases.leftover_binary import LeftoverCondition
from .cases.mir_requirement import MirRequirementCondition
from .cases.missing_from_ubuntu import MissingFromUbuntuCondition
from .dedupe import Coverage
from .facts import PackageFacts
from .lp_read import parse_target
from .partition import MissedBlockage
from .points.bug_coverage import BugCoverageAnswer, BugCoverageInput, CoveringBug
from .points.failure_extraction import FailureExtractionAnswer, FailureExtractionInput
from .proposals import CloseBugProposal, FileBugProposal, UpdateOtherProposal, UpdateOwnProposal

#: class name -> (class, current schema version)
CURRENT: dict[str, tuple[type[BaseModel], int]] = {
    "PackageFacts": (PackageFacts, 9),
    "LeftoverCondition": (LeftoverCondition, 2),
    "DroppedArchitectureCondition": (DroppedArchitectureCondition, 1),
    "FtbfsCondition": (FtbfsCondition, 1),
    "MissingFromUbuntuCondition": (MissingFromUbuntuCondition, 1),
    "MirRequirementCondition": (MirRequirementCondition, 1),
    "AllowlistNeededCondition": (AllowlistNeededCondition, 1),
    "FileBugProposal": (FileBugProposal, 3),
    "UpdateOtherProposal": (UpdateOtherProposal, 2),
    "UpdateOwnProposal": (UpdateOwnProposal, 2),
    "CloseBugProposal": (CloseBugProposal, 1),
    "Coverage": (Coverage, 2),
    "BugCoverageInput": (BugCoverageInput, 3),
    "BugCoverageAnswer": (BugCoverageAnswer, 1),
    "CoveringBug": (CoveringBug, 1),
    "FailureExtractionInput": (FailureExtractionInput, 1),
    "FailureExtractionAnswer": (FailureExtractionAnswer, 1),
    "MissedBlockage": (MissedBlockage, 1),
}


def _package_facts_v1_to_v2(data: dict[str, Any]) -> dict[str, Any]:
    """v2 adds the bugs linked on the excuse. v1 did not read them, so a v1
    row reads as having none: the store cannot recover what the parser
    dropped (ticket 03, accepted cost)."""
    return {**data, "linked_bugs": []}


def _package_facts_v2_to_v3(data: dict[str, Any]) -> dict[str, Any]:
    """v3 adds the excuse's missing architectures and the build facts.
    Neither was read before: both read as not recorded (None), never as
    "nothing missing" or "no builds"."""
    return {**data, "missing_builds": None, "builds": None}


def _package_facts_v3_to_v4(data: dict[str, Any]) -> dict[str, Any]:
    """v4 adds the "missing build on" lines; v3 did not read them, so they
    read as not recorded (None), never as "no line"."""
    return {**data, "missing_build_on": None}


def _package_facts_v4_to_v5(data: dict[str, Any]) -> dict[str, Any]:
    """v5 adds the Fail-Stage and stored log of each failed architecture;
    v4 read no log, so both read as not read (None)."""
    builds = data.get("builds")
    if not isinstance(builds, dict) or "missing" not in builds:
        return data
    missing = [{**m, "fail_stage": None, "log": None} for m in builds["missing"]]
    return {**data, "builds": {**builds, "missing": missing}}


def _package_facts_v5_to_v6(data: dict[str, Any]) -> dict[str, Any]:
    """v6 adds the unsatisfiable-dependency lines; v5 did not read them, so
    they read as not recorded (None), never as "none"."""
    return {**data, "unsatisfiable": None}


def _package_facts_v6_to_v7(data: dict[str, Any]) -> dict[str, Any]:
    """v7 adds the items the excuse waits on; v6 did not read them, so they
    read as not recorded (None), never as "none"."""
    return {**data, "blocked_by": None, "migrate_after": None}


def _package_facts_v7_to_v8(data: dict[str, Any]) -> dict[str, Any]:
    """v8 adds the main-on-universe lines; v7 did not read them, so they
    read as not recorded (None), never as "none"."""
    return {**data, "component_mismatches": None}


def _package_facts_v8_to_v9(data: dict[str, Any]) -> dict[str, Any]:
    """v9 adds the candidate flag, the block-hint bugs, the autopkgtest
    verdict and the Debian status; v8 read none of them, so they read as
    not recorded (None)."""
    return {
        **data,
        "is_candidate": None,
        "block_bugs": None,
        "autopkgtest_verdict": None,
        "debian": None,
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


def _file_bug_proposal_v1_to_v2(data: dict[str, Any]) -> dict[str, Any]:
    """v2 adds the assignee; no v1 proposal assigned anyone."""
    return {**data, "assignee": None}


def _file_bug_proposal_v2_to_v3(data: dict[str, Any]) -> dict[str, Any]:
    """v3 adds tasks on other packages; every v2 proposal had one task."""
    return {**data, "other_tasks": []}


def _update_other_proposal_v1_to_v2(data: dict[str, Any]) -> dict[str, Any]:
    """v2 names a task that must stay open; most v1 updates checked none,
    but those stored between 3e452c2 and 77393f8 have it already."""
    return {"open_task": None, **data}


def _update_own_proposal_v1_to_v2(data: dict[str, Any]) -> dict[str, Any]:
    """v2 may reopen the package's task (slice 18a); no v1 update did."""
    return {**data, "reopen_task": None}


def _bug_coverage_input_v1_to_v2(data: dict[str, Any]) -> dict[str, Any]:
    """v2 records each task's Ubuntu package, which v1's target names hold."""
    tasks = [{**t, "package": parse_target(t["target"])[0]} for t in data["bug"]["tasks"]]
    return {**data, "bug": {**data["bug"], "tasks": tasks}}


def _bug_coverage_input_v2_to_v3(data: dict[str, Any]) -> dict[str, Any]:
    """v3 gives the problem its subject; v2 asked without one, as a case
    with one bug per package is asked (slice 13b)."""
    return {**data, "problem": {**data["problem"], "subject": None}}


def _coverage_v1_to_v2(data: dict[str, Any]) -> dict[str, Any]:
    """v2 lists closed linked bugs apart; v1 asked about every linked bug."""
    return {**data, "linked_closed": []}


#: (class name, version) -> step from that version to the next
UPGRADES: dict[tuple[str, int], Callable[[dict[str, Any]], dict[str, Any]]] = {
    ("LeftoverCondition", 1): _leftover_condition_v1_to_v2,
    ("PackageFacts", 1): _package_facts_v1_to_v2,
    ("PackageFacts", 2): _package_facts_v2_to_v3,
    ("PackageFacts", 3): _package_facts_v3_to_v4,
    ("PackageFacts", 4): _package_facts_v4_to_v5,
    ("PackageFacts", 5): _package_facts_v5_to_v6,
    ("PackageFacts", 6): _package_facts_v6_to_v7,
    ("PackageFacts", 7): _package_facts_v7_to_v8,
    ("PackageFacts", 8): _package_facts_v8_to_v9,
    ("BugCoverageInput", 1): _bug_coverage_input_v1_to_v2,
    ("BugCoverageInput", 2): _bug_coverage_input_v2_to_v3,
    ("FileBugProposal", 1): _file_bug_proposal_v1_to_v2,
    ("FileBugProposal", 2): _file_bug_proposal_v2_to_v3,
    ("UpdateOtherProposal", 1): _update_other_proposal_v1_to_v2,
    ("UpdateOwnProposal", 1): _update_own_proposal_v1_to_v2,
    ("Coverage", 1): _coverage_v1_to_v2,
}


class PayloadError(ValueError):
    pass


def _raw(value: Any, where: str) -> Any:
    """The values a model holds, as plain data, without serialising them.

    Serialisation is lossy: it drops a field that is not declared (as
    ``model_copy(update=...)`` can add) and turns bytes into text. Reading
    the held values directly lets validation see what is really there.
    """
    if isinstance(value, BaseModel):
        held = set(value.__dict__) | set(value.__pydantic_extra__ or {})
        declared = set(type(value).model_fields)
        if held != declared:
            unknown = ", ".join(sorted(held - declared)) or "none"
            missing = ", ".join(sorted(declared - held)) or "none"
            raise PayloadError(
                f"{where}: {type(value).__name__} holds unknown fields {unknown}, misses {missing}"
            )
        return {k: _raw(v, f"{where}.{k}") for k, v in value.__dict__.items()}
    if isinstance(value, list):
        return [_raw(v, f"{where}[{i}]") for i, v in enumerate(value)]
    if isinstance(value, tuple):
        # Kept a tuple, so strict validation refuses it where a list is declared.
        return tuple(_raw(v, f"{where}[{i}]") for i, v in enumerate(value))
    if isinstance(value, dict):
        return {k: _raw(v, f"{where}[{k!r}]") for k, v in value.items()}
    return value


def canonical_json(model: BaseModel) -> str:
    """JSON with sorted keys, so equal models give equal text and hash."""
    return json.dumps(
        model.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def dump(model: BaseModel) -> tuple[str, str, int, str]:
    """Return ``(hash, class name, schema version, JSON)`` for ``model``.

    The values the model holds are validated again, strictly, with the
    registered class before anything is serialised, so a model built or
    copied without validation cannot be stored.
    """
    name = type(model).__name__
    if name not in CURRENT or CURRENT[name][0] is not type(model):
        raise PayloadError(f"{name} is not a stored payload class")
    cls, version = CURRENT[name]
    try:
        checked = cls.model_validate(_raw(model, name))
    except ValidationError as exc:
        raise PayloadError(f"{name} refused on write: {exc}") from exc
    try:
        payload = canonical_json(checked)
    except ValueError as exc:  # a non-finite number: not JSON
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
    try:
        data = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise PayloadError(f"{name} v{stored} is not JSON: {exc}") from exc
    while version < current:
        step = UPGRADES.get((name, version))
        if step is None:
            raise PayloadError(f"no upgrade step for {name} v{version}")
        try:
            data = step(data)
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise PayloadError(
                f"{name} v{version} to v{version + 1} failed: {type(exc).__name__}: {exc}"
            ) from exc
        version += 1
    try:
        return cls.model_validate_json(json.dumps(data))
    except ValidationError as exc:
        raise PayloadError(f"{name} v{stored} does not load as v{current}: {exc}") from exc
