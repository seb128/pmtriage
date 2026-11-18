"""The state store: one SQLite database in the state directory (ticket 03).

Two constraints the code does not enforce (handed to Deployment, ticket 03):

- One code version at a time. An opener that finds the store current
  takes no lock, so a process running older code can open the store just
  before newer code migrates it, then fail on the changed schema. Stop
  every pmtriage process before deploying code that adds a migration.
- The state directory must be writable, also for read-only views: SQLite
  in WAL mode creates its ``-wal`` and ``-shm`` files on open. A read-only
  copy (a backup) is read with the ``sqlite3`` tool, not ``pmtriage``.
"""

from __future__ import annotations

import contextlib
import datetime
import fcntl
import functools
import hashlib
import os
import re
import sqlite3
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator, ParamSpec, TypeVar

from pydantic import BaseModel

from . import payloads
from .model import Outcome, RunMode

P = ParamSpec("P")
R = TypeVar("R")

DB_NAME = "pmtriage.db"
FILES_DIR = "files"
LOCK_NAME = "run.lock"
MIGRATE_LOCK_NAME = "migrate.lock"
_SHA256_RE = re.compile(r"[0-9a-f]{64}")
MIGRATIONS_DIR = Path(__file__).parent / "migrations"


class StoreError(RuntimeError):
    pass


class LockHeldError(StoreError):
    """Another run holds the state directory's run lock."""


def _ensure_dir(path: str) -> None:
    try:
        os.makedirs(path, exist_ok=True)
    except OSError as exc:
        raise StoreError(f"cannot create {path}: {exc}") from exc


def _ensure_state_dir(path: str) -> None:
    """Create the state directory if needed, and make its entry durable.

    Every ancestor is synced on each call, not only those created now: an
    earlier call may have created them and then failed to sync, and a
    retry cannot tell. A handful of syncs per open is cheap.
    """
    _ensure_dir(path)
    current = os.path.abspath(path)
    try:
        while True:
            parent = os.path.dirname(current)
            _sync_dir(parent)
            if parent == current:
                break
            current = parent
    except OSError as exc:
        raise StoreError(f"cannot make {path} durable: {exc}") from exc


def _sync_dir(path: str) -> None:
    """Make the names in directory ``path`` durable."""
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _open_lock_file(path: str) -> int:
    try:
        return os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    except OSError as exc:
        raise StoreError(f"cannot open {path}: {exc}") from exc


@contextlib.contextmanager
def _migration_lock(state_dir: str) -> Iterator[None]:
    """A blocking exclusive ``flock``, so openers migrate one at a time."""
    fd = _open_lock_file(os.path.join(state_dir, MIGRATE_LOCK_NAME))
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


@contextlib.contextmanager
def run_lock(state_dir: str) -> Iterator[None]:
    """Hold the state directory's run lock for the length of a run; raise
    ``LockHeldError`` at once if another run holds it. Released when the
    block ends or the process dies."""
    _ensure_state_dir(state_dir)
    path = os.path.join(state_dir, LOCK_NAME)
    fd = _open_lock_file(path)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise LockHeldError(f"another run holds the lock ({path})") from exc
        yield
    finally:
        os.close(fd)


def default_state_dir() -> str:
    return os.environ.get("PMTRIAGE_STATE_DIR") or os.path.join(
        os.path.expanduser("~"), ".cache", "pmtriage", "state"
    )


def _migration_paths() -> list[Path]:
    return sorted(MIGRATIONS_DIR.glob("[0-9][0-9][0-9][0-9]_*.sql"))


def migration_names() -> list[str]:
    return [p.name for p in _migration_paths()]


def migrations() -> list[str]:
    """The SQL of every table migration, in order; step N sets ``user_version`` N."""
    return [p.read_text() for p in _migration_paths()]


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
    new_snapshots: int | None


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
    #: For a would-file: whether an earlier run already had a would-file for
    #: the same key. The key is (source, case) until slice 3 adds the
    #: blockage start.
    seen_before: bool


