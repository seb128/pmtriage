"""Structured, replayable triage actions (``reports/<pkg>/action.yaml``).

An action is a small op-based record the orchestrator writes at the human gate.
``pmtriage execute`` loads it and performs it deterministically. Phase 1 only
exercises the no-op verdicts (``skip`` / ``nothing-to-do``); the write ops
(``file-bug``, ``subscribe``, ``retry-build``) are recorded by the schema but
executed by the ``launchpadlib`` writer added in a later phase.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

import yaml

# Verdicts that require no Launchpad write.
NOOP_OPS = {"skip", "nothing-to-do", "none"}
# Verdicts that mutate Launchpad (the authenticated writer is a gated follow-up).
WRITE_OPS = {"file-bug", "subscribe", "retry-build"}

# Required fields per write op, validated at the human gate so a malformed
# proposal is caught before it could ever be executed.
REQUIRED_FIELDS: dict[str, tuple[str, ...]] = {
    "file-bug": ("target", "title", "body", "tags"),
    "subscribe": ("target", "subscriber"),
    "retry-build": ("target", "arches", "reason"),
}


class ActionError(RuntimeError):
    """Raised for malformed or unsupported actions."""


@dataclass
class ExecuteResult:
    op: str
    performed: bool
    message: str


def load_action(path: str) -> dict[str, Any]:
    with open(path, "r") as handle:
        action = yaml.safe_load(handle)
    if not isinstance(action, dict):
        raise ActionError(f"action file {path!r} did not parse to a mapping")
    if "op" not in action:
        raise ActionError(f"action file {path!r} has no 'op' field")
    return action


def validate_action(action: dict[str, Any]) -> None:
    """Validate a structured action's shape (used at the human gate).

    No-op verdicts only need an ``op``. Write ops must carry their required
    fields so a human reviews — and ``execute`` later replays — a fully-specified
    proposal. Raises ``ActionError`` on a missing field.
    """
    op = action.get("op")
    if op in NOOP_OPS:
        return
    if op in WRITE_OPS:
        missing = [f for f in REQUIRED_FIELDS.get(op, ()) if not action.get(f)]
        if missing:
            raise ActionError(
                f"action op {op!r} is missing required field(s): {', '.join(missing)}"
            )
        return
    raise ActionError(f"unknown action op {op!r}")


def execute_action(
    action: dict[str, Any],
    *,
    writer: Callable[[dict[str, Any]], str] | None = None,
) -> ExecuteResult:
    """Perform a structured action.

    No-op verdicts are reported without touching Launchpad. Write ops are
    delegated to ``writer`` (the ``launchpadlib`` executor). The authenticated
    writer is a gated Phase-2 follow-up, so without one a write op raises and the
    tool stays strictly propose-only.
    """
    op = action.get("op")
    if op in NOOP_OPS:
        reason = action.get("reason", "")
        suffix = f": {reason}" if reason else ""
        return ExecuteResult(op=op, performed=False, message=f"{op}{suffix}")

    if op in WRITE_OPS:
        validate_action(action)
        if writer is None:
            raise ActionError(
                f"write op {op!r} is recorded but not executed: the authenticated "
                f"launchpadlib writer is a gated follow-up. The proposal is valid "
                f"and replayable once the writer lands."
            )
        message = writer(action)
        return ExecuteResult(op=op, performed=True, message=message)

    raise ActionError(f"unknown action op {op!r}")
