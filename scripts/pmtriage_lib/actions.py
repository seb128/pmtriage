"""Structured, replayable triage actions (``reports/<pkg>/action.yaml``).

An action is a small op-based record the orchestrator writes at the human gate.
``pmtriage execute`` loads it and performs it deterministically. Phase 1 only
exercises the no-op verdicts (``skip`` / ``nothing-to-do``); the write ops
(``file-bug``, ``subscribe``) are recorded by the schema but executed by the
``launchpadlib`` writer added in Phase 2.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

import yaml

# Verdicts that require no Launchpad write.
NOOP_OPS = {"skip", "nothing-to-do", "none"}
# Verdicts that mutate Launchpad (implemented in Phase 2).
WRITE_OPS = {"file-bug", "subscribe"}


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


def execute_action(
    action: dict[str, Any],
    *,
    writer: Callable[[dict[str, Any]], str] | None = None,
) -> ExecuteResult:
    """Perform a structured action.

    No-op verdicts are reported without touching Launchpad. Write ops are
    delegated to ``writer`` (the ``launchpadlib`` executor); without one they
    raise, since Phase 1 ships no writer.
    """
    op = action.get("op")
    if op in NOOP_OPS:
        reason = action.get("reason", "")
        suffix = f": {reason}" if reason else ""
        return ExecuteResult(op=op, performed=False, message=f"{op}{suffix}")

    if op in WRITE_OPS:
        if writer is None:
            raise ActionError(
                f"write op {op!r} is not supported yet (Launchpad writer arrives in Phase 2)"
            )
        message = writer(action)
        return ExecuteResult(op=op, performed=True, message=message)

    raise ActionError(f"unknown action op {op!r}")