def _ts(value: str | None) -> datetime.datetime | None:
    return None if value is None else datetime.datetime.fromisoformat(value)


def _row_id(cur: sqlite3.Cursor) -> int:
    """The id of the row an INSERT just added."""
    if cur.lastrowid is None:
        raise StoreError("the insert added no row")
    return cur.lastrowid


def _migrations_or_default(given: list[str] | None) -> list[str]:
    return migrations() if given is None else given


#: A run's case evaluations; for a would-file, whether an earlier run had a
#: would-file for the same (source, case). Only would-file rows look back,
#: through indexes (migration 0004).
CASE_EVALUATIONS_SQL = """
SELECT p.source, p.new_version, c.case_name, c.outcome, c.reason, c.detail,
       c.condition_hash, c.proposal_hash,
       CASE WHEN c.outcome = 'would-file' THEN EXISTS (
           SELECT 1 FROM package_evaluation p2
           JOIN case_evaluation c2 ON c2.package_evaluation_id = p2.id
           WHERE p2.source = p.source AND p2.run_id < p.run_id
             AND c2.case_name = c.case_name AND c2.outcome = 'would-file'
       ) ELSE 0 END
FROM case_evaluation c
JOIN package_evaluation p ON p.id = c.package_evaluation_id
WHERE p.run_id = ?
ORDER BY c.id
"""


#: Seconds a statement waits for another connection's write lock.
BUSY_TIMEOUT = 5.0


def _connect(state_dir: str) -> sqlite3.Connection:
    try:
        return sqlite3.connect(
            os.path.join(state_dir, DB_NAME), isolation_level=None, timeout=BUSY_TIMEOUT
        )
    except sqlite3.Error as exc:
        raise StoreError(f"cannot open the store in {state_dir}: {exc}") from exc


def _use_wal(conn: sqlite3.Connection) -> None:
    if conn.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
        conn.execute("PRAGMA journal_mode=WAL")


def _check_version(conn: sqlite3.Connection, known: int) -> int:
    current: int = conn.execute("PRAGMA user_version").fetchone()[0]
    if current > known:
        raise StoreError(f"database is at version {current}, newer than this code ({known})")
    return current


def _translated(method: Callable[P, R]) -> Callable[P, R]:
    """Turn a database failure (busy, I/O, corruption) into a StoreError.
    Integrity errors are left as they are: they are bugs, not conditions."""

    @functools.wraps(method)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return method(*args, **kwargs)
        except sqlite3.IntegrityError:
            raise
        except sqlite3.Error as exc:
            raise StoreError(f"store {method.__name__}: {exc}") from exc

    return wrapper


