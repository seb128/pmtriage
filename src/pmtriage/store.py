"""The state store: one SQLite database in the state directory (ticket 03)."""

from __future__ import annotations

import datetime
import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from . import payloads
from .writer import RunMode

DB_NAME = "pmtriage.db"
MIGRATIONS_DIR = Path(__file__).parent / "migrations"

# Case outcomes (ticket 03, GLOSSARY.md); slice 3 adds "covered".
Outcome = Literal["not-matched", "lookup-failed", "report-only", "would-file", "filed"]


class StoreError(RuntimeError):
    pass


def default_state_dir() -> str:
    return os.environ.get("PMTRIAGE_STATE_DIR") or os.path.join(
        os.path.expanduser("~"), ".cache", "pmtriage", "state"
    )


def _migrations() -> list[str]:
    return [p.read_text() for p in sorted(MIGRATIONS_DIR.glob("[0-9][0-9][0-9][0-9]_*.sql"))]


@dataclass(frozen=True)
class RunRow:
    id: int
    started_at: datetime.datetime
    finished_at: datetime.datetime | None
    mode: RunMode
    excuses_generated: datetime.datetime
    devel_series: str
    pipeline_commit: str
    config_hash: str
    partial: bool
    packages_evaluated: int | None
    launchpad_writes: int | None


@dataclass(frozen=True)
class CaseRow:
    source: str
    new_version: str
    case: str
    outcome: Outcome
    reason: str | None
    detail: str | None
    condition: BaseModel | None
    proposal: BaseModel | None


def _ts(value: str | None) -> datetime.datetime | None:
    return None if value is None else datetime.datetime.fromisoformat(value)


def _row_id(cur: sqlite3.Cursor) -> int:
    """The id of the row an INSERT just added."""
    if cur.lastrowid is None:
        raise StoreError("the insert added no row")
    return cur.lastrowid


class Store:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    @classmethod
    def open(cls, state_dir: str) -> Store:
        os.makedirs(state_dir, exist_ok=True)
        conn = sqlite3.connect(os.path.join(state_dir, DB_NAME), isolation_level=None)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        store = cls(conn)
        store._migrate()
        return store

    def _migrate(self) -> None:
        migrations = _migrations()
        current = self._conn.execute("PRAGMA user_version").fetchone()[0]
        if current > len(migrations):
            raise StoreError(
                f"database is at version {current}, newer than this code ({len(migrations)})"
            )
        for number, sql in enumerate(migrations[current:], start=current + 1):
            try:
                self._conn.executescript(
                    f"BEGIN;\n{sql}\nPRAGMA user_version = {number};\nCOMMIT;"
                )
            except sqlite3.Error as exc:
                if self._conn.in_transaction:
                    self._conn.rollback()
                raise StoreError(f"migration {number} failed: {exc}") from exc

    def _put(self, model: BaseModel | None) -> str | None:
        if model is None:
            return None
        digest, name, version, payload = payloads.dump(model)
        self._conn.execute(
            "INSERT OR IGNORE INTO snapshot (hash, class_name, schema_version, payload) "
            "VALUES (?, ?, ?, ?)",
            (digest, name, version, payload),
        )
        return digest

    def _get(self, digest: str | None) -> BaseModel | None:
        if digest is None:
            return None
        name, version, payload = self._conn.execute(
            "SELECT class_name, schema_version, payload FROM snapshot WHERE hash = ?", (digest,)
        ).fetchone()
        return payloads.load(name, version, payload)

    # Writes

    def start_run(
        self,
        *,
        started_at: datetime.datetime,
        mode: RunMode,
        excuses_generated: datetime.datetime,
        devel_series: str,
        pipeline_commit: str,
        config_hash: str,
        partial: bool,
    ) -> int:
        cur = self._conn.execute(
            "INSERT INTO run (started_at, mode, excuses_generated, devel_series, "
            "pipeline_commit, config_hash, partial) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                started_at.isoformat(),
                mode,
                excuses_generated.isoformat(),
                devel_series,
                pipeline_commit,
                config_hash,
                int(partial),
            ),
        )
        return _row_id(cur)

    def add_package_evaluation(
        self, run_id: int, source: str, new_version: str, facts: BaseModel
    ) -> int:
        with self._conn:
            self._conn.execute("BEGIN")
            digest = self._put(facts)
            cur = self._conn.execute(
                "INSERT INTO package_evaluation (run_id, source, new_version, facts_hash) "
                "VALUES (?, ?, ?, ?)",
                (run_id, source, new_version, digest),
            )
        return _row_id(cur)

    def add_case_evaluation(
        self,
        package_evaluation_id: int,
        *,
        case: str,
        outcome: Outcome,
        reason: str | None,
        detail: str | None,
        condition: BaseModel | None,
        proposal: BaseModel | None,
    ) -> None:
        with self._conn:
            self._conn.execute("BEGIN")
            self._conn.execute(
                "INSERT INTO case_evaluation (package_evaluation_id, case_name, outcome, "
                "reason, detail, condition_hash, proposal_hash) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    package_evaluation_id,
                    case,
                    outcome,
                    reason,
                    detail,
                    self._put(condition),
                    self._put(proposal),
                ),
            )

    def finish_run(
        self,
        run_id: int,
        *,
        finished_at: datetime.datetime,
        packages_evaluated: int,
        launchpad_writes: int,
    ) -> None:
        self._conn.execute(
            "UPDATE run SET finished_at = ?, packages_evaluated = ?, launchpad_writes = ? "
            "WHERE id = ?",
            (finished_at.isoformat(), packages_evaluated, launchpad_writes, run_id),
        )

    # Reads

    def latest_run_id(self) -> int | None:
        row = self._conn.execute("SELECT max(id) FROM run").fetchone()
        latest: int | None = row[0]
        return latest

    def run(self, run_id: int) -> RunRow:
        row = self._conn.execute(
            "SELECT id, started_at, finished_at, mode, excuses_generated, devel_series, "
            "pipeline_commit, config_hash, partial, packages_evaluated, launchpad_writes "
            "FROM run WHERE id = ?",
            (run_id,),
        ).fetchone()
        if row is None:
            raise StoreError(f"no run {run_id}")
        return RunRow(
            id=row[0],
            started_at=datetime.datetime.fromisoformat(row[1]),
            finished_at=_ts(row[2]),
            mode=row[3],
            excuses_generated=datetime.datetime.fromisoformat(row[4]),
            devel_series=row[5],
            pipeline_commit=row[6],
            config_hash=row[7],
            partial=bool(row[8]),
            packages_evaluated=row[9],
            launchpad_writes=row[10],
        )

    def case_evaluations(self, run_id: int) -> list[CaseRow]:
        rows = self._conn.execute(
            "SELECT p.source, p.new_version, c.case_name, c.outcome, c.reason, c.detail, "
            "c.condition_hash, c.proposal_hash FROM case_evaluation c "
            "JOIN package_evaluation p ON p.id = c.package_evaluation_id "
            "WHERE p.run_id = ? ORDER BY c.id",
            (run_id,),
        ).fetchall()
        return [
            CaseRow(
                source=r[0],
                new_version=r[1],
                case=r[2],
                outcome=r[3],
                reason=r[4],
                detail=r[5],
                condition=self._get(r[6]),
                proposal=self._get(r[7]),
            )
            for r in rows
        ]
