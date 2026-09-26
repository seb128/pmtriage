"""Combine one package's per-task actions into a package-level verdict.

The dispatcher emits one action per task, and nothing combined them, so the
AGENTS.md multi-reason rule -- *never skip while another blocker stands* --
was unenforceable on the third of the archive with more than one blocking
reason (journal #5).  This is that rule as code:

1. Every blocking reason in ``facts.reasons`` is mapped to the actions that
   addressed it.  A reason nothing addressed (no dispatcher branch for it,
   e.g. ``no-binaries``, ``cruft``, ``block``) is listed as ``unaddressed``.
2. The combined ``op`` is the most actionable one: a write op beats a
   verdict needing a human, which beats ``nothing-to-do``, which beats
   ``skip``.  So a linked bug's ``skip`` can never stand for the package
   while another reason still wants a bug filed.
3. A ``skip`` or ``nothing-to-do`` package verdict with unaddressed
   reasons is marked ``complete: false`` -- reported, not escalated, since
   some of those reasons are consequences of others.

Pure function over data; no model involved.  The per-task actions are kept
unchanged -- the summary sits beside them, it does not replace them.
"""

from __future__ import annotations

from typing import Any

from .actions import INVALID_OP, NOOP_OPS, WRITE_OPS

#: Which blocking reason each skill addresses.  ``None`` = cross-cutting.
SKILL_REASON: dict[str, str | None] = {
    "investigate-bug-already-linked": None,
    "investigate-autopkgtest": "autopkgtest",
    "report-mir": "depends",
    "investigate-unsatisfiable-dep": "depends",
    "investigate-dependencies-only": "depends",
    "investigate-ftbfs": "missingbuild",
    "investigate-nbs": "missingbuild",
    "investigate-arch-restriction-nbs": "missingbuild",
}

#: Needs a human decision before anything else can be said.
_NEEDS_HUMAN = {"unknown", INVALID_OP}


def _rank(op: str) -> int:
    if op in WRITE_OPS:
        return 4
    if op in _NEEDS_HUMAN or op not in NOOP_OPS:
        return 3  # unknown, unparsed, or an op nobody knows: a human looks
    if op == "skip":
        return 1
    return 2  # nothing-to-do / none


def summarise(
    reasons: list[str], skills: list[str], actions: list[dict[str, Any]]
) -> dict[str, Any]:
    """Return the package-level summary for ``action.yaml``."""
    by_reason: dict[str, list[str]] = {r: [] for r in sorted(reasons)}
    linked: list[str] = []
    for skill, action in zip(skills, actions):
        op = str(action.get("op") or INVALID_OP)
        reason = SKILL_REASON.get(skill)
        if skill not in SKILL_REASON:
            continue
        if reason is None:
            linked.append(op)
        else:
            by_reason.setdefault(reason, []).append(op)

    ops = [str(a.get("op") or INVALID_OP) for a in actions]
    combined = max(ops, key=_rank) if ops else "nothing-to-do"
    unaddressed = [r for r, got in by_reason.items() if not got]

    notes: list[str] = []
    complete = True
    if unaddressed and _rank(combined) <= 2:
        complete = False
        notes.append(
            f"No triage for blocking reason(s): {', '.join(unaddressed)}; "
            f"'{combined}' covers only the reasons that were examined."
        )
    if "skip" in linked and combined != "skip":
        notes.append(
            f"A linked bug was judged to cover the package, but another reason "
            f"still needs '{combined}': the linked bug does not settle it."
        )

    summary: dict[str, Any] = {
        "op": combined,
        "complete": complete,
        "by-reason": by_reason,
    }
    if linked:
        summary["linked-bug"] = linked
    if unaddressed:
        summary["unaddressed"] = unaddressed
    if notes:
        summary["notes"] = notes
    return summary