class Store:
    def __init__(self, conn: sqlite3.Connection, state_dir: str) -> None:
        self._conn = conn
        self._files = os.path.join(state_dir, FILES_DIR)
        self._new_snapshots = 0
        self._files_dir_durable = False

    @classmethod
    def open(cls, state_dir: str, *, migrations: list[str] | None = None) -> Store:
        """Open (creating if needed) the store and bring its tables up to date.

        ``migrations`` replaces the packaged steps; tests use it to build a
        database at an old version.
        """
        steps = _migrations_or_default(migrations)
        _ensure_state_dir(state_dir)
        conn = _connect(state_dir)
        try:
            # Checked before any persistent setting changes the file.
            current = _check_version(conn, len(steps))
            if current < len(steps):
                # Openers take turns, so two cannot both read the same old
                # user_version and both apply the next step. A store already
                # current needs no lock, so read-only views work without it.
                with _migration_lock(state_dir):
                    current = _check_version(conn, len(steps))
                    # WAL is persistent: switched on only once every step
                    # has committed, so a failed migration changes nothing.
                    store = cls._prepare(conn, state_dir, wal=False)
                    store._migrate(steps, current)
                    _use_wal(conn)
            else:
                store = cls._prepare(conn, state_dir)
        except sqlite3.Error as exc:
            conn.close()
            raise StoreError(f"cannot open the store in {state_dir}: {exc}") from exc
        except BaseException:
            conn.close()
            raise
        return store

    @classmethod
    def _prepare(cls, conn: sqlite3.Connection, state_dir: str, *, wal: bool = True) -> Store:
        if wal:
            _use_wal(conn)
        conn.execute("PRAGMA foreign_keys=ON")
        return cls(conn, state_dir)

    def close(self) -> None:
        self._conn.close()

    @_translated
    def journal_mode(self) -> str:
        mode: str = self._conn.execute("PRAGMA journal_mode").fetchone()[0]
        return mode

    def _migrate(self, migrations: list[str], current: int) -> None:
        """Apply each pending step in its own transaction.

        Foreign keys are off while steps run, as SQLite requires for
        rebuilding a table others reference, and every key is checked
        before a step commits.
        """
        if current >= len(migrations):
            return
        self._conn.execute("PRAGMA foreign_keys=OFF")
        try:
            for number, sql in enumerate(migrations[current:], start=current + 1):
                self._apply(number, sql)
        finally:
            self._conn.execute("PRAGMA foreign_keys=ON")

    def _apply(self, number: int, sql: str) -> None:
        try:
            # executescript leaves the transaction open: the script has no COMMIT.
            self._conn.executescript(f"BEGIN;\n{sql}")
            broken = self._conn.execute("PRAGMA foreign_key_check").fetchall()
            if broken:
                raise StoreError(
                    f"migration {number} failed: foreign key check failed for "
                    + ", ".join(f"{r[0]} row {r[1]} -> {r[2]}" for r in broken[:5])
                )
            self._conn.execute(f"PRAGMA user_version = {number}")
            self._conn.execute("COMMIT")
        except sqlite3.Error as exc:
            self._rollback()
            raise StoreError(f"migration {number} failed: {exc}") from exc
        except BaseException:
            self._rollback()
            raise

    def _rollback(self) -> None:
        if self._conn.in_transaction:
            self._conn.rollback()

    def _put(self, model: BaseModel | None, added: list[str]) -> str | None:
        """Store ``model`` inside the caller's transaction; append its hash to
        ``added`` if it was new. The caller counts ``added`` once it commits."""
        if model is None:
            return None
        digest, name, version, payload = payloads.dump(model)
        cur = self._conn.execute(
            "INSERT OR IGNORE INTO snapshot (hash, class_name, schema_version, payload) "
            "VALUES (?, ?, ?, ?)",
            (digest, name, version, payload),
        )
        if cur.rowcount:
            added.append(digest)
        return digest

    @_translated
    def snapshot_count(self) -> int:
        count: int = self._conn.execute("SELECT count(*) FROM snapshot").fetchone()[0]
        return count

    # Large inputs, as files named by content hash beside the database

    def put_file(self, data: bytes) -> str:
        """Store ``data`` under its SHA-256 and return the hash, once the file
        and its name are on disk. A file already there with other contents
        is replaced. The directory is synced on every call, so a retry after
        a failed sync syncs again before the hash is returned."""
        digest = hashlib.sha256(data).hexdigest()
        path = os.path.join(self._files, digest)
        try:
            if not self._files_dir_durable:
                # Until the parent sync has succeeded once for this Store,
                # files/ itself might not survive a power loss; a retry after
                # a failed sync must sync again, not trust that it exists.
                _ensure_dir(self._files)
                _sync_dir(os.path.dirname(self._files))
                self._files_dir_durable = True
            if not self._file_matches(path, digest):
                self._publish(path, data)
            _sync_dir(self._files)
        except OSError as exc:
            raise StoreError(f"cannot store file {digest}: {exc}") from exc
        return digest

    def _publish(self, path: str, data: bytes) -> None:
        fd, tmp = tempfile.mkstemp(dir=self._files, prefix=".tmp-")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, path)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise

    @staticmethod
    def _file_matches(path: str, digest: str) -> bool:
        try:
            with open(path, "rb") as handle:
                return hashlib.sha256(handle.read()).hexdigest() == digest
        except FileNotFoundError:
            return False

    def read_file(self, digest: str) -> bytes:
        if not _SHA256_RE.fullmatch(digest):
            raise StoreError(f"{digest!r} is not a SHA-256 file name")
        try:
            with open(os.path.join(self._files, digest), "rb") as handle:
                data = handle.read()
        except FileNotFoundError as exc:
            raise StoreError(f"no file {digest}") from exc
        if hashlib.sha256(data).hexdigest() != digest:
            raise StoreError(f"file {digest} does not match its hash")
        return data

    def _get(self, digest: str | None) -> BaseModel | None:
        return None if digest is None else self.snapshot(digest)

    @_translated
    def raw_snapshot(self, digest: str) -> tuple[str, int, str]:
        """The payload exactly as stored: ``(class name, schema version, JSON)``."""
        row = self._conn.execute(
            "SELECT class_name, schema_version, payload FROM snapshot WHERE hash = ?", (digest,)
        ).fetchone()
        if row is None:
            raise StoreError(f"no snapshot {digest}")
        return row[0], row[1], row[2]

    def snapshot(self, digest: str) -> BaseModel:
        """The payload read through its upgrade chain, as the current class."""
        name, version, payload = self.raw_snapshot(digest)
        try:
            return payloads.load(name, version, payload)
        except payloads.PayloadError as exc:
            raise StoreError(
                f"snapshot {digest} ({name} v{version}) cannot be read: {exc}"
            ) from exc

    # Writes

    @_translated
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
        self._new_snapshots = 0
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

    @_translated
    def add_package_evaluation(
        self, run_id: int, source: str, new_version: str, facts: BaseModel
    ) -> int:
        added: list[str] = []
        with self._conn:
            self._conn.execute("BEGIN")
            digest = self._put(facts, added)
            cur = self._conn.execute(
                "INSERT INTO package_evaluation (run_id, source, new_version, facts_hash) "
                "VALUES (?, ?, ?, ?)",
                (run_id, source, new_version, digest),
            )
        self._new_snapshots += len(added)
        return _row_id(cur)

    @_translated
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
        added: list[str] = []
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
                    self._put(condition, added),
                    self._put(proposal, added),
                ),
            )
        self._new_snapshots += len(added)

    @_translated
    def finish_run(
        self,
        run_id: int,
        *,
        finished_at: datetime.datetime,
        packages_evaluated: int,
        launchpad_writes: int,
    ) -> None:
        self._conn.execute(
            "UPDATE run SET finished_at = ?, packages_evaluated = ?, launchpad_writes = ?, "
            "new_snapshots = ? WHERE id = ?",
            (
                finished_at.isoformat(),
                packages_evaluated,
                launchpad_writes,
                self._new_snapshots,
                run_id,
            ),
        )

    # Reads

    @_translated
    def latest_run_id(self) -> int | None:
        row = self._conn.execute("SELECT max(id) FROM run").fetchone()
        latest: int | None = row[0]
        return latest

    @_translated
    def run(self, run_id: int) -> RunRow:
        row = self._conn.execute(
            "SELECT id, started_at, finished_at, mode, excuses_generated, devel_series, "
            "pipeline_commit, config_hash, partial, packages_evaluated, launchpad_writes, "
            "new_snapshots FROM run WHERE id = ?",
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
            new_snapshots=row[11],
        )

    @_translated
    def case_evaluations(self, run_id: int) -> list[CaseRow]:
        rows = self._conn.execute(
            CASE_EVALUATIONS_SQL,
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
                seen_before=bool(r[8]),
            )
            for r in rows
        ]
