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
import json
import os
import re
import sqlite3
import tempfile
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator, Literal, ParamSpec, Sequence, TypeVar

from pydantic import BaseModel

from . import payloads
from .model import Answer, Outcome, RunMode, WriteKind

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
    writes_stopped: bool | None
    #: Run-level lookups that failed (the team mapping).
    failed_lookups: list[str]
    #: The sources a partial run selected (``--package`` or ``--newest``);
    #: None for a full run, or one whose ``--newest`` found nothing late.
    packages: list[str] | None = None
    #: Set, with ``finished_at`` None, when the run was interrupted.
    interrupted_at: datetime.datetime | None = None


@dataclass(frozen=True)
class PackageRow:
    """One package evaluation read back, with its facts."""

    id: int
    source: str
    new_version: str
    facts: BaseModel


@dataclass(frozen=True)
class AnswerRecord:
    """One interpretation answer to record with its case evaluation."""

    point: str
    input: BaseModel
    answerer_kind: str
    answerer_version: str
    answer: BaseModel | None
    #: ``declined`` or ``check-failed`` when the answer is unsure, else None.
    unsure_source: str | None
    validation_errors: list[tuple[str, list[str | int]]] | None = None


@dataclass(frozen=True)
class AnswerRow:
    id: int
    case_evaluation_id: int
    point: str
    input: BaseModel
    answerer_kind: str
    answerer_version: str
    answer: BaseModel | None
    unsure_source: str | None
    #: For a failed check: the errors as (type, loc) pairs.
    validation_errors: list[tuple[str, list[str | int]]] | None = None


@dataclass(frozen=True)
class AnnotationRow:
    id: int
    #: Exactly one of the three is set: the record judged.
    answer_id: int | None
    case_evaluation_id: int | None
    #: Stored in the ``verdict`` column.
    assessment: Literal["right", "wrong"]
    part: str | None
    correct_answer: BaseModel | None
    source: str
    who: str
    created_at: datetime.datetime
    note: str | None
    #: A blocked package no case matched, judged as a whole (slice 15).
    package_evaluation_id: int | None = None


@dataclass(frozen=True)
class JudgedInput:
    """One distinct input an answerer version was asked, and the latest
    annotation on an answer to it (None if none)."""

    point: str
    answerer_kind: str
    answerer_version: str
    unsure: bool
    assessment: Literal["right", "wrong"] | None


@dataclass(frozen=True)
class WriteDecisionRow:
    """A case evaluation that went to the writer for a write (the promotion
    report, ticket 05), with its run."""

    case_evaluation_id: int
    run_id: int
    run_started_at: datetime.datetime
    run_mode: RunMode
    pipeline_commit: str
    source: str
    case: str
    outcome: Outcome
    reason: str | None
    #: The class of its proposal, which names the write kind.
    proposal_class: str
    #: For a would-file or would-update: an earlier run had one for the key.
    seen_before: bool
    blockage_start: datetime.datetime | None
    #: What tells apart several results of one case for a package (a MIR's
    #: dependency), part of its own-bug key.
    subject: str | None = None
    #: An interactive prompt's answer, ``yes`` or ``no``; None if not asked.
    answered: Answer | None = None


@dataclass(frozen=True)
class MissingFilingRow:
    """A filing intent whose bug is known (filed directly, or adopted by a
    later run's recovery) with no matching case evaluation on its run (a
    crash or Ctrl-C during the writer's call left the case evaluation
    unwritten): what the promotion report reconstructs a ``filed``
    decision from (backlog "Filings a crash left without a case
    evaluation"); matched by the filing's identity, never by its bug
    number alone (``Store.missing_filing_evaluations``)."""

    run_id: int
    run_started_at: datetime.datetime
    run_mode: RunMode
    pipeline_commit: str
    source: str
    case: str
    bug: int
    blockage_start: datetime.datetime | None
    #: The interactive answer stored with the intent, before any write.
    answered: Answer | None = None


@dataclass(frozen=True)
class OwnBugWriteRow:
    """A close check or a condition-changed comment of an own-bug task that
    went to the writer for a write (the promotion report, slice 18a), with
    its run."""

    run_id: int
    run_started_at: datetime.datetime
    run_mode: RunMode
    pipeline_commit: str
    kind: Literal["close", "update-own"]
    case: str
    bug: int
    #: The package of the task.
    package: str
    outcome: str
    reason: str | None
    #: For a would-close or would-comment: an earlier run had one for the task.
    seen_before: bool
    answered: Answer | None
    #: The reason a person gave for an interactive ``n``.
    note: str | None
    created_at: datetime.datetime


@dataclass(frozen=True)
class WrongAnnotationRow:
    """A ``wrong`` annotation on a case evaluation or on one of its answers."""

    id: int
    case_evaluation_id: int
    part: str | None
    note: str | None
    who: str
    created_at: datetime.datetime


@dataclass(frozen=True)
class CaseRow:
    id: int
    source: str
    new_version: str
    case: str
    outcome: Outcome
    reason: str | None
    detail: str | None
    condition: BaseModel | None
    proposal: BaseModel | None
    #: For a would-file: whether an earlier run already had a would-file for
    #: the same (source, case, blockage start) (ticket 05).
    seen_before: bool
    blockage_start: datetime.datetime | None
    coverage: BaseModel | None
    failed_lookups: list[str]
    bug: int | None
    #: An interactive prompt's answer, ``yes`` or ``no``; None if not asked.
    answered: Answer | None = None


@dataclass(frozen=True)
class OwnBugKey:
    """At most one open pmtriage bug per key (ticket 04): per package and
    blockage start, or, with ``shared``, per subject whichever package
    files it (amended 2026-11-23; a MIR's dependency source), or, with
    ``declined``, per package and subject whatever the blockage start (an
    allowlist request declined, ticket 13). ``source`` and
    ``blockage_start`` are the filing package's either way."""

    source: str
    case: str
    blockage_start: datetime.datetime
    #: ``Condition.shared_key``: what one bug is filed for across packages.
    shared: str | None = None
    #: ``Condition.declined_key``: after a declined request for that shared
    #: key, the package's own bug, whatever its blockage start (ticket 13,
    #: decision 11).
    declined: str | None = None

    def __post_init__(self) -> None:
        if self.shared is not None and self.declined is not None:
            raise ValueError("an own-bug key is shared or declined, not both")

    @property
    def stored_subject(self) -> str | None:
        """The subject a case evaluation for this key is stored with, as
        ``Condition.stored_subject`` writes it."""
        if self.shared is not None:
            return self.shared
        return None if self.declined is None else f"declined {self.declined}"

    @property
    def text(self) -> str:
        """The key as stored, one non-null text per shape (migration 15)."""
        if self.shared is not None:
            parts = ["shared", self.case, self.shared]
        elif self.declined is not None:
            parts = ["declined", self.case, self.source, self.declined]
        else:
            parts = ["package", self.case, self.source, self.blockage_start.isoformat()]
        return json.dumps(parts, separators=(",", ":"))


@dataclass(frozen=True)
class IntentRow:
    id: int
    run_id: int
    kind: WriteKind
    state: Literal["pending", "done"]
    #: The own-bug key; None for a write to a bug pmtriage did not file.
    key: OwnBugKey | None
    proposal: BaseModel
    filed_version: str | None
    condition: BaseModel | None
    created_at: datetime.datetime
    bug: int | None
    #: The follow-up writes that returned, in order.
    steps: list[str]
    finished_at: datetime.datetime | None
    #: The package and case the write is for: the key's on a filing, the
    #: blocked package's on an ``update-other``.
    source: str | None = None
    case: str | None = None
    #: An interactive prompt's answer, committed with the intent before any
    #: write, so a crash or a Ctrl-C mid-write never loses it (backlog
    #: "Filings a crash left without a case evaluation"). None if not asked.
    answered: Answer | None = None


@dataclass(frozen=True)
class RecoveryRow:
    """What recovery did with one pending intent in one run."""

    intent_id: int
    #: None for an ``update-other`` intent: it has no own-bug key.
    key: OwnBugKey | None
    outcome: Literal["adopted", "finished", "blocked"]
    reason: str | None
    bug: int | None
    matches: list[int] | None
    kind: WriteKind = "file"
    source: str | None = None
    case: str | None = None


@dataclass(frozen=True)
class ObservationRow:
    """What one run read back about one own bug."""

    run_id: int
    own_bug_id: int
    key: OwnBugKey
    bug: int
    read_failed: bool
    #: Each task on record by package, with the status read; None if the
    #: bug has no such task any more. Empty for a failed read.
    tasks: dict[str, str | None]
    tags: list[str] | None
    #: The sticky flag as it stood after this read, not as it stands now.
    management_ended: bool
    #: The packages whose task pmtriage had closed before this read, with
    #: the status it set, and of those, the ones a person reopened (slice 17).
    closed_by_pmtriage: dict[str, str] = field(default_factory=dict)
    reopened: frozenset[str] = frozenset()

    @property
    def task_status(self) -> str | None:
        """The status of the task pmtriage filed on (the key's source)."""
        return self.tasks.get(self.key.source)


