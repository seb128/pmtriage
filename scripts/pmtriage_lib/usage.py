"""Token and cost accounting read back from opencode's own session store.

opencode records per-session cost and token totals in a SQLite database.
Reading them after the call is more reliable than the two alternatives
tried (journal #7): ``opencode export`` truncates large sessions at ~196KB,
and ``--format json`` changes stdout, which the verdict is parsed from.

Each agent call is given a unique ``--title``; its session is found by that
title, and sub-agent sessions it spawned are included through their parent
links -- a call's cost is the whole tree's cost.

Strictly best-effort and read-only: a missing database, a schema change or a
locked file yields ``{}``.  Token counts are worth having; they are not worth
a verdict (journal #5).
"""

from __future__ import annotations

import os
import sqlite3
import uuid
from typing import Any

DEFAULT_DB = os.path.expanduser("~/.local/share/opencode/opencode.db")

_TOKEN_COLUMNS = {
    "input": "tokens_input",
    "output": "tokens_output",
    "reasoning": "tokens_reasoning",
    "cache-read": "tokens_cache_read",
    "cache-write": "tokens_cache_write",
}


def db_path() -> str:
    return os.environ.get("PMTRIAGE_OPENCODE_DB", DEFAULT_DB)


def new_title(package: str, skill: str) -> str:
    """A session title unique to one agent call."""
    return f"pmtriage {package} {skill} {uuid.uuid4().hex[:12]}"


def session_usage(title: str, path: str | None = None) -> dict[str, Any]:
    """Return ``{"tokens": {...}, "cost": float, "sessions": n}`` or ``{}``."""
    path = path or db_path()
    if not os.path.exists(path):
        return {}
    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
        try:
            return _usage(db, title)
        finally:
            db.close()
    except sqlite3.Error:
        return {}


def _usage(db: sqlite3.Connection, title: str) -> dict[str, Any]:
    roots = [r[0] for r in db.execute("SELECT id FROM session WHERE title = ?", (title,))]
    if not roots:
        return {}
    ids = set(roots)
    frontier = list(roots)
    while frontier:
        marks = ",".join("?" * len(frontier))
        children = [
            r[0]
            for r in db.execute(f"SELECT id FROM session WHERE parent_id IN ({marks})", frontier)
            if r[0] not in ids
        ]
        ids.update(children)
        frontier = children

    columns = ", ".join(f"COALESCE(SUM({c}), 0)" for c in _TOKEN_COLUMNS.values())
    marks = ",".join("?" * len(ids))
    row = db.execute(
        f"SELECT COALESCE(SUM(cost), 0), {columns} FROM session WHERE id IN ({marks})",
        sorted(ids),
    ).fetchone()
    tokens = {name: int(value) for name, value in zip(_TOKEN_COLUMNS, row[1:])}
    return {"tokens": tokens, "cost": round(float(row[0]), 6), "sessions": len(ids)}
