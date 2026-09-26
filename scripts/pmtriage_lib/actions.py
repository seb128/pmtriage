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
WRITE_OPS = {"file-bug", "subscribe", "retry-build", "attach-patch"}
# Placeholder recorded when the agent's reply could not be parsed.  Not a
# verdict: it is in neither set above, so it can never be executed, and an
# action.yaml carrying it is never served from cache.
INVALID_OP = "agent-output-invalid"


def has_invalid(actions: list[dict[str, Any]]) -> bool:
    """True if any action is the unparsed-reply placeholder."""
    return any(isinstance(a, dict) and a.get("op") == INVALID_OP for a in actions)

# Required fields per write op, validated at the human gate so a malformed
# proposal is caught before it could ever be executed.
REQUIRED_FIELDS: dict[str, tuple[str, ...]] = {
    "file-bug": ("target", "title", "body", "tags"),
    "subscribe": ("target", "subscriber"),
    "retry-build": ("target", "arches", "reason"),
    "attach-patch": ("bug-id", "debdiff-path"),
}


class ActionError(RuntimeError):
    """Raised for malformed or unsupported actions."""


@dataclass
class ExecuteResult:
    op: str
    performed: bool
    message: str


def load_actions(path: str) -> list[dict[str, Any]]:
    with open(path, "r") as handle:
        data = yaml.safe_load(handle)
    if not isinstance(data, dict):
        raise ActionError(f"action file {path!r} did not parse to a mapping")

    # Backwards compatibility with old format
    if "op" in data:
        return [data]

    if "actions" not in data or not isinstance(data["actions"], list):
        raise ActionError(f"action file {path!r} must contain an 'actions' list")

    for action in data["actions"]:
        if not isinstance(action, dict) or "op" not in action:
            raise ActionError(f"action file {path!r} has a malformed action (missing 'op')")
    return data["actions"]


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
    delegated to ``writer`` (the ``launchpadlib`` executor). Without an
    authenticated writer a write op raises — the tool stays propose-only.
    Pass ``writer=make_lp_writer()`` from the CLI to enable real writes.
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


def make_lp_writer(*, client: Any = None) -> Callable[[dict[str, Any]], str]:
    """Return a writer callable backed by the authenticated LP client.

    Inject ``client`` in tests to avoid real Launchpad calls.
    """
    from pmtriage_lib.launchpad import file_bug, retry_builds

    def _writer(action: dict[str, Any]) -> str:
        op = action["op"]
        if op == "file-bug":
            return file_bug(action, client=client)
        if op == "retry-build":
            return retry_builds(action, client=client)
        raise ActionError(f"no writer for op {op!r}")

    return _writer