@dataclass(frozen=True)
class OwnTaskRow:
    """One task of an own bug (ticket 04, amended 2026-11-23)."""

    id: int
    package: str
    #: Its API link: Launchpad gives tasks no id.
    task_link: str
    #: The blockage start of the package it is for; None for a task that
    #: blocks nothing (a MIR's dependency).
    blockage_start: datetime.datetime | None
    #: The version of the package the task was filed or added for; None
    #: for a task that blocks nothing.
    version: str | None = None
    #: Set when pmtriage closed the task (slice 17).
    closed_at: datetime.datetime | None = None
    closed_status: str | None = None
    #: Sticky: a person reopened the task after pmtriage closed it.
    human_reopened: bool = False


#: The statuses pmtriage closes a task with (ticket 04).
CloseStatus = Literal["Fix Released", "Invalid"]

#: What a close check found for one own-bug task (migration 0018).
CloseOutcome = Literal[
    "closed", "would-close", "report-only", "still-holds", "condition-gone", "lookup-failed"
]


@dataclass(frozen=True)
class CloseRow:
    """One close check of one own-bug task in one run."""

    id: int
    run_id: int
    bug: int
    key: OwnBugKey
    #: The package of the task checked.
    package: str
    outcome: CloseOutcome
    reason: str | None
    status: CloseStatus | None
    comment: str | None
    failed_lookups: list[str]
    answered: Answer | None
    #: The reason a person gave for an interactive ``n``.
    note: str | None = None


#: What a run did about an own-bug task whose condition changed (migration 0020).
CommentOutcome = Literal["commented", "would-comment", "report-only", "lookup-failed"]


@dataclass(frozen=True)
class CommentRow:
    """One condition-changed comment of one own-bug task in one run (slice 18)."""

    id: int
    run_id: int
    bug: int
    key: OwnBugKey
    #: The package of the task commented on.
    package: str
    outcome: CommentOutcome
    reason: str | None
    comment: str
    #: The task is closed, not by pmtriage: "human said fixed, still failing".
    human_closed: bool
    failed_lookups: list[str]
    answered: Answer | None
    note: str | None = None


@dataclass(frozen=True)
class OwnBugRow:
    id: int
    key: OwnBugKey
    bug: int
    #: Every task on record, oldest first: the filing package's first.
    tasks: list[OwnTaskRow]
    filed_version: str
    condition: BaseModel
    filed_in_run: int
    intent_id: int
    filed_at: datetime.datetime
    #: The condition the latest update comment described (slice 18).
    last_commented: BaseModel | None
    closed_at: datetime.datetime | None
    closed_status: str | None
    human_reopened: bool
    management_ended: bool

    @property
    def task_link(self) -> str:
        """The link of the task pmtriage filed on."""
        return self.tasks[0].task_link


_OWN_BUG_COLUMNS = (
    "id, source, case_name, blockage_start, bug, filed_version, condition_hash, "
    "filed_in_run, intent_id, filed_at, last_commented_hash, closed_at, closed_status, "
    "human_reopened, management_ended, own_key"
)


def _key(source: str, case: str, start: str, own_key: str | None) -> OwnBugKey:
    """The key read back: its shared subject from the stored text."""
    parts = json.loads(own_key) if own_key else []
    shared = parts[2] if parts and parts[0] == "shared" else None
    declined = parts[3] if parts and parts[0] == "declined" else None
    return OwnBugKey(source, case, datetime.datetime.fromisoformat(start), shared, declined)


def _ts(value: str | None) -> datetime.datetime | None:
    return None if value is None else datetime.datetime.fromisoformat(value)


def _row_id(cur: sqlite3.Cursor) -> int:
    """The id of the row an INSERT just added."""
    if cur.lastrowid is None:
        raise StoreError("the insert added no row")
    return cur.lastrowid


def _migrations_or_default(given: list[str] | None) -> list[str]:
    return migrations() if given is None else given


#: For a would-file or would-update ``c`` of package evaluation ``p``:
#: whether an earlier run had the same outcome for the same (source, case,
#: blockage start, subject) and write kind, by its proposal's class, since
#: ``update-own`` and ``update-other`` are both would-update (ticket 05).
#: Only such rows look back, through indexes (migration 0004). Rows from
#: before slice 3 have no blockage start, so they match nothing.
SEEN_BEFORE_SQL = """
CASE WHEN c.outcome IN ('would-file', 'would-update') THEN EXISTS (
    SELECT 1 FROM package_evaluation p2
    JOIN case_evaluation c2 ON c2.package_evaluation_id = p2.id
    WHERE p2.source = p.source AND p2.run_id < p.run_id
      AND c2.case_name = c.case_name AND c2.outcome = c.outcome
      AND c2.blockage_start = c.blockage_start AND c2.subject IS c.subject
      AND (SELECT class_name FROM snapshot WHERE hash = c2.proposal_hash)
          IS (SELECT class_name FROM snapshot WHERE hash = c.proposal_hash)
) ELSE 0 END
"""

#: A run's case evaluations, with ``SEEN_BEFORE_SQL``.
CASE_EVALUATIONS_SQL = f"""
SELECT p.source, p.new_version, c.case_name, c.outcome, c.reason, c.detail,
       c.condition_hash, c.proposal_hash, {SEEN_BEFORE_SQL},
       c.id, c.blockage_start, c.coverage_hash, c.failed_lookups, c.bug, c.answered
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
    def open_read_only(cls, state_dir: str) -> Store:
        """Open an existing store for reading only: nothing is created or
        migrated, and every write fails. WAL mode lets it read during a run."""
        path = os.path.join(state_dir, DB_NAME)
        if not os.path.exists(path):
            raise StoreError(f"no store in {state_dir}")
        known = len(_migrations_or_default(None))
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(
                f"file:{urllib.parse.quote(path)}?mode=ro",
                uri=True,
                isolation_level=None,
                timeout=BUSY_TIMEOUT,
            )
            current = _check_version(conn, known)
            if current < known:
                raise StoreError(
                    f"database is at version {current}, older than this code ({known}); "
                    "the next run migrates it"
                )
        except BaseException as exc:
            if conn is not None:
                conn.close()
            if isinstance(exc, sqlite3.Error):
                raise StoreError(f"cannot open the store in {state_dir}: {exc}") from exc
            raise
        return cls(conn, state_dir)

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
        failed_lookups: list[str] | None = None,
        packages: list[str] | None = None,
    ) -> int:
        self._new_snapshots = 0
        cur = self._conn.execute(
            "INSERT INTO run (started_at, mode, excuses_generated, devel_series, "
            "pipeline_commit, config_hash, partial, failed_lookups, packages) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                started_at.isoformat(),
                mode,
                excuses_generated.isoformat(),
                devel_series,
                pipeline_commit,
                config_hash,
                int(partial),
                json.dumps(failed_lookups) if failed_lookups else None,
                json.dumps(packages) if packages else None,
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
        blockage_start: datetime.datetime | None = None,
        coverage: BaseModel | None = None,
        failed_lookups: list[str] | None = None,
        bug: int | None = None,
        answers: list[AnswerRecord] | None = None,
        created_at: datetime.datetime | None = None,
        subject: str | None = None,
        answered: Answer | None = None,
    ) -> int:
        """Record one case evaluation and its interpretation answers, in one
        transaction. ``created_at`` stamps the answers; ``subject`` tells
        apart several results of one case for a package."""
        if answers and created_at is None:
            raise StoreError("answers need created_at")
        added: list[str] = []
        with self._conn:
            self._conn.execute("BEGIN")
            cur = self._conn.execute(
                "INSERT INTO case_evaluation (package_evaluation_id, case_name, outcome, "
                "reason, detail, condition_hash, proposal_hash, blockage_start, "
                "coverage_hash, failed_lookups, bug, subject, answered) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    package_evaluation_id,
                    case,
                    outcome,
                    reason,
                    detail,
                    self._put(condition, added),
                    self._put(proposal, added),
                    None if blockage_start is None else blockage_start.isoformat(),
                    self._put(coverage, added),
                    json.dumps(failed_lookups) if failed_lookups else None,
                    bug,
                    subject,
                    answered,
                ),
            )
            case_id = _row_id(cur)
            for a in answers or []:
                self._conn.execute(
                    "INSERT INTO answer (case_evaluation_id, point, input_hash, answerer_kind, "
                    "answerer_version, answer_hash, unsure_source, validation_errors, "
                    "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        case_id,
                        a.point,
                        self._put(a.input, added),
                        a.answerer_kind,
                        a.answerer_version,
                        self._put(a.answer, added),
                        a.unsure_source,
                        None if a.validation_errors is None else json.dumps(a.validation_errors),
                        created_at.isoformat() if created_at else None,
                    ),
                )
        self._new_snapshots += len(added)
        return case_id

    @_translated
    def finish_run(
        self,
        run_id: int,
        *,
        finished_at: datetime.datetime,
        packages_evaluated: int,
        launchpad_writes: int,
        writes_stopped: bool = False,
        failed_lookups: list[str] | None = None,
    ) -> None:
        """``failed_lookups``: run-level reads made after the run started
        (recovery, own bugs), added to those given to ``start_run``."""
        self._end_run(
            run_id,
            "finished_at",
            finished_at,
            packages_evaluated=packages_evaluated,
            launchpad_writes=launchpad_writes,
            writes_stopped=writes_stopped,
            failed_lookups=failed_lookups,
        )

    @_translated
    def interrupt_run(
        self,
        run_id: int,
        *,
        interrupted_at: datetime.datetime,
        packages_evaluated: int,
        launchpad_writes: int,
        writes_stopped: bool = False,
        failed_lookups: list[str] | None = None,
    ) -> None:
        """As ``finish_run``, with the counts reached so far; ``finished_at``
        stays NULL, so the sources never reached are not called absent."""
        self._end_run(
            run_id,
            "interrupted_at",
            interrupted_at,
            packages_evaluated=packages_evaluated,
            launchpad_writes=launchpad_writes,
            writes_stopped=writes_stopped,
            failed_lookups=failed_lookups,
        )

    def _end_run(
        self,
        run_id: int,
        column: Literal["finished_at", "interrupted_at"],
        at: datetime.datetime,
        *,
        packages_evaluated: int,
        launchpad_writes: int,
        writes_stopped: bool,
        failed_lookups: list[str] | None,
    ) -> None:
        row = self._conn.execute(
            "SELECT failed_lookups FROM run WHERE id = ?", (run_id,)
        ).fetchone()
        failed = (json.loads(row[0]) if row and row[0] else []) + list(failed_lookups or [])
        self._conn.execute(
            f"UPDATE run SET {column} = ?, packages_evaluated = ?, launchpad_writes = ?, "
            "new_snapshots = ?, writes_stopped = ?, failed_lookups = ? WHERE id = ?",
            (
                at.isoformat(),
                packages_evaluated,
                launchpad_writes,
                self._new_snapshots,
                int(writes_stopped),
                json.dumps(failed) if failed else None,
                run_id,
            ),
        )

    # Intents and own bugs (ticket 03): each call commits before it returns,
    # so a crash between two Launchpad calls leaves what was done on record.

    @_translated
    def add_filing_intent(
        self,
        run_id: int,
        key: OwnBugKey,
        *,
        proposal: BaseModel,
        filed_version: str,
        condition: BaseModel,
        created_at: datetime.datetime,
        answered: Answer | None = None,
    ) -> int:
        """Commit a ``pending`` filing intent, before the bug is created.
        ``answered``: an interactive prompt's answer, already given when the
        write is attempted, so it is never lost to a crash or Ctrl-C."""
        added: list[str] = []
        with self._conn:
            self._conn.execute("BEGIN")
            cur = self._conn.execute(
                "INSERT INTO intent (run_id, kind, state, own_key, source, case_name, "
                "blockage_start, proposal_hash, filed_version, condition_hash, created_at, "
                "answered) "
                "VALUES (?, 'file', 'pending', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    key.text,
                    key.source,
                    key.case,
                    key.blockage_start.isoformat(),
                    self._put(proposal, added),
                    filed_version,
                    self._put(condition, added),
                    created_at.isoformat(),
                    answered,
                ),
            )
        self._new_snapshots += len(added)
        return _row_id(cur)

    @_translated
    def set_intent_bug(self, intent_id: int, bug: int) -> None:
        """Commit the bug number, as soon as the create returned."""
        cur = self._conn.execute(
            "UPDATE intent SET bug = ? WHERE id = ? AND state = 'pending' AND bug IS NULL",
            (bug, intent_id),
        )
        if cur.rowcount != 1:
            raise StoreError(f"intent {intent_id} is not a pending intent without a bug")

    @_translated
    def add_intent_step(self, intent_id: int, step: str, *, done_at: datetime.datetime) -> None:
        """Commit one follow-up write that returned."""
        self._conn.execute(
            "INSERT INTO intent_step (intent_id, step, done_at) VALUES (?, ?, ?)",
            (intent_id, step, done_at.isoformat()),
        )

    @_translated
    def finish_filing(
        self,
        intent_id: int,
        *,
        task_link: str,
        finished_at: datetime.datetime,
        package: str | None = None,
        other_tasks: Sequence[tuple[str, str]] = (),
    ) -> int:
        """Write the own-bug row from the intent and mark the intent ``done``,
        in one transaction; return the own-bug row's id. ``task_link`` is
        the task the bug was created with, on ``package`` (the intent's
        source by default); ``other_tasks`` are (package, link) of the
        tasks added. The task on the intent's source carries its blockage
        start; the others block nothing."""
        with self._conn:
            self._conn.execute("BEGIN")
            row = self._conn.execute(
                "SELECT run_id, source, case_name, blockage_start, filed_version, "
                "condition_hash, bug, own_key FROM intent "
                "WHERE id = ? AND kind = 'file' AND state = 'pending' AND bug IS NOT NULL",
                (intent_id,),
            ).fetchone()
            if row is None:
                raise StoreError(f"intent {intent_id} is not a pending filing with a bug")
            cur = self._conn.execute(
                "INSERT INTO own_bug (own_key, source, case_name, blockage_start, bug, "
                "filed_version, condition_hash, filed_in_run, intent_id, filed_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    row[7],
                    row[1],
                    row[2],
                    row[3],
                    row[6],
                    row[4],
                    row[5],
                    row[0],
                    intent_id,
                    finished_at.isoformat(),
                ),
            )
            own_id = _row_id(cur)
            # One row per package: a task listed twice is one task.
            links = dict([(package or row[1], task_link), *other_tasks])
            tasks = [(p, link, row[3] if p == row[1] else None) for p, link in links.items()]
            self._conn.executemany(
                "INSERT INTO own_bug_task (own_bug_id, package, task_link, blockage_start, "
                "intent_id, added_at) VALUES (?, ?, ?, ?, ?, ?)",
                [(own_id, *t, intent_id, finished_at.isoformat()) for t in tasks],
            )
            self._conn.execute(
                "UPDATE intent SET state = 'done', finished_at = ? WHERE id = ?",
                (finished_at.isoformat(), intent_id),
            )
        return own_id

    @_translated
    def intent(self, intent_id: int) -> IntentRow:
        row = self._conn.execute(
            "SELECT id, run_id, kind, state, source, case_name, blockage_start, "
            "proposal_hash, filed_version, condition_hash, created_at, bug, finished_at, "
            "own_key, answered FROM intent WHERE id = ?",
            (intent_id,),
        ).fetchone()
        if row is None:
            raise StoreError(f"no intent {intent_id}")
        steps = [
            r[0]
            for r in self._conn.execute(
                "SELECT step FROM intent_step WHERE intent_id = ? ORDER BY rowid", (intent_id,)
            )
        ]
        return IntentRow(
            id=row[0],
            run_id=row[1],
            kind=row[2],
            state=row[3],
            key=None if row[13] is None else _key(row[4], row[5], row[6], row[13]),
            source=row[4],
            case=row[5],
            proposal=self.snapshot(row[7]),
            filed_version=row[8],
            condition=self._get(row[9]),
            created_at=datetime.datetime.fromisoformat(row[10]),
            bug=row[11],
            steps=steps,
            finished_at=_ts(row[12]),
            answered=row[14],
        )

    @_translated
    def add_update_intent(
        self,
        run_id: int,
        *,
        source: str,
        case: str,
        bug: int,
        proposal: BaseModel,
        version: str,
        condition: BaseModel | None,
        created_at: datetime.datetime,
        joins: OwnBugKey | None = None,
        answered: Answer | None = None,
    ) -> int:
        """Commit a ``pending`` update intent on ``bug`` for ``source``,
        before its first write: an ``update-other``, or with ``joins`` (the
        own bug's key, ``source``'s blockage start) an ``update-own``.
        ``answered``: an interactive prompt's answer, committed before any
        write (same as ``add_filing_intent``)."""
        added: list[str] = []
        kind = "update-other" if joins is None else "update-own"
        with self._conn:
            self._conn.execute("BEGIN")
            cur = self._conn.execute(
                "INSERT INTO intent (run_id, kind, state, own_key, blockage_start, source, "
                "case_name, proposal_hash, filed_version, condition_hash, created_at, bug, "
                "answered) "
                "VALUES (?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    kind,
                    None if joins is None else joins.text,
                    None if joins is None else joins.blockage_start.isoformat(),
                    source,
                    case,
                    self._put(proposal, added),
                    version,
                    self._put(condition, added),
                    created_at.isoformat(),
                    bug,
                    answered,
                ),
            )
        self._new_snapshots += len(added)
        return _row_id(cur)

    @_translated
    def finish_update(
        self,
        intent_id: int,
        *,
        finished_at: datetime.datetime,
        task_link: str | None = None,
        commented: bool = False,
        reopened: bool = False,
    ) -> None:
        """Mark an update intent ``done``; for an ``update-own``, record the
        task it added (``task_link``, None if it has none), for its package
        and blockage start, or with ``commented`` (a condition comment
        posted) its condition as the own bug's ``last commented``, or with
        ``reopened`` the package's task as the intent's blockage and
        version, its close cleared (slice 18a), in the same transaction."""
        with self._conn:
            self._conn.execute("BEGIN")
            cur = self._conn.execute(
                "UPDATE intent SET state = 'done', finished_at = ? "
                "WHERE id = ? AND kind IN ('update-other', 'update-own') AND state = 'pending'",
                (finished_at.isoformat(), intent_id),
            )
            if cur.rowcount != 1:
                raise StoreError(f"intent {intent_id} is not a pending update intent")
            if task_link is not None:
                cur = self._conn.execute(
                    "INSERT INTO own_bug_task (own_bug_id, package, task_link, blockage_start, "
                    "intent_id, added_at) "
                    "SELECT b.id, i.source, ?, i.blockage_start, i.id, ? FROM intent i "
                    "JOIN own_bug b ON b.bug = i.bug WHERE i.id = ? AND i.kind = 'update-own'",
                    (task_link, finished_at.isoformat(), intent_id),
                )
                if cur.rowcount != 1:
                    raise StoreError(f"intent {intent_id} is not an update-own of an own bug")
            if reopened:
                # The close stays in its history; a person's reopen flag
                # stays too: sticky (ticket 04).
                self._conn.execute(
                    "UPDATE own_bug_task_close SET reopened_in_run = i.run_id "
                    "FROM intent i JOIN own_bug b ON b.bug = i.bug "
                    "JOIN own_bug_task t ON t.own_bug_id = b.id AND t.package = i.source "
                    "WHERE i.id = ? AND own_bug_task_close.own_bug_task_id = t.id "
                    "AND own_bug_task_close.reopened_in_run IS NULL",
                    (intent_id,),
                )
                cur = self._conn.execute(
                    "UPDATE own_bug_task SET blockage_start = i.blockage_start, "
                    "intent_id = i.id, closed_at = NULL, closed_in_run = NULL, "
                    "closed_status = NULL "
                    "FROM intent i JOIN own_bug b ON b.bug = i.bug "
                    "WHERE i.id = ? AND i.kind = 'update-own' "
                    "AND own_bug_task.own_bug_id = b.id AND own_bug_task.package = i.source",
                    (intent_id,),
                )
                if cur.rowcount != 1:
                    raise StoreError(f"intent {intent_id} reopens no task of an own bug")
                # The filing package's task: the reopen's comment, once
                # posted, described its condition, as a condition comment
                # would have.
                self._conn.execute(
                    "UPDATE own_bug SET last_commented_hash = i.condition_hash "
                    "FROM intent i WHERE i.id = ? AND own_bug.bug = i.bug "
                    "AND own_bug.source = i.source AND EXISTS (SELECT 1 FROM intent_step s "
                    "WHERE s.intent_id = i.id AND s.step = 'comment')",
                    (intent_id,),
                )
            if commented:
                cur = self._conn.execute(
                    "UPDATE own_bug SET last_commented_hash = "
                    "(SELECT condition_hash FROM intent WHERE id = ?) "
                    "WHERE bug = (SELECT bug FROM intent WHERE id = ? AND kind = 'update-own')",
                    (intent_id, intent_id),
                )
                if cur.rowcount != 1:
                    raise StoreError(f"intent {intent_id} is not an update-own of an own bug")

    @_translated
    def pending_updates(self) -> list[IntentRow]:
        """Every update intent not ``done``, of either kind, oldest first."""
        ids = [
            r[0]
            for r in self._conn.execute(
                "SELECT id FROM intent WHERE kind IN ('update-other', 'update-own') "
                "AND state = 'pending' "
                "ORDER BY id"
            )
        ]
        return [self.intent(i) for i in ids]

    @_translated
    def pending_update(self, bug: int, source: str) -> IntentRow | None:
        """The update intent not ``done`` on ``bug`` for ``source``, of
        either kind."""
        row = self._conn.execute(
            "SELECT id FROM intent WHERE kind IN ('update-other', 'update-own') "
            "AND state = 'pending' "
            "AND bug = ? AND source = ? ORDER BY id LIMIT 1",
            (bug, source),
        ).fetchone()
        return None if row is None else self.intent(row[0])

    @_translated
    def pending_filings(self) -> list[IntentRow]:
        """Every filing intent not ``done``, oldest first: what recovery looks at."""
        ids = [
            r[0]
            for r in self._conn.execute(
                "SELECT id FROM intent WHERE kind = 'file' AND state = 'pending' ORDER BY id"
            )
        ]
        return [self.intent(i) for i in ids]

    @_translated
    def pending_filing(self, key: OwnBugKey) -> IntentRow | None:
        """The filing intent not ``done`` for ``key``, if any: it blocks the key."""
        row = self._conn.execute(
            "SELECT id FROM intent WHERE kind = 'file' AND state = 'pending' "
            "AND own_key = ? ORDER BY id LIMIT 1",
            (key.text,),
        ).fetchone()
        return None if row is None else self.intent(row[0])

    @_translated
    def known_bugs(self) -> set[int]:
        """Every bug number on record as pmtriage's: own bugs and filing
        intents; an ``update-other`` intent's bug is someone else's."""
        rows = self._conn.execute(
            "SELECT bug FROM intent WHERE kind = 'file' AND bug IS NOT NULL "
            "UNION SELECT bug FROM own_bug"
        )
        return {r[0] for r in rows}

    @_translated
    def add_recovery(
        self,
        run_id: int,
        intent_id: int,
        *,
        outcome: str,
        reason: str | None,
        bug: int | None,
        matches: list[int] | None,
    ) -> None:
        self._conn.execute(
            "INSERT INTO recovery (run_id, intent_id, outcome, reason, bug, matches) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                run_id,
                intent_id,
                outcome,
                reason,
                bug,
                None if matches is None else json.dumps(matches),
            ),
        )

    @_translated
    def recoveries(self, run_id: int) -> list[RecoveryRow]:
        rows = self._conn.execute(
            "SELECT r.intent_id, i.source, i.case_name, i.blockage_start, r.outcome, "
            "r.reason, r.bug, r.matches, i.kind, i.own_key FROM recovery r "
            "JOIN intent i ON i.id = r.intent_id "
            "WHERE r.run_id = ? ORDER BY r.id",
            (run_id,),
        ).fetchall()
        return [
            RecoveryRow(
                intent_id=r[0],
                key=None if r[9] is None else _key(r[1], r[2], r[3], r[9]),
                outcome=r[4],
                reason=r[5],
                bug=r[6],
                matches=None if r[7] is None else json.loads(r[7]),
                kind=r[8],
                source=r[1],
                case=r[2],
            )
            for r in rows
        ]

    @_translated
    def intents(self) -> list[IntentRow]:
        """Every intent, oldest first."""
        ids = [r[0] for r in self._conn.execute("SELECT id FROM intent ORDER BY id")]
        return [self.intent(i) for i in ids]

    def _own_bug_row(self, row: tuple[Any, ...]) -> OwnBugRow:
        tasks = [
            OwnTaskRow(
                id=t[0],
                package=t[1],
                task_link=t[2],
                blockage_start=_ts(t[3]),
                version=t[4],
                closed_at=_ts(t[5]),
                closed_status=t[6],
                human_reopened=bool(t[7]),
            )
            for t in self._conn.execute(
                # The version: the intent that filed or added the task was
                # made for its package; a task that blocks nothing has none.
                "SELECT t.id, t.package, t.task_link, t.blockage_start, "
                "CASE WHEN t.blockage_start IS NOT NULL THEN i.filed_version END, "
                "t.closed_at, t.closed_status, t.human_reopened FROM own_bug_task t "
                "JOIN intent i ON i.id = t.intent_id "
                "WHERE t.own_bug_id = ? ORDER BY t.id",
                (row[0],),
            )
        ]
        return OwnBugRow(
            id=row[0],
            key=_key(row[1], row[2], row[3], row[15]),
            bug=row[4],
            tasks=tasks,
            filed_version=row[5],
            condition=self.snapshot(row[6]),
            filed_in_run=row[7],
            intent_id=row[8],
            filed_at=datetime.datetime.fromisoformat(row[9]),
            last_commented=self._get(row[10]),
            closed_at=_ts(row[11]),
            closed_status=row[12],
            human_reopened=bool(row[13]),
            management_ended=bool(row[14]),
        )

    @_translated
    def open_own_bug(self, key: OwnBugKey) -> OwnBugRow | None:
        """The own bug pmtriage has not closed for ``key``, if any."""
        row = self._conn.execute(
            f"SELECT {_OWN_BUG_COLUMNS} FROM own_bug WHERE own_key = ? AND closed_at IS NULL",
            (key.text,),
        ).fetchone()
        return None if row is None else self._own_bug_row(row)

    @_translated
    def own_bug(self, bug: int) -> OwnBugRow | None:
        row = self._conn.execute(
            f"SELECT {_OWN_BUG_COLUMNS} FROM own_bug WHERE bug = ?", (bug,)
        ).fetchone()
        return None if row is None else self._own_bug_row(row)

    @_translated
    def own_bugs_not_closed(self) -> list[OwnBugRow]:
        """Every own bug pmtriage has not closed, oldest first."""
        rows = self._conn.execute(
            f"SELECT {_OWN_BUG_COLUMNS} FROM own_bug WHERE closed_at IS NULL ORDER BY id"
        ).fetchall()
        return [self._own_bug_row(r) for r in rows]

    @_translated
    def has_commentable_own_bug(self, source: str, case: str) -> bool:
        """An own bug filed for ``source``'s ``case``, still managed, whose
        filing task pmtriage has not closed or a person reopened: what
        ``update_comments.check`` looks at, in one query."""
        row = self._conn.execute(
            "SELECT 1 FROM own_bug b JOIN own_bug_task t "
            "ON t.own_bug_id = b.id AND t.package = b.source "
            "WHERE b.source = ? AND b.case_name = ? AND b.management_ended = 0 "
            "AND (t.closed_at IS NULL OR t.human_reopened = 1) LIMIT 1",
            (source, case),
        ).fetchone()
        return row is not None

    @_translated
    def own_bugs(self) -> list[OwnBugRow]:
        """Every own bug, closed by pmtriage or not, oldest first: a bug
        pmtriage closed is read back too, so a person reopening it is seen."""
        rows = self._conn.execute(f"SELECT {_OWN_BUG_COLUMNS} FROM own_bug ORDER BY id").fetchall()
        return [self._own_bug_row(r) for r in rows]

    @_translated
    def closed_own_bugs(self, key: OwnBugKey) -> list[OwnBugRow]:
        """Every own bug for ``key`` that pmtriage closed, newest first: a
        shared key can have had several."""
        rows = self._conn.execute(
            f"SELECT {_OWN_BUG_COLUMNS} FROM own_bug WHERE own_key = ? AND closed_at IS NOT NULL "
            "ORDER BY id DESC",
            (key.text,),
        ).fetchall()
        return [self._own_bug_row(r) for r in rows]

    @_translated
    def closed_invalid(self, source: str, case: str) -> OwnBugRow | None:
        """The latest own bug for ``source`` and ``case`` whose task on
        ``source`` pmtriage closed Invalid (deleted from -proposed): a later
        blockage's bug refers to it (ticket 04)."""
        row = self._conn.execute(
            f"SELECT {', '.join('b.' + c for c in _OWN_BUG_COLUMNS.split(', '))} "
            "FROM own_bug b JOIN own_bug_task t ON t.own_bug_id = b.id "
            "WHERE t.package = ? AND b.case_name = ? AND t.closed_status = 'Invalid' "
            "AND t.blockage_start IS NOT NULL ORDER BY t.closed_at DESC LIMIT 1",
            (source, case),
        ).fetchone()
        return None if row is None else self._own_bug_row(row)

    @_translated
    def add_close_intent(
        self,
        run_id: int,
        *,
        own: OwnBugRow,
        package: str,
        proposal: BaseModel,
        created_at: datetime.datetime,
        answered: Answer | None = None,
    ) -> int:
        """Commit a ``pending`` close intent on ``own``'s task on
        ``package``, before its first write. ``answered``: an interactive
        prompt's answer, committed before any write (same as
        ``add_filing_intent``)."""
        if not any(t.package == package for t in own.tasks):
            raise StoreError(f"bug {own.bug} has no task on {package} on record")
        added: list[str] = []
        with self._conn:
            self._conn.execute("BEGIN")
            cur = self._conn.execute(
                "INSERT INTO intent (run_id, kind, state, own_key, source, case_name, "
                "blockage_start, proposal_hash, created_at, bug, answered) "
                "VALUES (?, 'close', 'pending', ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    own.key.text,
                    package,
                    own.key.case,
                    # The own bug's: the intent's key reads back as its key.
                    own.key.blockage_start.isoformat(),
                    self._put(proposal, added),
                    created_at.isoformat(),
                    own.bug,
                    answered,
                ),
            )
        self._new_snapshots += len(added)
        return _row_id(cur)

    @_translated
    def finish_close(
        self,
        intent_id: int,
        *,
        finished_at: datetime.datetime,
        status: CloseStatus | None,
        bug_closed: bool,
    ) -> None:
        """Mark a close intent ``done``, in one transaction with the task's
        close (``status``; None when a person closed it first, so pmtriage
        closed nothing) and, with ``bug_closed`` (no task on record left
        open), the own bug's."""
        with self._conn:
            self._conn.execute("BEGIN")
            row = self._conn.execute(
                "SELECT bug, source, run_id FROM intent WHERE id = ? AND kind = 'close' "
                "AND state = 'pending'",
                (intent_id,),
            ).fetchone()
            if row is None:
                raise StoreError(f"intent {intent_id} is not a pending close intent")
            when = finished_at.isoformat()
            self._conn.execute(
                "UPDATE intent SET state = 'done', finished_at = ? WHERE id = ?", (when, intent_id)
            )
            if status is not None:
                self._conn.execute(
                    "UPDATE own_bug_task SET closed_at = ?, closed_status = ?, closed_in_run = ? "
                    "WHERE package = ? AND own_bug_id = (SELECT id FROM own_bug WHERE bug = ?)",
                    (when, status, row[2], row[1], row[0]),
                )
                self._conn.execute(
                    "INSERT INTO own_bug_task_close (own_bug_task_id, closed_in_run, closed_at, "
                    "closed_status) SELECT id, ?, ?, ? FROM own_bug_task WHERE package = ? "
                    "AND own_bug_id = (SELECT id FROM own_bug WHERE bug = ?)",
                    (row[2], when, status, row[1], row[0]),
                )
            if bug_closed:
                # The bug's status: the latest close pmtriage made on it;
                # none if pmtriage closed no task (a person closed them all).
                latest = self._conn.execute(
                    "SELECT closed_status FROM own_bug_task WHERE closed_status IS NOT NULL "
                    "AND own_bug_id = (SELECT id FROM own_bug WHERE bug = ?) "
                    "ORDER BY closed_at DESC, id DESC LIMIT 1",
                    (row[0],),
                ).fetchone()
                if latest is not None:
                    self._conn.execute(
                        "UPDATE own_bug SET closed_at = ?, closed_status = ? "
                        "WHERE bug = ? AND closed_at IS NULL",
                        (when, latest[0], row[0]),
                    )

    @_translated
    def reopened_in_run(self, run_id: int) -> set[int]:
        """The own-bug tasks ``run_id`` set back to New for a later
        blockage: an update-own's reopen step recorded, its intent done or
        still pending, whoever had closed the task (slice 18a review)."""
        return {
            r[0]
            for r in self._conn.execute(
                "SELECT t.id FROM intent i "
                "JOIN intent_step s ON s.intent_id = i.id AND s.step = 'reopen:' || i.source "
                "JOIN own_bug b ON b.bug = i.bug "
                "JOIN own_bug_task t ON t.own_bug_id = b.id AND t.package = i.source "
                "WHERE i.run_id = ? AND i.kind = 'update-own'",
                (run_id,),
            )
        }

    @_translated
    def pending_closes(self) -> list[IntentRow]:
        """Every close intent not ``done``, oldest first."""
        ids = [
            r[0]
            for r in self._conn.execute(
                "SELECT id FROM intent WHERE kind = 'close' AND state = 'pending' ORDER BY id"
            )
        ]
        return [self.intent(i) for i in ids]

    @_translated
    def pending_close(self, bug: int, package: str) -> IntentRow | None:
        row = self._conn.execute(
            "SELECT id FROM intent WHERE kind = 'close' AND state = 'pending' "
            "AND bug = ? AND source = ? ORDER BY id LIMIT 1",
            (bug, package),
        ).fetchone()
        return None if row is None else self.intent(row[0])

    @_translated
    def reopen_task(self, task_id: int) -> None:
        """Set the sticky ``human reopened`` flag on a task pmtriage closed,
        and on its bug."""
        with self._conn:
            self._conn.execute("BEGIN")
            self._conn.execute(
                "UPDATE own_bug_task SET human_reopened = 1 "
                "WHERE id = ? AND closed_at IS NOT NULL",
                (task_id,),
            )
            self._conn.execute(
                "UPDATE own_bug SET human_reopened = 1 "
                "WHERE id = (SELECT own_bug_id FROM own_bug_task WHERE id = ?)",
                (task_id,),
            )
            # Open again, so the record finds it as the key's open own bug,
            # unless another holds the key by now (the unique index).
            self._conn.execute(
                "UPDATE own_bug SET closed_at = NULL, closed_status = NULL "
                "WHERE id = (SELECT own_bug_id FROM own_bug_task WHERE id = ?) "
                "AND NOT EXISTS (SELECT 1 FROM own_bug o WHERE o.own_key = own_bug.own_key "
                "AND o.closed_at IS NULL)",
                (task_id,),
            )

    @_translated
    def add_close_evaluation(
        self,
        run_id: int,
        task_id: int,
        *,
        outcome: CloseOutcome,
        reason: str | None,
        status: CloseStatus | None,
        comment: str | None,
        failed_lookups: list[str],
        created_at: datetime.datetime,
        answered: Answer | None = None,
        note: str | None = None,
    ) -> None:
        self._conn.execute(
            "INSERT INTO close_evaluation (run_id, own_bug_task_id, outcome, reason, status, "
            "comment, failed_lookups, answered, created_at, note) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                run_id,
                task_id,
                outcome,
                reason,
                status,
                comment,
                json.dumps(failed_lookups) if failed_lookups else None,
                answered,
                created_at.isoformat(),
                note,
            ),
        )

    @_translated
    def close_evaluations(self, run_id: int) -> list[CloseRow]:
        rows = self._conn.execute(
            "SELECT c.id, c.run_id, b.bug, b.source, b.case_name, b.blockage_start, b.own_key, "
            "t.package, c.outcome, c.reason, c.status, c.comment, c.failed_lookups, c.answered, "
            "c.note "
            "FROM close_evaluation c JOIN own_bug_task t ON t.id = c.own_bug_task_id "
            "JOIN own_bug b ON b.id = t.own_bug_id WHERE c.run_id = ? ORDER BY c.id",
            (run_id,),
        ).fetchall()
        return [
            CloseRow(
                id=r[0],
                run_id=r[1],
                bug=r[2],
                key=_key(r[3], r[4], r[5], r[6]),
                package=r[7],
                outcome=r[8],
                reason=r[9],
                status=r[10],
                comment=r[11],
                failed_lookups=json.loads(r[12]) if r[12] else [],
                answered=r[13],
                note=r[14],
            )
            for r in rows
        ]

    @_translated
    def add_comment_evaluation(
        self,
        run_id: int,
        task_id: int,
        *,
        outcome: CommentOutcome,
        reason: str | None,
        comment: str,
        human_closed: bool,
        failed_lookups: list[str],
        created_at: datetime.datetime,
        answered: Answer | None = None,
        note: str | None = None,
    ) -> None:
        self._conn.execute(
            "INSERT INTO comment_evaluation (run_id, own_bug_task_id, outcome, reason, comment, "
            "human_closed, failed_lookups, answered, note, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                run_id,
                task_id,
                outcome,
                reason,
                comment,
                int(human_closed),
                json.dumps(failed_lookups) if failed_lookups else None,
                answered,
                note,
                created_at.isoformat(),
            ),
        )

    @_translated
    def comment_evaluations(self, run_id: int) -> list[CommentRow]:
        rows = self._conn.execute(
            "SELECT c.id, c.run_id, b.bug, b.source, b.case_name, b.blockage_start, b.own_key, "
            "t.package, c.outcome, c.reason, c.comment, c.human_closed, c.failed_lookups, "
            "c.answered, c.note "
            "FROM comment_evaluation c JOIN own_bug_task t ON t.id = c.own_bug_task_id "
            "JOIN own_bug b ON b.id = t.own_bug_id WHERE c.run_id = ? ORDER BY c.id",
            (run_id,),
        ).fetchall()
        return [
            CommentRow(
                id=r[0],
                run_id=r[1],
                bug=r[2],
                key=_key(r[3], r[4], r[5], r[6]),
                package=r[7],
                outcome=r[8],
                reason=r[9],
                comment=r[10],
                human_closed=bool(r[11]),
                failed_lookups=json.loads(r[12]) if r[12] else [],
                answered=r[13],
                note=r[14],
            )
            for r in rows
        ]

    @_translated
    def latest_condition(
        self, source: str, case: str, blockage_start: datetime.datetime, subject: str | None
    ) -> BaseModel | None:
        """The filing condition of the latest case evaluation of ``source``
        and ``case`` in the blockage that starts at ``blockage_start``, about
        ``subject`` (``case_evaluation.subject``: one package can have two
        allowlist bugs), in any run."""
        row = self._conn.execute(
            "SELECT c.condition_hash FROM case_evaluation c "
            "JOIN package_evaluation p ON p.id = c.package_evaluation_id "
            "WHERE p.source = ? AND c.case_name = ? AND c.condition_hash IS NOT NULL "
            "AND c.blockage_start = ? AND c.subject IS ? ORDER BY c.id DESC LIMIT 1",
            (source, case, blockage_start.isoformat(), subject),
        ).fetchone()
        return None if row is None else self._get(row[0])

    @_translated
    def add_observation(
        self,
        run_id: int,
        own_bug_id: int,
        *,
        read_failed: bool,
        statuses: dict[str, str] | None,
        tags: list[str] | None,
        management_ended: bool,
    ) -> None:
        """``statuses``: the status of each task read, by package (None for
        a failed read); a task on record and not read is gone.
        ``management_ended``: the sticky flag as it stands after this read."""
        with self._conn:
            self._conn.execute("BEGIN")
            self._conn.execute(
                "INSERT INTO own_bug_observation (run_id, own_bug_id, read_failed, "
                "tags, management_ended) VALUES (?, ?, ?, ?, ?)",
                (
                    run_id,
                    own_bug_id,
                    int(read_failed),
                    None if tags is None else json.dumps(tags),
                    int(management_ended),
                ),
            )
            if statuses is not None:
                tasks = self._conn.execute(
                    "SELECT id, package FROM own_bug_task WHERE own_bug_id = ?", (own_bug_id,)
                ).fetchall()
                self._conn.executemany(
                    "INSERT INTO own_bug_task_observation (run_id, own_bug_task_id, status) "
                    "VALUES (?, ?, ?)",
                    [(run_id, t[0], statuses.get(t[1])) for t in tasks],
                )

    @_translated
    def end_management(self, own_bug_id: int) -> None:
        """Set the sticky ``management ended`` flag (a human removed the case tag)."""
        self._conn.execute("UPDATE own_bug SET management_ended = 1 WHERE id = ?", (own_bug_id,))

    _OBSERVATION_SQL = (
        "SELECT o.run_id, o.own_bug_id, b.source, b.case_name, b.blockage_start, b.bug, "
        "o.read_failed, o.tags, o.management_ended, b.own_key "
        "FROM own_bug_observation o JOIN own_bug b ON b.id = o.own_bug_id "
    )

    def _observation_row(self, r: tuple[Any, ...]) -> ObservationRow:
        tasks = {
            t[0]: t[1]
            for t in self._conn.execute(
                "SELECT t.package, o.status FROM own_bug_task_observation o "
                "JOIN own_bug_task t ON t.id = o.own_bug_task_id "
                "WHERE o.run_id = ? AND t.own_bug_id = ? ORDER BY t.id",
                (r[0], r[1]),
            )
        }
        # pmtriage's closes made before this read and not reopened before
        # it, from their history: a later reopen leaves the read as it was.
        closed = self._conn.execute(
            "SELECT t.package, t.human_reopened, c.closed_status FROM own_bug_task_close c "
            "JOIN own_bug_task t ON t.id = c.own_bug_task_id "
            "WHERE c.closed_in_run < ? AND (c.reopened_in_run IS NULL OR c.reopened_in_run >= ?) "
            "AND t.own_bug_id = ? ORDER BY c.id",
            (r[0], r[0], r[1]),
        ).fetchall()
        return ObservationRow(
            run_id=r[0],
            own_bug_id=r[1],
            key=_key(r[2], r[3], r[4], r[9]),
            bug=r[5],
            read_failed=bool(r[6]),
            tasks=tasks,
            tags=None if r[7] is None else json.loads(r[7]),
            management_ended=bool(r[8]),
            closed_by_pmtriage={c[0]: c[2] for c in closed},
            reopened=frozenset(c[0] for c in closed if c[1]),
        )

    @_translated
    def observations(self, run_id: int) -> list[ObservationRow]:
        rows = self._conn.execute(
            self._OBSERVATION_SQL + "WHERE o.run_id = ? ORDER BY o.own_bug_id", (run_id,)
        ).fetchall()
        return [self._observation_row(r) for r in rows]

    @_translated
    def last_read(self, own_bug_id: int) -> ObservationRow | None:
        """The latest observation of the bug whose read succeeded, if any."""
        row = self._conn.execute(
            self._OBSERVATION_SQL + "WHERE o.own_bug_id = ? AND o.read_failed = 0 "
            "ORDER BY o.run_id DESC LIMIT 1",
            (own_bug_id,),
        ).fetchone()
        return None if row is None else self._observation_row(row)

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
            "new_snapshots, writes_stopped, failed_lookups, packages, interrupted_at "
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
            new_snapshots=row[11],
            writes_stopped=None if row[12] is None else bool(row[12]),
            failed_lookups=json.loads(row[13]) if row[13] else [],
            packages=json.loads(row[14]) if row[14] else None,
            interrupted_at=_ts(row[15]),
        )

    @_translated
    def package_evaluations(self, run_id: int) -> list[PackageRow]:
        rows = self._conn.execute(
            "SELECT id, source, new_version, facts_hash FROM package_evaluation "
            "WHERE run_id = ? ORDER BY id",
            (run_id,),
        ).fetchall()
        return [
            PackageRow(id=r[0], source=r[1], new_version=r[2], facts=self.snapshot(r[3]))
            for r in rows
        ]

    @_translated
    def case_evaluations(self, run_id: int) -> list[CaseRow]:
        rows = self._conn.execute(
            CASE_EVALUATIONS_SQL,
            (run_id,),
        ).fetchall()
        return [
            CaseRow(
                id=r[9],
                source=r[0],
                new_version=r[1],
                case=r[2],
                outcome=r[3],
                reason=r[4],
                detail=r[5],
                condition=self._get(r[6]),
                proposal=self._get(r[7]),
                seen_before=bool(r[8]),
                blockage_start=_ts(r[10]),
                coverage=self._get(r[11]),
                failed_lookups=json.loads(r[12]) if r[12] else [],
                bug=r[13],
                answered=r[14],
            )
            for r in rows
        ]

    @_translated
    def answers_for_run(self, run_id: int) -> list[AnswerRow]:
        return self._answers("p.run_id = ?", run_id)

    @_translated
    def answers(self, case_evaluation_id: int) -> list[AnswerRow]:
        """The interpretation answers recorded with one case evaluation."""
        return self._answers("c.id = ?", case_evaluation_id)

    def _answers(self, where: str, value: int) -> list[AnswerRow]:
        rows = self._conn.execute(
            "SELECT a.id, a.case_evaluation_id, a.point, a.input_hash, a.answerer_kind, "
            "a.answerer_version, a.answer_hash, a.unsure_source, a.validation_errors "
            "FROM answer a "
            "JOIN case_evaluation c ON c.id = a.case_evaluation_id "
            "JOIN package_evaluation p ON p.id = c.package_evaluation_id "
            f"WHERE {where} ORDER BY a.id",
            (value,),
        ).fetchall()
        return [
            AnswerRow(
                id=r[0],
                case_evaluation_id=r[1],
                point=r[2],
                input=self.snapshot(r[3]),
                answerer_kind=r[4],
                answerer_version=r[5],
                answer=self._get(r[6]),
                unsure_source=r[7],
                validation_errors=(
                    None if r[8] is None else [(t, loc) for t, loc in json.loads(r[8])]
                ),
            )
            for r in rows
        ]

    # Annotations (tickets 03, 10): append-only, written by annotations.record.

    @_translated
    def add_annotation(
        self,
        *,
        answer_id: int | None,
        case_evaluation_id: int | None,
        assessment: str,
        package_evaluation_id: int | None = None,
        part: str | None,
        correct_answer: BaseModel | None,
        source: str,
        who: str,
        created_at: datetime.datetime,
        note: str | None,
    ) -> int:
        added: list[str] = []
        with self._conn:
            self._conn.execute("BEGIN")
            cur = self._conn.execute(
                "INSERT INTO annotation (answer_id, case_evaluation_id, package_evaluation_id, "
                "verdict, part, correct_answer_hash, source, who, created_at, note) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    answer_id,
                    case_evaluation_id,
                    package_evaluation_id,
                    assessment,
                    part,
                    self._put(correct_answer, added),
                    source,
                    who,
                    created_at.isoformat(),
                    note,
                ),
            )
        self._new_snapshots += len(added)
        return _row_id(cur)

    @_translated
    def annotations(self, run_id: int) -> list[AnnotationRow]:
        """Every annotation on a record of ``run_id``: its package and case
        evaluations and their answers, oldest first."""
        rows = self._conn.execute(
            "SELECT n.id, n.answer_id, n.case_evaluation_id, n.verdict, n.part, "
            "n.correct_answer_hash, n.source, n.who, n.created_at, n.note, "
            "n.package_evaluation_id FROM annotation n "
            "LEFT JOIN answer a ON a.id = n.answer_id "
            "LEFT JOIN case_evaluation c "
            "ON c.id = coalesce(n.case_evaluation_id, a.case_evaluation_id) "
            "JOIN package_evaluation p "
            "ON p.id = coalesce(n.package_evaluation_id, c.package_evaluation_id) "
            "WHERE p.run_id = ? ORDER BY n.id",
            (run_id,),
        ).fetchall()
        return [
            AnnotationRow(
                id=r[0],
                answer_id=r[1],
                case_evaluation_id=r[2],
                assessment=r[3],
                part=r[4],
                correct_answer=self._get(r[5]),
                source=r[6],
                who=r[7],
                created_at=datetime.datetime.fromisoformat(r[8]),
                note=r[9],
                package_evaluation_id=r[10],
            )
            for r in rows
        ]

    @_translated
    def write_decisions(self) -> list[WriteDecisionRow]:
        """Every case evaluation of every run the writer decided a write for:
        written, held back as a would-write, attempted and failed, or put to
        a person at an interactive prompt, whatever then happened to it."""
        rows = self._conn.execute(
            "SELECT c.id, r.id, r.started_at, r.mode, r.pipeline_commit, p.source, "
            "c.case_name, c.outcome, c.reason, s.class_name, "
            f"{SEEN_BEFORE_SQL}, c.blockage_start, c.subject, c.answered "
            "FROM case_evaluation c "
            "JOIN package_evaluation p ON p.id = c.package_evaluation_id "
            "JOIN run r ON r.id = p.run_id "
            "JOIN snapshot s ON s.hash = c.proposal_hash "
            "WHERE c.outcome IN ('filed', 'would-file', 'updated', 'would-update') "
            "   OR c.reason = 'write-failed' OR c.answered IS NOT NULL "
            "ORDER BY r.id, c.id",
        ).fetchall()
        return [
            WriteDecisionRow(
                case_evaluation_id=r[0],
                run_id=r[1],
                run_started_at=datetime.datetime.fromisoformat(r[2]),
                run_mode=r[3],
                pipeline_commit=r[4],
                source=r[5],
                case=r[6],
                outcome=r[7],
                reason=r[8],
                proposal_class=r[9],
                seen_before=bool(r[10]),
                blockage_start=_ts(r[11]),
                subject=r[12],
                answered=r[13],
            )
            for r in rows
        ]

    @_translated
    def missing_filing_evaluations(self) -> list[MissingFilingRow]:
        """Every filing intent whose bug is known (filed directly, or
        adopted by a later run's recovery) but whose run wrote no case
        evaluation for it: a crash, or a Ctrl-C, during the writer's call
        left it unwritten (``write_decisions`` never sees it, so the
        promotion report would show the run's filing as 0; backlog
        "Filings a crash left without a case evaluation"). Recovery
        finishing the intent in a later run does not write one either, by
        design (ticket 03): the filing belongs to the run that made it.

        Matched by the filing's own identity (run, source, case, blockage
        start, and the shared or declined key's subject, as
        ``OwnBugKey.stored_subject`` and a case evaluation's ``subject``
        agree), never by the bug number: ``createBug`` can raise after
        Launchpad already created the bug, so the run that crashed there
        still writes a real (``write-failed``) case evaluation, with no
        bug number of its own, before a later run's recovery adopts the
        bug onto the intent; matching by bug number alone would miss that
        evaluation and double-count the filing.

        A filing intent whose bug is still unknown (the create itself was
        interrupted, or recovery found no single bug to adopt) is left
        out: whether Launchpad made a bug for it is not known, so nothing
        is reconstructed rather than guessed."""
        rows = self._conn.execute(
            "SELECT i.run_id, r.started_at, r.mode, r.pipeline_commit, i.source, "
            "i.case_name, i.blockage_start, i.bug, i.answered, i.own_key "
            "FROM intent i JOIN run r ON r.id = i.run_id "
            "WHERE i.kind = 'file' AND i.bug IS NOT NULL "
            "ORDER BY i.run_id, i.id"
        ).fetchall()
        out = []
        for r in rows:
            run_id, source, case_name, blockage_start = r[0], r[4], r[5], r[6]
            subject = _key(source, case_name, blockage_start, r[9]).stored_subject
            existing = self._conn.execute(
                "SELECT c.subject FROM case_evaluation c "
                "JOIN package_evaluation p ON p.id = c.package_evaluation_id "
                "WHERE p.run_id = ? AND p.source = ? AND c.case_name = ? "
                "AND c.blockage_start = ?",
                (run_id, source, case_name, blockage_start),
            ).fetchall()
            if any(e[0] == subject for e in existing):
                continue
            out.append(
                MissingFilingRow(
                    run_id=run_id,
                    run_started_at=datetime.datetime.fromisoformat(r[1]),
                    run_mode=r[2],
                    pipeline_commit=r[3],
                    source=source,
                    case=case_name,
                    blockage_start=_ts(blockage_start),
                    bug=r[7],
                    answered=r[8],
                )
            )
        return out

    @_translated
    def own_bug_write_decisions(self) -> list[OwnBugWriteRow]:
        """Every close and condition-changed comment of every run the
        writer decided a write for: written, held back, attempted and
        failed, or put to a person at an interactive prompt."""
        selects = []
        for table, kind, written, would in (
            ("close_evaluation", "close", "closed", "would-close"),
            ("comment_evaluation", "update-own", "commented", "would-comment"),
        ):
            selects.append(
                f"SELECT r.id, r.started_at, r.mode, r.pipeline_commit, '{kind}', b.case_name, "
                "b.bug, t.package, e.outcome, e.reason, "
                f"e.outcome = '{would}' AND EXISTS (SELECT 1 FROM {table} e2 "
                "  WHERE e2.own_bug_task_id = e.own_bug_task_id AND e2.run_id < e.run_id "
                "  AND e2.outcome = e.outcome), "
                "e.answered, e.note, e.created_at, e.id "
                f"FROM {table} e JOIN run r ON r.id = e.run_id "
                "JOIN own_bug_task t ON t.id = e.own_bug_task_id "
                "JOIN own_bug b ON b.id = t.own_bug_id "
                f"WHERE e.outcome IN ('{written}', '{would}') "
                "   OR e.reason = 'write-failed' OR e.answered IS NOT NULL"
            )
        rows = self._conn.execute(" UNION ALL ".join(selects) + " ORDER BY 1, 5, 15").fetchall()
        return [
            OwnBugWriteRow(
                run_id=r[0],
                run_started_at=datetime.datetime.fromisoformat(r[1]),
                run_mode=r[2],
                pipeline_commit=r[3],
                kind=r[4],
                case=r[5],
                bug=r[6],
                package=r[7],
                outcome=r[8],
                reason=r[9],
                seen_before=bool(r[10]),
                answered=r[11],
                note=r[12],
                created_at=datetime.datetime.fromisoformat(r[13]),
            )
            for r in rows
        ]

    @_translated
    def wrong_annotations(self) -> list[WrongAnnotationRow]:
        """Every ``wrong`` annotation on a case evaluation or its answers,
        newest first (one on a package evaluation is about no case)."""
        rows = self._conn.execute(
            "SELECT n.id, coalesce(n.case_evaluation_id, a.case_evaluation_id), n.part, "
            "n.note, n.who, n.created_at FROM annotation n "
            "LEFT JOIN answer a ON a.id = n.answer_id "
            "WHERE n.verdict = 'wrong' AND n.package_evaluation_id IS NULL "
            "ORDER BY n.id DESC",
        ).fetchall()
        return [
            WrongAnnotationRow(
                id=r[0],
                case_evaluation_id=r[1],
                part=r[2],
                note=r[3],
                who=r[4],
                created_at=datetime.datetime.fromisoformat(r[5]),
            )
            for r in rows
        ]

    @_translated
    def judged_inputs(self) -> list[JudgedInput]:
        """Every distinct input of every answerer version, across runs, with
        the latest annotation on any answer to it from that version (ticket
        10: the accuracy figure)."""
        rows = self._conn.execute(
            "SELECT a.point, a.answerer_kind, a.answerer_version, "
            "max(a.unsure_source IS NOT NULL), ("
            "  SELECT n.verdict FROM annotation n JOIN answer a2 ON a2.id = n.answer_id "
            "  WHERE a2.point = a.point AND a2.answerer_kind = a.answerer_kind "
            "  AND a2.answerer_version = a.answerer_version AND a2.input_hash = a.input_hash "
            "  ORDER BY n.id DESC LIMIT 1) "
            "FROM answer a "
            "GROUP BY a.point, a.answerer_kind, a.answerer_version, a.input_hash "
            "ORDER BY a.point, a.answerer_kind, a.answerer_version",
        ).fetchall()
        return [
            JudgedInput(
                point=r[0],
                answerer_kind=r[1],
                answerer_version=r[2],
                unsure=bool(r[3]),
                assessment=r[4],
            )
            for r in rows
        ]

    # What review has already judged (ticket 10): an input whose hash has an
    # annotation, in any run, is not offered again.

    @_translated
    def annotated_answers(self, run_id: int) -> set[int]:
        """The answers of ``run_id`` whose (point, input hash) has an annotation."""
        rows = self._conn.execute(
            "SELECT a.id FROM answer a "
            "JOIN case_evaluation c ON c.id = a.case_evaluation_id "
            "JOIN package_evaluation p ON p.id = c.package_evaluation_id "
            "WHERE p.run_id = ? AND EXISTS ("
            "  SELECT 1 FROM annotation n JOIN answer a2 ON a2.id = n.answer_id "
            "  WHERE a2.point = a.point AND a2.input_hash = a.input_hash)",
            (run_id,),
        ).fetchall()
        return {r[0] for r in rows}

    @_translated
    def annotated_case_evaluations(self, run_id: int) -> set[int]:
        """The case evaluations of ``run_id`` whose input, (source, version,
        case, outcome, condition, bug), has an annotation on such an evaluation or on one
        of its bug-coverage answers (an extraction answer is its own bucket's)."""
        rows = self._conn.execute(
            "SELECT c.id FROM case_evaluation c "
            "JOIN package_evaluation p ON p.id = c.package_evaluation_id "
            "WHERE p.run_id = ? AND EXISTS ("
            "  SELECT 1 FROM case_evaluation c2 "
            "  JOIN package_evaluation p2 ON p2.id = c2.package_evaluation_id "
            "  JOIN annotation n ON n.case_evaluation_id = c2.id OR n.answer_id IN ("
            "    SELECT a2.id FROM answer a2 WHERE a2.case_evaluation_id = c2.id "
            "    AND a2.point = 'bug-coverage') "
            "  WHERE p2.source = p.source AND p2.new_version = p.new_version "
            "    AND c2.case_name = c.case_name AND c2.outcome = c.outcome "
            "    AND c2.condition_hash IS c.condition_hash AND c2.bug IS c.bug)",
            (run_id,),
        ).fetchall()
        return {r[0] for r in rows}

    @_translated
    def annotated_packages(self, run_id: int) -> set[int]:
        """The package evaluations of ``run_id`` whose facts have an annotation
        on a package evaluation."""
        rows = self._conn.execute(
            "SELECT p.id FROM package_evaluation p WHERE p.run_id = ? AND EXISTS ("
            "  SELECT 1 FROM annotation n "
            "  JOIN package_evaluation p2 ON p2.id = n.package_evaluation_id "
            "  WHERE p2.facts_hash = p.facts_hash)",
            (run_id,),
        ).fetchall()
        return {r[0] for r in rows}
