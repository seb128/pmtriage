"""The writer: the only module that may write to Launchpad (ticket 05).

It takes a validated proposal, never a dict, and decides what happens to
it: the policy row and its write kind, the scope, an open own bug for the
key, the wait, the stop file, the running cap, then the run flag and the
row's mode. A write that is due is bracketed by an intent row (ticket 03):
the intent is committed before the bug is created, the bug number as soon
as the create returns, each follow-up write as it returns, then the
own-bug row with the intent ``done``.

The write credential is loaded here and nowhere else, only when the first
real write is about to happen; a missing or invalid file is an error,
never a browser prompt.
"""

from __future__ import annotations

import datetime
import logging
import os
import sys
import time
from collections import Counter
from dataclasses import dataclass, replace
from typing import Any, Callable, Iterator, Literal, NoReturn, get_args

from pydantic import BaseModel

from . import interactive, tags
from .annotations import ProposalResponse
from .cases import Condition, HeldKey
from .lp_read import (
    ATTEMPTS,
    DELAY_S,
    OPEN_STATUSES,
    SERVICE_ROOT,
    TIMEOUT_S,
    WONT_FIX,
    LookupFailedError,
    aware,
    entries,
    retrying_read,
    transient,
)
from .model import Model, RunMode, WriteKind, WriteOutcome
from .policy import ROW_CASES, Policy
from .proposals import (
    BugEdit,
    CloseBugProposal,
    FileBugProposal,
    TaskProposal,
    TaskStatus,
    UpdateOtherProposal,
    UpdateOwnProposal,
)
from .store import IntentRow, OwnBugKey, OwnBugRow, Store
from .teams import TeamMapping

log = logging.getLogger(__name__)

#: In the state directory; while it exists every write is held back.
STOP_FILE = "STOP-WRITES"

#: The name a failed team-mapping read is counted under.
TEAM_MAPPING_LOOKUP = "team-mapping"

#: The name a failed read of the filing target is counted under.
WRITE_TARGET_LOOKUP = "write-target"

#: The name a failed recovery search is counted under.
RECOVERY_SEARCH_LOOKUP = "recovery-search"

#: The name a failed read of an intent's bug is counted under.
RECOVERY_BUG_LOOKUP = "recovery-bug"

#: Every bug task status, for the recovery search: the bug may have been
#: closed or marked a duplicate since it was filed.
ALL_STATUSES = [*OPEN_STATUSES, "Fix Released", "Won't Fix", "Invalid", "Expired"]

#: Where the write credential is read from, unless configured otherwise.
CREDENTIALS_ENV = "PMTRIAGE_LP_CREDENTIALS"

#: Why a run stops when the token check is refused (journal #36).
TOKEN_REFUSED = "the Launchpad token is expired or revoked, renew it"

_TARGET_PREFIX = "ubuntu/+source/"

#: A close's outcomes besides the case evaluation's (slice 17).
CloseWriteOutcome = Literal["would-close", "closed"]

DecisionOutcome = Literal[
    WriteOutcome, CloseWriteOutcome, "report-only", "lookup-failed", "covered"
]


class WriteRefusedError(RuntimeError):
    """A write the writer never makes, whatever the policy says (ticket 05)."""


class _NoSingleMatchError(Exception):
    """Recovery's search found no bug to adopt, or several."""

    def __init__(self, reason: str, matches: list[int]) -> None:
        super().__init__(reason)
        self.reason = reason
        self.matches = matches


class WriterError(RuntimeError):
    """The write credential is missing or cannot be used."""


def default_credentials_path() -> str:
    return os.environ.get(CREDENTIALS_ENV) or os.path.join(
        os.path.expanduser("~"), ".cache", "pmtriage", "credentials"
    )


def authenticated_client(path: str) -> Any:
    """The authenticated Launchpad client, from the credentials file at
    ``path``. Never opens a browser: with no authorization engine, a token
    Launchpad refuses fails the request instead of starting a new login."""
    from launchpadlib.credentials import Credentials
    from launchpadlib.launchpad import Launchpad

    credentials = Credentials()
    try:
        with open(path) as handle:
            credentials.load(handle)
    except OSError as exc:
        raise WriterError(f"cannot read the Launchpad credentials {path}: {exc}") from exc
    except Exception as exc:  # configparser and launchpadlib errors alike
        raise WriterError(f"invalid Launchpad credentials {path}: {exc}") from exc
    cache = os.path.join(os.path.expanduser("~"), ".cache", "pmtriage", "launchpadlib")
    try:
        os.makedirs(cache, exist_ok=True)
        # Reads the service root: the first request the token is used for.
        return Launchpad(
            credentials,
            None,
            None,
            service_root=SERVICE_ROOT,
            cache=cache,
            timeout=TIMEOUT_S,
            version="devel",
        )
    except Exception as exc:  # network, refused token, cache directory alike
        if transient(exc):
            # Worth another attempt, as a read is (``Writer._client``).
            raise
        raise WriterError(f"cannot connect to Launchpad with {path}: {exc}") from exc


@dataclass(frozen=True)
class Filing:
    """What the writer records with a filing besides its proposal."""

    run_id: int
    key: OwnBugKey
    version: str
    condition: BaseModel
    #: The architectures whose failure-extraction answer the proposal
    #: quotes: an interactive ``n`` can say their excerpt or label was wrong.
    extracted: tuple[str, ...] = ()


@dataclass(frozen=True)
class Update:
    """What the writer records with an edit (``update-other`` or
    ``update-own``) besides its proposal: the package it is made for, whose
    task the edit adds."""

    run_id: int
    source: str
    version: str
    condition: BaseModel | None
    #: The package's blockage start: its own-bug key, which holds the edit.
    blockage_start: datetime.datetime
    #: The case's reason when the bug re-read already has the package's
    #: open task (``COVERED_REASON`` of the case module).
    covered_reason: str | None = None


class WriteDecision(Model):
    outcome: DecisionOutcome
    reason: str | None
    failed_lookup: str | None = None
    #: The bug filed, or the own bug covering the key.
    bug: int | None = None
    #: In an interactive run, the person's answer to the proposal.
    response: ProposalResponse | None = None


def _tasks_on(bug: Any, target: str) -> list[Any]:
    """The bug's tasks on ``target`` (``ubuntu/+source/<pkg>``), series
    tasks left out: their links name the series."""
    return _tasks_in(entries(bug.bug_tasks), target)


def _tasks_in(tasks: list[Any], target: str) -> list[Any]:
    """``_tasks_on`` over a task list read already."""
    marker = f"/{target}/+bug/"
    return [t for t in tasks if marker in str(t.self_link)]


def _read_bug(lp: Any, number: int) -> tuple[Any, list[Any]]:
    """The bug and its tasks, in one retried read: launchpadlib reads the
    task collection lazily, so a failure there is a failed read too."""

    def read() -> tuple[Any, list[Any]]:
        bug = lp.bugs[number]
        return bug, list(entries(bug.bug_tasks))

    return retrying_read(read, what=f"bug {number}")


def _closed_since(task: Any, since: datetime.datetime | None) -> bool:
    """Whether Launchpad dates the task's close after ``since``."""
    closed_at = getattr(task, "date_closed", None)
    return since is not None and closed_at is not None and aware(closed_at) > since


def _open_task_closed(tasks: list[Any], proposal: BugEdit) -> bool:
    """Whether the task the update needs open (``open_task``) is closed,
    or gone: a closed MIR bug does not count (ticket 01)."""
    if proposal.open_task is None:
        return False
    needed = _tasks_in(tasks, proposal.open_task)
    return not needed or str(needed[0].status) not in OPEN_STATUSES


def _read_for_update(
    lp: Any,
    proposal: UpdateOtherProposal | UpdateOwnProposal,
    *,
    started: bool,
    case_tag: str | None = None,
    reopened: bool = False,
    since: datetime.datetime | None = None,
) -> tuple[Any, str | None]:
    """The one read and recheck before an edit of either kind writes, on the
    first attempt and in recovery alike, always after any prompt so what a
    person or the MIR team did meanwhile counts (ticket 05). The bug, and
    why no edit may be made, if so: ``covered`` (the package's task is
    there, open, and this update made none of it yet), ``task-closed``
    (a person closed the package's task), ``bug-closed`` (the task that
    must stay open is closed). ``started``: steps were made before a
    crash, so an open task on the package may be this update's own. A
    closed bug covers nothing, so it is checked before ``covered``.
    ``case_tag``: an ``update-own``'s, whose removal by a person ended
    pmtriage's management of the bug (ticket 04): ``management-ended``,
    first. ``reopened``: the task to reopen was set New before a crash, so
    closed again it is a person's close: ``task-closed``; so is a close
    Launchpad dates after ``since``, the intent's time in recovery, when
    the reopen was taken but not recorded (slice 18a review)."""
    if proposal.bug is None:
        raise WriteRefusedError("an edit with no bug number: a would-file's bug")
    bug, tasks = _read_bug(lp, proposal.bug)
    if case_tag is not None and case_tag not in bug.tags:
        return bug, "management-ended"
    reopen = proposal.reopen_task if isinstance(proposal, UpdateOwnProposal) else None
    if reopen is not None:
        # The task to reopen: closed is what is expected; open again (a
        # person reopened it) covers the package, gone stops the edit.
        found = _tasks_in(tasks, reopen)
        if not found:
            return bug, "no-own-task"
        if str(found[0].status) not in OPEN_STATUSES and (
            reopened or _closed_since(found[0], since)
        ):
            return bug, "task-closed"
        if _open_task_closed(tasks, proposal):
            return bug, "bug-closed"
        if str(found[0].status) in OPEN_STATUSES and not started:
            return bug, "covered"
        return bug, None
    ours = _tasks_in(tasks, proposal.add_task.target) if proposal.add_task else []
    if ours and str(ours[0].status) not in OPEN_STATUSES:
        return bug, "task-closed"
    if _open_task_closed(tasks, proposal):
        return bug, "bug-closed"
    if ours and not started:
        return bug, "covered"
    return bug, None


@dataclass(frozen=True)
class _CloseRead:
    """The bug read again before a close writes, and what it shows."""

    bug: Any
    tasks: list[Any]
    #: Why no write may be made; None if the close may go on.
    why: str | None
    #: Whether pmtriage's status was set on the task (recovery only): its
    #: step recorded, the task in that status, or closed by Launchpad
    #: since the intent. Its close is then on record as pmtriage's, whatever
    #: a person did after.
    ours: bool


def _read_for_close(
    lp: Any,
    proposal: CloseBugProposal,
    case_tag: str | None,
    *,
    since: datetime.datetime | None = None,
    status_done: bool = False,
) -> _CloseRead:
    """The one read and recheck before a close writes, after any prompt.
    ``since``: the intent's time, in recovery only; a first attempt has
    written nothing, so any closed task is a person's. ``why``:
    ``management-ended`` (the case tag is gone, ticket 04),
    ``no-own-task``, ``task-closed`` (a person closed it, pmtriage's
    status never set), ``task-changed`` (pmtriage's status was set and the
    task is not in it any more: a person changed or reopened it)."""
    bug, tasks = _read_bug(lp, proposal.bug)
    ours_tasks = _tasks_in(tasks, proposal.target)
    if len(ours_tasks) != 1:
        return _CloseRead(bug, tasks, "no-own-task", status_done)
    task = ours_tasks[0]
    status = str(task.status)
    closed_at = getattr(task, "date_closed", None)
    ours = since is not None and (
        status_done
        or status == proposal.status
        or (closed_at is not None and aware(closed_at) >= since)
    )
    if case_tag is not None and case_tag not in [str(t) for t in bug.tags]:
        return _CloseRead(bug, tasks, "management-ended", ours)
    if since is None:
        return _CloseRead(bug, tasks, None if status in OPEN_STATUSES else "task-closed", False)
    if status == proposal.status:
        return _CloseRead(bug, tasks, None, ours)  # recorded, or taken before a crash
    if ours:
        return _CloseRead(bug, tasks, "task-changed", ours)
    return _CloseRead(bug, tasks, None if status in OPEN_STATUSES else "task-closed", ours)


def _person_name(person: Any) -> str:
    """A person's Launchpad name, without the ``~``: from launchpadlib's
    entry, or the ``~name`` string the tests' fake gives."""
    return str(getattr(person, "name", person)).removeprefix("~")


def _own_task(bug: Any, target: str) -> Any:
    """The bug's task on ``target``: the task pmtriage filed on, wherever a
    human added others."""
    found = _tasks_on(bug, target)
    if len(found) != 1:
        links = [str(t.self_link) for t in entries(bug.bug_tasks)]
        raise LookupFailedError(f"bug {bug.id}: no single task on {target} in {links}")
    return found[0]


def _package(target: str) -> str:
    return target.removeprefix(_TARGET_PREFIX)


def subscribe_step(name: str) -> str:
    """The intent step a subscription is recorded as once it returns."""
    return f"subscribe:{name}"


def assign_step(name: str) -> str:
    """The intent step an assignment is recorded as once it returns."""
    return f"assign:{name}"


def assign_fallback_step(name: str) -> str:
    """The intent step of subscribing ``name`` because Launchpad refused
    the assignment: never the same as a planned subscription's."""
    return f"assign-fallback:{name}"


#: What an assignment becomes if Launchpad refuses it, as a person reads it.
ASSIGN_FALLBACK = "(or subscribe them if Launchpad refuses)"


def subscriptions_left(proposal: FileBugProposal | BugEdit, done: list[str]) -> list[str]:
    """The proposal's subscribers, once each, whose step is not in ``done``."""
    names = dict.fromkeys(proposal.subscribers)
    return [name for name in names if subscribe_step(name) not in done]


def assignment_left(proposal: FileBugProposal, done: list[str]) -> str | None:
    """The proposal's assignee, unless assigned or, Launchpad having
    refused, subscribed instead."""
    name = proposal.assignee
    if name is None or {assign_step(name), assign_fallback_step(name)} & set(done):
        return None
    return name


def reopen_step(target: str) -> str:
    return f"reopen:{_package(target)}"


def add_task_step(task: TaskProposal) -> str:
    return f"add-task:{_package(task.target)}"


def task_status_step(task: TaskProposal) -> str:
    return f"status:{_package(task.target)}:{task.status}"


def task_assign_step(task: TaskProposal) -> str:
    return f"assign:{_package(task.target)}:{task.assignee}"


def task_assign_fallback_step(task: TaskProposal) -> str:
    return f"assign-fallback:{_package(task.target)}:{task.assignee}"


def _task_steps_left(task: TaskProposal, done: list[str]) -> list[str]:
    """The writes adding ``task`` still to make, as a person reads them."""
    left = []
    if add_task_step(task) not in done:
        left.append(f"add a task on {_package(task.target)}")
    if task.status is not None and task_status_step(task) not in done:
        left.append(f"set {_package(task.target)} {task.status}")
    if task.assignee is not None and not {
        task_assign_step(task),
        task_assign_fallback_step(task),
    } & set(done):
        left.append(f"assign ~{task.assignee} on {_package(task.target)} {ASSIGN_FALLBACK}")
    return left


def keyed(key: OwnBugKey, condition: BaseModel | None) -> OwnBugKey:
    """``key`` with the condition's shared or declined key: a bug filed
    for one is on record under it, whoever builds the key."""
    if isinstance(condition, Condition):
        shared = condition.shared_key()
        if shared is not None and key.shared != shared:
            return replace(key, shared=shared, declined=None)
        declined = condition.declined_key()
        if declined is not None and key.declined != declined:
            return replace(key, shared=None, declined=declined)
    return key


#: The reasons pmtriage's own record holds a package by, before any search
#: (``own_record_hold``): its own bug's key, or another package's bug for
#: the same shared key.
#: The record's answer for a package that joins an own bug for the same
#: shared key by ``update-own``; a filing it holds is never made.
JOIN_REASON = "joins-own-bug"

#: The record's answer for a key whose own bug pmtriage closed (slice 17).
OWN_BUG_CLOSED = "own-bug-closed"

#: The record's answer for a package blocked again whose task on an open
#: shared bug was closed in an earlier blockage: ``update-own`` reopens it
#: (slice 18a).
REOPEN_REASON = "reopens-own-task"

OWN_RECORD_REASONS = (
    "own-bug",
    OWN_BUG_CLOSED,
    "human-closed",
    "intent-pending",
    "shared-task-closed",
    "management-ended",
    JOIN_REASON,
    REOPEN_REASON,
)

#: Any date: unused by a shared key's text.
_EPOCH = datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)

#: The status Launchpad gives a task it creates.
NEW_TASK_STATUS = "New"

#: The intent steps of an edit besides its task and subscriptions.
TAGS_STEP = "tags"
COMMENT_STEP = "comment"
#: A close's first step: the task's status (its comment is ``COMMENT_STEP``).
CLOSE_STATUS_STEP = "status"


def update_steps_left(proposal: BugEdit, done: list[str]) -> list[str]:
    """The writes of an edit of either kind not in ``done``, as a person reads
    them, in the order they are made."""
    left = _task_steps_left(proposal.add_task, done) if proposal.add_task else []
    reopen = proposal.reopen_task if isinstance(proposal, UpdateOwnProposal) else None
    if reopen is not None and reopen_step(reopen) not in done:
        left.append(f"set {_package(reopen)} {NEW_TASK_STATUS}")
    left += [f"subscribe ~{name}" for name in subscriptions_left(proposal, done)]
    if proposal.add_tags and TAGS_STEP not in done:
        left.append(f"add tags {' '.join(proposal.add_tags)}")
    if proposal.comment and COMMENT_STEP not in done:
        left.append(f"comment {proposal.comment!r}")
    return left


def close_steps_left(proposal: CloseBugProposal, done: list[str]) -> list[str]:
    """The writes of a close not in ``done``, as a person reads them."""
    left = []
    if CLOSE_STATUS_STEP not in done:
        left.append(f"set {_package(proposal.target)} {proposal.status}")
    if COMMENT_STEP not in done:
        left.append(f"comment {proposal.comment!r}")
    return left


def follow_ups_left(proposal: FileBugProposal, done: list[str]) -> list[str]:
    """The follow-up writes not in ``done``, as a person reads them."""
    left = [f"subscribe ~{name}" for name in subscriptions_left(proposal, done)]
    assignee = assignment_left(proposal, done)
    if assignee is not None:
        left.append(f"assign ~{assignee} {ASSIGN_FALLBACK}")
    for task in proposal.other_tasks:
        left += _task_steps_left(task, done)
    return left


#: HTTP statuses Launchpad answers a write the account may not make with.
_REFUSED = (401, 403)


def _refused(exc: Exception) -> bool:
    return getattr(getattr(exc, "response", None), "status", None) in _REFUSED


def _refusal(exc: Exception) -> str:
    """``<status>: <Launchpad's message>`` on one line, without the
    response headers lazr.restfulclient puts in the error's text."""
    response = getattr(exc, "response", None)
    status = getattr(response, "status", "?")
    content = getattr(exc, "content", None)
    if isinstance(content, bytes):
        content = content.decode("utf-8", "replace")
    message = " ".join(str(content or "").split()) or getattr(response, "reason", "refused")
    return f"{status}: {message}"


RecoveryOutcome = Literal["adopted", "finished", "blocked"]


@dataclass(frozen=True)
class Recovery:
    """What recovery did with one pending filing intent (ticket 03).

    ``adopted``: the one matching bug is now the intent's, follow-ups done;
    ``finished``: the intent had its bug number, its follow-ups are done;
    ``blocked``: the key stays blocked, ``reason`` says why.
    """

    intent_id: int
    #: None for an edit's intent: it is recovered by its bug.
    key: OwnBugKey | None
    outcome: RecoveryOutcome
    reason: str | None
    bug: int | None
    #: The bugs the search found; None when no search was made.
    matches: list[int] | None
    #: The read that failed, counted on the run.
    failed_lookup: str | None = None
    #: Whether this recovery attempted at least one new Launchpad write (a
    #: follow-up still left to make), whatever then happened to it: a
    #: person's task closed, nothing left to do, or the intent's own bug
    #: never found are none of them (backlog "The run's write count leaves
    #: out recovery's writes", design journal #17). Counted on the run the
    #: same way a filing, an update, a close or a comment is, whether it
    #: finished or only got partway. A crash or Ctrl-C during the write
    #: itself (not at the prompt before it, review 2026-12-07, Kimi) still
    #: loses it: there is no ``Recovery`` to report it on, the same
    #: in-flight boundary the per-package loop already has; recover()
    #: being an iterator (below) only keeps every *earlier*, already
    #: finished recovery from being lost too.
    wrote: bool = False


def _utcnow() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


#: The exit status of a crash on purpose (``--crash-after-create``).
CRASH_EXIT = 70


def _die() -> NoReturn:
    """Stop the process as a crash would: no cleanup, no further commit."""
    print(
        "pmtriage: --crash-after-create: stopping right after the bug was created",
        file=sys.stderr,
        flush=True,
    )
    os._exit(CRASH_EXIT)


class Writer:
    def __init__(
        self,
        mode: RunMode,
        policy: Policy,
        *,
        state_dir: str,
        team_mapping: TeamMapping | None,
        store: Store,
        connect: Callable[[], Any] | None = None,
        credentials: str | None = None,
        now: Callable[[], datetime.datetime] = _utcnow,
        prompter: interactive.Prompter | None = None,
        crash_after_create: bool = False,
        crash: Callable[[], NoReturn] = _die,
        sleep: Callable[[float], object] = time.sleep,
    ) -> None:
        if mode == "interactive" and prompter is None:
            raise ValueError("an interactive writer needs a prompter")
        if crash_after_create and mode != "interactive":
            # So an unattended run can never crash itself on purpose.
            raise ValueError("--crash-after-create needs --interactive")
        self.mode = mode
        self.prompter = prompter
        #: Fault injection for recovery, at most once per run (build plan, slice 7).
        self._crash_pending = crash_after_create
        self._crash = crash
        self.policy = policy
        self.team_mapping = team_mapping
        self.store = store
        self.stop_path = os.path.join(state_dir, STOP_FILE)
        self.counts: Counter[tuple[str, WriteKind]] = Counter()
        #: Every real Launchpad write this writer has made so far (ticket
        #: 03, review 2026-12-06, Kimi): not every step a crash's recovery
        #: records, some of which only recognise what Launchpad already
        #: held (a status it was already in, a comment already posted, an
        #: assignee already set) and write nothing new. Recovery reads the
        #: delta around each intent it finishes to say whether it really
        #: wrote (``Recovery.wrote``).
        self._lp_writes = 0
        #: The filings a dry run proposed: a live run would have recorded each
        #: as a pending intent, which later packages of the run dedupe against.
        #: Kept here, never in the store, so a dry run leaves nothing behind.
        self.dry_run_filings: list[Filing] = []
        #: The stop file was seen at least once this run.
        self.writes_stopped = False
        path = credentials or default_credentials_path()
        self._connect = connect or (lambda: authenticated_client(path))
        self._lp: Any = None
        self._now = now
        self._sleep = sleep

    @property
    def failed_lookups(self) -> list[str]:
        """Run-level reads the writer was built without (the team mapping)."""
        return [TEAM_MAPPING_LOOKUP] if self.team_mapping is None else []

    def _wrote(self) -> None:
        """Record that a real Launchpad write (never a read) was just made."""
        self._lp_writes += 1

    def check_stop_file(self) -> bool:
        """Whether the stop file exists now; records in ``writes_stopped`` that
        it was seen. Checked before every write, so it takes effect mid-run."""
        stopped = os.path.exists(self.stop_path)
        self.writes_stopped |= stopped
        return stopped

    def precheck(self, row_name: str, kind: WriteKind, source: str) -> WriteDecision | None:
        """What needs no other fact than the policy and the team mapping: the
        row and its write kind, then the scope. None when a write may be due."""
        row = self.policy.row(row_name)
        if row is None or row.rule(kind) is None:
            return WriteDecision(outcome="report-only", reason="no-policy-row")
        if row.scope == "all":
            return None
        if self.team_mapping is None:
            return WriteDecision(
                outcome="lookup-failed", reason=None, failed_lookup=TEAM_MAPPING_LOOKUP
            )
        if self.team_mapping.teams_of(source) & set(row.scope.teams):
            return None
        return WriteDecision(outcome="report-only", reason="out-of-scope")

    def shared_key_held(self, case: str, shared: str) -> HeldKey | None:
        """What pmtriage's record holds for the shared key (allowlist
        needed, ticket 13): ``declined`` for an own bug whose request a
        person set Won't Fix (the task with no blockage start, decision
        11); ``open`` for a pending filing, a dry run's would-file, or any
        other own bug (one closed otherwise is ``own_record_hold``'s
        ``shared-task-closed``). A shared key's text names neither the
        package nor the blockage start, so neither is needed."""
        key = OwnBugKey(source="", case=case, blockage_start=_EPOCH, shared=shared)
        intent = self.store.pending_filing(key)
        if intent is not None:
            return HeldKey("open", intent.bug)
        if any(keyed(f.key, f.condition).text == key.text for f in self.dry_run_filings):
            return HeldKey("open", None)
        own = self.store.open_own_bug(key)
        if own is None:
            return None
        seen = self.store.last_read(own.id)
        statuses = seen.tasks if seen is not None else {}
        declined = any(
            t.blockage_start is None and statuses.get(t.package) == WONT_FIX for t in own.tasks
        )
        packages = frozenset(t.package for t in own.tasks)
        return HeldKey("declined" if declined else "open", own.bug, packages)

    def own_record_hold(self, key: OwnBugKey, condition: BaseModel | None) -> WriteDecision | None:
        """What pmtriage's own record says before any search or write, on
        the exact key (with the condition's shared key, ``keyed``): a
        pending filing blocks it (ticket 03); an own bug holds it, one a
        human closed suppresses refiling (ticket 04). On a shared key, the
        own bug's tasks decide (slice 13a): the package's task open is
        ``own-bug``, closed by a person ``human-closed``; with no task, a
        closed task that blocks nothing (the MIR's) is
        ``shared-task-closed``, else the package joins the bug
        (``JOIN_REASON``, by ``update-own``); the package's task closed in
        an earlier blockage is reopened (``REOPEN_REASON``, slice 18a). A
        dry run's would-files count as pending filings, so a dry run shows
        what a live run would do.
        From the store, since Launchpad's search may not list a bug just
        filed, or one whose filing is still pending."""
        key = keyed(key, condition)
        intent = self.store.pending_filing(key)
        if intent is not None:
            return WriteDecision(outcome="report-only", reason="intent-pending", bug=intent.bug)
        own = self.store.open_own_bug(key)
        if own is None or not any(t.package == key.source for t in own.tasks):
            # A bug pmtriage closed holds the same blockage of a package
            # with a task on it: it files nothing new, nor joins another bug
            # for the key. Never another package, nor another blockage
            # start (slice 17). Every closed bug for the key is looked at: a
            # shared key can have had several. A person's reopen makes one
            # open again (``Store.reopen_task``).
            held = self._closed_hold(key)
            if held is not None:
                return held
        if own is None:
            if key.shared is not None and any(
                keyed(f.key, f.condition).text == key.text for f in self.dry_run_filings
            ):
                return WriteDecision(outcome="report-only", reason=JOIN_REASON)
            return None
        # A closed status pmtriage did not set is a human close. From the
        # latest read that succeeded, so a failed read changes nothing.
        seen = self.store.last_read(own.id)
        statuses = seen.tasks if seen is not None else {}
        by_package = {t.package: t for t in own.tasks}

        def closed(package: str) -> bool:
            status = statuses.get(package)
            return status is not None and status not in OPEN_STATUSES

        def by_pmtriage(package: str) -> bool:
            task = by_package.get(package)
            return task is not None and task.closed_at is not None and not task.human_reopened

        task = by_package.get(key.source)
        if (
            key.shared is not None
            and task is not None
            and closed(key.source)
            and task.blockage_start is not None
            and key.blockage_start > task.blockage_start
        ):
            # Closed in an earlier blockage, the bug still open for others:
            # one task per package, so the later blockage reopens it.
            return self._shared_hold(own, closed) or WriteDecision(
                outcome="report-only", reason=REOPEN_REASON, bug=own.bug
            )
        if key.shared is None or task is not None:
            # No refiling for the key: a new blockage start is a new key.
            if closed(key.source):
                if by_pmtriage(key.source):
                    return WriteDecision(outcome="report-only", reason=OWN_BUG_CLOSED, bug=own.bug)
                return WriteDecision(outcome="report-only", reason="human-closed", bug=own.bug)
            return WriteDecision(outcome="covered", reason="own-bug", bug=own.bug)
        return self._shared_hold(own, closed) or WriteDecision(
            outcome="report-only", reason=JOIN_REASON, bug=own.bug
        )

    @staticmethod
    def _shared_hold(own: OwnBugRow, closed: Callable[[str], bool]) -> WriteDecision | None:
        """What holds an ``update-own`` on a shared own bug, joining or
        reopening a package's task."""
        if own.management_ended:
            # A person removed the case tag (ticket 04): the bug still holds
            # its key, but pmtriage writes nothing more on it.
            return WriteDecision(outcome="report-only", reason="management-ended", bug=own.bug)
        if any(t.blockage_start is None and closed(t.package) for t in own.tasks):
            # The request itself was settled (a MIR declined): a person
            # decides what the next package gets, never a second bug.
            return WriteDecision(outcome="report-only", reason="shared-task-closed", bug=own.bug)
        return None

    def _closed_hold(self, key: OwnBugKey) -> WriteDecision | None:
        """What a closed own bug for ``key`` holds for its package's same
        blockage, if one does."""
        for closed_bug in self.store.closed_own_bugs(key):
            task = next((t for t in closed_bug.tasks if t.package == key.source), None)
            if task is None or task.blockage_start != key.blockage_start:
                continue
            if task.closed_at is None:
                # A person closed the package's task; pmtriage the last one.
                return WriteDecision(
                    outcome="report-only", reason="human-closed", bug=closed_bug.bug
                )
            return WriteDecision(outcome="report-only", reason=OWN_BUG_CLOSED, bug=closed_bug.bug)
        return None

    def _decide(
        self,
        row_name: str,
        kind: WriteKind,
        key: OwnBugKey,
        condition: BaseModel | None,
        current_age: float | None,
        *,
        hold: Callable[[], WriteDecision | None] | None = None,
        record: bool = True,
        wait: bool = True,
    ) -> WriteDecision | None:
        """The decision, or None when the write is to be made now: held by
        pmtriage's own record (``own_record_hold``, in the pipeline's
        order; not with ``record=False``, for an ``update-own`` or a
        ``close``, which the record leads to), then by the write's own
        ``hold``. A ``close`` has neither scope nor wait: it touches only
        an own bug, filed in scope, and is made on the first run that sees
        the evidence (ticket 04). ``wait=False``: no wait either (the
        condition-changed comment, ticket 04 amended 2026-11-13)."""
        would: DecisionOutcome = "would-update"
        if kind == "file":
            would = "would-file"
        elif kind == "close":
            would = "would-close"
        # The pipeline asks precheck before its bug lookups, and the own-bug
        # record before "is it already reported"; asked again here so that
        # the writer enforces the whole policy on its own.
        if kind == "close":
            row_rule = self.policy.row(row_name)
            if row_rule is None or row_rule.rule(kind) is None:
                return WriteDecision(outcome="report-only", reason="no-policy-row")
        else:
            held = self.precheck(row_name, kind, key.source)
            if held is not None:
                return held
        held = self.own_record_hold(key, condition) if record else None
        if held is None and hold is not None:
            held = hold()
        if held is not None:
            return held
        row = self.policy.cases[row_name]
        rule = row.rule(kind)
        assert rule is not None  # checked by precheck
        if wait and kind != "close" and (current_age is None or current_age < row.wait_days):
            return WriteDecision(outcome="report-only", reason="waiting")
        if self.check_stop_file():
            return WriteDecision(outcome=would, reason="stopped")
        # A person decides each write: neither the row's mode nor its cap
        # applies (ticket 05).
        if self.mode == "interactive":
            return None
        # Dry-run would-files count too, so a dry run shows where the cap
        # would bite once the row is automatic.
        if self.counts[(row_name, kind)] >= rule.cap:
            return WriteDecision(outcome=would, reason="cap-exceeded")
        if self.mode == "dry-run" or rule.mode == "dry-run":
            self.counts[(row_name, kind)] += 1
            return WriteDecision(outcome=would, reason="dry-run")
        # A real write counts once it is attempted (``_file``): a read that
        # fails before it uses up nothing.
        return None

    def _client(self) -> Any:
        """The authenticated client, created on the first real write.
        Connecting reads the service root, so a network failure is retried
        as a read is; one that persists is ``LookupFailedError``, and the
        next write tries again (slice 18a, run 67). Anything else (no or
        invalid credentials, a refused token) is ``WriterError``: it stops
        the run."""
        if self._lp is not None:
            return self._lp
        for attempt in range(1, ATTEMPTS + 1):
            try:
                self._lp = self._connect()
                return self._lp
            except WriterError:
                raise
            except Exception as exc:
                if not transient(exc):
                    raise WriterError(f"cannot connect to Launchpad: {exc}") from exc
                if attempt == ATTEMPTS:
                    raise LookupFailedError(
                        f"could not connect to Launchpad after {ATTEMPTS} attempts: {exc}"
                    ) from exc
                self._sleep(DELAY_S * 2 ** (attempt - 1))
        raise AssertionError("unreachable")

    def check_token(self) -> str:
        """The name of the account the write token logs in as, from one
        signed read (``lp.me``): made by an interactive run once, before its
        first prompt, so an expired token shows there and not at the first
        ``y`` (journal #36). Connecting may read only a cached service root,
        so it proves nothing. A refused read (401, 403) is ``WriterError``:
        the token is expired or revoked. A network failure that persists is
        ``LookupFailedError``, as for a write's connection. The token's
        access level is not checked: no read reports it."""
        lp = self._client()
        try:
            return retrying_read(
                lambda: str(lp.me.name), what="the token's account", sleep=self._sleep
            )
        except LookupFailedError as exc:
            cause = exc.__cause__
            if isinstance(cause, Exception) and _refused(cause):
                raise WriterError(TOKEN_REFUSED) from cause
            raise

    @staticmethod
    def _check_type(method: str, proposal: object, cls: type[Model]) -> None:
        if not isinstance(proposal, cls):
            raise TypeError(f"{method} takes a {cls.__name__}, not {type(proposal).__name__}")

    def _check_own(self, kind: WriteKind, bug: int) -> None:
        own = self.store.own_bug(bug)
        if own is None:
            raise WriteRefusedError(f"{kind} on bug {bug}: not an own bug")

    def close_bug(self, row: str, proposal: CloseBugProposal, *, run_id: int) -> WriteDecision:
        """Close one task of an own bug: its status, then the evidence
        comment (ticket 04). Refused on a bug not in the own-bug record, a
        task not on record as pmtriage's, or another case's bug. The bug is
        read again first: a task a person closed meanwhile stands."""
        self._check_type("close_bug", proposal, CloseBugProposal)
        self._check_own("close", proposal.bug)
        own = self.store.own_bug(proposal.bug)
        assert own is not None
        package = _package(proposal.target)
        task = next((t for t in own.tasks if t.package == package), None)
        if task is None:
            raise WriteRefusedError(f"close on bug {proposal.bug}: no task on {package} on record")
        if own.key.case != ROW_CASES.get(row):
            raise WriteRefusedError(
                f"close on bug {proposal.bug}: filed for {own.key.case}, not policy row {row}"
            )

        def hold() -> WriteDecision | None:
            if own.management_ended:
                return WriteDecision(outcome="report-only", reason="management-ended", bug=own.bug)
            if task.human_reopened:
                # A person reopened what pmtriage closed: never again (ticket 04).
                return WriteDecision(outcome="report-only", reason="human-reopened", bug=own.bug)
            if task.closed_at is not None:
                return WriteDecision(outcome="report-only", reason="closed-already", bug=own.bug)
            if self.store.pending_close(own.bug, package) is not None:
                return WriteDecision(outcome="report-only", reason="intent-pending", bug=own.bug)
            return None

        decision = self._decide(row, "close", own.key, None, None, hold=hold, record=False)
        if decision is not None:
            return decision.model_copy(update={"bug": decision.bug or own.bug})
        if self.prompter is None:
            return self._close(row, proposal, run_id=run_id)
        context = f"{package}: {own.key.case} (policy row {row}), LP: #{own.bug}"
        response = interactive.ask_close(
            self.prompter,
            interactive.render_close(proposal, context=context),
            interactive.close_question(proposal),
        )
        if response.assessment == "wrong":
            return WriteDecision(
                outcome="would-close", reason="declined", bug=own.bug, response=response
            )
        decision = self._close(row, proposal, run_id=run_id, answered="yes")
        if decision.outcome == "closed":
            self.prompter.show(interactive.closed_line(own.bug, proposal.status))
        return decision.model_copy(update={"response": response})

    def _close(
        self,
        row: str,
        proposal: CloseBugProposal,
        *,
        run_id: int,
        answered: Literal["yes", "no"] | None = None,
    ) -> WriteDecision:
        own = self.store.own_bug(proposal.bug)
        assert own is not None
        try:
            read = _read_for_close(self._client(), proposal, tags.CASE_TAG[own.key.case])
        except LookupFailedError as exc:
            log.warning("cannot read bug %s: %s", proposal.bug, exc)
            return WriteDecision(
                outcome="lookup-failed", reason=None, failed_lookup=WRITE_TARGET_LOOKUP
            )
        if read.why is not None:
            # What a person did since the read-back stands (tickets 04, 05).
            return WriteDecision(outcome="report-only", reason=read.why, bug=proposal.bug)
        bug = read.bug
        if self.check_stop_file():
            return WriteDecision(outcome="would-close", reason="stopped", bug=proposal.bug)
        self.counts[(row, "close")] += 1
        intent = self.store.add_close_intent(
            run_id,
            own=own,
            package=_package(proposal.target),
            proposal=proposal,
            created_at=self._now(),
            answered=answered,
        )
        failed = self._finish_close(intent, bug, proposal, done=[], since=self._now())
        if failed == CLOSE_STATUS_STEP:
            # The status was not set, or not known to be: the task is not
            # closed; the intent stays pending for recovery (slice 17 review).
            return WriteDecision(outcome="report-only", reason="write-failed", bug=proposal.bug)
        if failed is not None:
            return WriteDecision(outcome="closed", reason="follow-up-failed", bug=proposal.bug)
        return WriteDecision(outcome="closed", reason=None, bug=proposal.bug)

    def _finish_close(
        self,
        intent: int,
        bug: Any,
        proposal: CloseBugProposal,
        *,
        done: list[str],
        since: datetime.datetime,
    ) -> str | None:
        """The status, then the comment, each checked on the bug first and
        committed as it returns (ticket 03), then the record; the step that
        failed, if one did. A status Launchpad set before a crash is
        recorded, not set again; a comment it took is not posted twice."""
        lp = self._client()
        step = CLOSE_STATUS_STEP
        try:
            task = _own_task(bug, proposal.target)
            if CLOSE_STATUS_STEP not in done:
                if str(task.status) != proposal.status:
                    task.status = proposal.status
                    self._wrote()
                    task.lp_save()
                self.store.add_intent_step(intent, CLOSE_STATUS_STEP, done_at=self._now())
            step = COMMENT_STEP
            if COMMENT_STEP not in done:
                if not self._commented(lp, bug, proposal.comment, since):
                    self._wrote()
                    bug.newMessage(content=proposal.comment)
                self.store.add_intent_step(intent, COMMENT_STEP, done_at=self._now())
            step = "read"
            tasks = entries(bug.bug_tasks)
        except Exception as exc:
            log.warning("bug %s: a close write failed: %s", bug.id, exc)
            return step
        self._finish_close_record(intent, tasks, proposal, status=proposal.status)
        return None

    def _finish_close_record(
        self, intent: int, tasks: list[Any], proposal: CloseBugProposal, *, status: Any
    ) -> None:
        """The intent ``done``, the task's close on record, and the bug's
        once no task on record is left open (a task gone counts as closed)."""
        own = self.store.own_bug(proposal.bug)
        assert own is not None
        package = _package(proposal.target)

        def still_open(other: str) -> bool:
            if other == package:
                return status is None and any(
                    str(t.status) in OPEN_STATUSES for t in _tasks_in(tasks, proposal.target)
                )
            found = _tasks_in(tasks, f"{_TARGET_PREFIX}{other}")
            return any(str(t.status) in OPEN_STATUSES for t in found)

        self.store.finish_close(
            intent,
            finished_at=self._now(),
            status=status,
            bug_closed=not any(still_open(t.package) for t in own.tasks),
        )

    def update_own(
        self,
        row: str,
        proposal: UpdateOwnProposal,
        update: Update,
        *,
        current_age: float | None,
    ) -> WriteDecision:
        """Join an own bug for the same shared key: add the package's task,
        its assignee, the subscriptions, then the comment (slice 13a). The
        bug is read again first, as for ``update-other``."""
        self._check_type("update_own", proposal, UpdateOwnProposal)
        case = ROW_CASES[row]
        if proposal.bug is not None:
            self._check_own("update-own", proposal.bug)
            own = self.store.own_bug(proposal.bug)
            assert own is not None
            if (own.key.case, own.key.shared) != (case, proposal.shared_key):
                raise WriteRefusedError(
                    f"update-own on bug {proposal.bug}: filed for {own.key.case} "
                    f"{own.key.shared}, not {case} {proposal.shared_key}"
                )
        if proposal.shared_key is None or (proposal.add_task is None) == (
            proposal.reopen_task is None
        ):
            # The condition comment is ``comment_own``'s: no wait, no task.
            raise WriteRefusedError(
                "update-own joins a shared key with a task, or reopens one: see comment_own"
            )
        key = OwnBugKey(update.source, case, update.blockage_start, proposal.shared_key)

        def hold() -> WriteDecision | None:
            bug = proposal.bug
            if bug is None:
                return None
            own = self.store.own_bug(bug)
            if own is not None and own.management_ended:
                return WriteDecision(outcome="report-only", reason="management-ended", bug=bug)
            if self.store.pending_update(bug, update.source) is None:
                return None
            return WriteDecision(outcome="report-only", reason="intent-pending", bug=bug)

        decision = self._decide(
            row, "update-own", key, update.condition, current_age, hold=hold, record=False
        )
        if decision is not None:
            return decision.model_copy(update={"bug": decision.bug or proposal.bug})
        if proposal.bug is None:
            # Joining a bug a would-file of this run proposes: there is no
            # bug to edit until it is filed.
            return WriteDecision(outcome="would-update", reason="joins-would-file")
        if self.prompter is None:
            return self._update(row, proposal, update, joins=key)
        context = f"{update.source} {update.version}: {case} (policy row {row})"
        response = interactive.ask_proposal(
            self.prompter,
            interactive.render_update(proposal, update_steps_left(proposal, []), context=context),
            interactive.update_question(proposal, update_steps_left(proposal, [])),
        )
        if response.assessment == "wrong":
            return WriteDecision(
                outcome="would-update", reason="declined", bug=proposal.bug, response=response
            )
        decision = self._update(row, proposal, update, joins=key, answered="yes")
        if decision.outcome == "updated":
            self.prompter.show(interactive.updated_line(proposal.bug))
        return decision.model_copy(update={"response": response})

    def comment_own(self, row: str, proposal: UpdateOwnProposal, update: Update) -> WriteDecision:
        """The condition-changed comment on an own bug (ticket 04; slice
        18): the comment alone, whatever the task's status (a person's
        close stands, the comment says it still fails), with no wait. On
        record as the own bug's ``last commented`` once written. Refused on
        a bug not in the own-bug record, or filed for another case or
        shared key. The bug is read again first: a removed case tag stops it."""
        self._check_type("comment_own", proposal, UpdateOwnProposal)
        if not proposal.condition_comment or proposal.bug is None:
            raise WriteRefusedError("a condition comment is a comment on a bug, and nothing else")
        self._check_own("update-own", proposal.bug)
        own = self.store.own_bug(proposal.bug)
        assert own is not None
        case = ROW_CASES.get(row)
        if (own.key.case, own.key.shared) != (case, proposal.shared_key):
            raise WriteRefusedError(
                f"update-own on bug {proposal.bug}: filed for {own.key.case} "
                f"{own.key.shared}, not {case} {proposal.shared_key}"
            )
        bug = own.bug

        def hold() -> WriteDecision | None:
            if own.management_ended:
                return WriteDecision(outcome="report-only", reason="management-ended", bug=bug)
            if self.store.pending_update(bug, update.source) is not None:
                return WriteDecision(outcome="report-only", reason="intent-pending", bug=bug)
            return None

        decision = self._decide(
            row, "update-own", own.key, update.condition, None, hold=hold, record=False, wait=False
        )
        if decision is not None:
            return decision.model_copy(update={"bug": decision.bug or bug})
        if self.prompter is None:
            return self._comment_own(row, proposal, update, own.key)
        context = f"{update.source} {update.version}: {own.key.case} (policy row {row})"
        response = interactive.ask_close(
            self.prompter,
            interactive.render_comment(proposal, context=context),
            interactive.comment_question(proposal),
        )
        if response.assessment == "wrong":
            return WriteDecision(
                outcome="would-update", reason="declined", bug=bug, response=response
            )
        decision = self._comment_own(row, proposal, update, own.key, answered="yes")
        if decision.outcome == "updated":
            self.prompter.show(interactive.updated_line(bug))
        return decision.model_copy(update={"response": response})

    def _comment_own(
        self,
        row: str,
        proposal: UpdateOwnProposal,
        update: Update,
        key: OwnBugKey,
        *,
        answered: Literal["yes", "no"] | None = None,
    ) -> WriteDecision:
        """The comment is the whole write: one Launchpad did not take is no
        update, and its intent stays pending for recovery (slice 18 review)."""
        decision = self._update(row, proposal, update, joins=key, answered=answered)
        if decision.reason == "follow-up-failed":
            return decision.model_copy(update={"outcome": "report-only", "reason": "write-failed"})
        return decision

    def update_other(
        self,
        row: str,
        proposal: UpdateOtherProposal,
        update: Update,
        *,
        current_age: float | None,
    ) -> WriteDecision:
        """Edit a bug pmtriage did not file: add the task, its assignee, the
        subscriptions, the tags, then the comment (ticket 05). The bug is
        read again first, so what a human did since the evaluation counts."""
        self._check_type("update_other", proposal, UpdateOtherProposal)
        task = proposal.add_task
        if task is not None and task.status not in (*get_args(TaskStatus), None):
            raise WriteRefusedError(
                f"update-other on bug {proposal.bug}: never closes (status {task.status!r})"
            )
        if proposal.bug in self.store.known_bugs():
            raise WriteRefusedError(f"update-other on bug {proposal.bug}: pmtriage's own bug")

        def hold() -> WriteDecision | None:
            pending = self.store.pending_update(proposal.bug, update.source)
            if pending is None:
                return None
            return WriteDecision(outcome="report-only", reason="intent-pending", bug=proposal.bug)

        # The package's own bug holds an edit of another's too (ticket 04).
        key = OwnBugKey(update.source, ROW_CASES[row], update.blockage_start)
        decision = self._decide(row, "update-other", key, update.condition, current_age, hold=hold)
        if decision is not None:
            if decision.reason in OWN_RECORD_REASONS:
                # pmtriage's own bug, or none yet: never the one to edit.
                return decision
            return decision.model_copy(update={"bug": proposal.bug})
        if self.prompter is None:
            return self._update(row, proposal, update)
        context = f"{update.source} {update.version}: {ROW_CASES[row]} (policy row {row})"
        response = interactive.ask_proposal(
            self.prompter,
            interactive.render_update(proposal, update_steps_left(proposal, []), context=context),
            interactive.update_question(proposal, update_steps_left(proposal, [])),
        )
        if response.assessment == "wrong":
            return WriteDecision(
                outcome="would-update", reason="declined", bug=proposal.bug, response=response
            )
        decision = self._update(row, proposal, update, answered="yes")
        if decision.outcome == "updated":
            self.prompter.show(interactive.updated_line(proposal.bug))
        return decision.model_copy(update={"response": response})

    def _update(
        self,
        row: str,
        proposal: UpdateOtherProposal | UpdateOwnProposal,
        update: Update,
        *,
        joins: OwnBugKey | None = None,
        answered: Literal["yes", "no"] | None = None,
    ) -> WriteDecision:
        """``joins``: the key of the own bug an ``update-own`` joins."""
        number = proposal.bug
        if number is None:
            raise WriteRefusedError("update-own with no bug number: a would-file's bug")
        kind: WriteKind = "update-other" if joins is None else "update-own"
        try:
            bug, why = _read_for_update(
                self._client(),
                proposal,
                started=False,
                case_tag=tags.CASE_TAG[ROW_CASES[row]] if joins is not None else None,
            )
        except LookupFailedError as exc:
            log.warning("cannot read bug %s: %s", number, exc)
            return WriteDecision(
                outcome="lookup-failed", reason=None, failed_lookup=WRITE_TARGET_LOOKUP
            )
        # A human may have acted since the evaluation (ticket 05).
        if why == "covered":
            reason = update.covered_reason if joins is None else "own-bug"
            return WriteDecision(outcome="covered", reason=reason, bug=number)
        if why is not None:
            return WriteDecision(outcome="report-only", reason=why, bug=number)
        if self.check_stop_file():
            return WriteDecision(outcome="would-update", reason="stopped", bug=number)
        self.counts[(row, kind)] += 1
        intent = self.store.add_update_intent(
            update.run_id,
            source=update.source,
            case=ROW_CASES[row],
            bug=number,
            proposal=proposal,
            version=update.version,
            condition=update.condition,
            created_at=self._now(),
            joins=joins,
            answered=answered,
        )
        if not self._finish_update(intent, bug, proposal, done=[], since=self._now()):
            return WriteDecision(outcome="updated", reason="follow-up-failed", bug=number)
        return WriteDecision(outcome="updated", reason=None, bug=number)

    def _finish_update(
        self,
        intent: int,
        bug: Any,
        proposal: BugEdit,
        *,
        done: list[str],
        since: datetime.datetime,
    ) -> bool:
        """The writes of an update not in ``done``, each checked on the bug
        first and committed as it returns (ticket 03), the comment last;
        False if one failed. An ``update-own`` records the task it added."""
        lp = self._client()
        try:
            if proposal.add_task is not None:
                self._add_task(intent, bug, proposal.add_task, done)
            reopen = proposal.reopen_task if isinstance(proposal, UpdateOwnProposal) else None
            if reopen is not None and reopen_step(reopen) not in done:
                task = _own_task(bug, reopen)
                if str(task.status) not in OPEN_STATUSES:
                    task.status = NEW_TASK_STATUS
                    self._wrote()
                    task.lp_save()
                self.store.add_intent_step(intent, reopen_step(reopen), done_at=self._now())
            for name in subscriptions_left(proposal, done):
                person = lp.people[name]
                self._wrote()
                bug.subscribe(person=person)
                self.store.add_intent_step(intent, subscribe_step(name), done_at=self._now())
            if proposal.add_tags and TAGS_STEP not in done:
                have = [str(t) for t in bug.tags]
                missing = [t for t in proposal.add_tags if t not in have]
                if missing:
                    bug.tags = have + missing
                    self._wrote()
                    bug.lp_save()
                self.store.add_intent_step(intent, TAGS_STEP, done_at=self._now())
            if proposal.comment and COMMENT_STEP not in done:
                if not self._commented(lp, bug, proposal.comment, since):
                    self._wrote()
                    bug.newMessage(content=proposal.comment)
                self.store.add_intent_step(intent, COMMENT_STEP, done_at=self._now())
        except Exception as exc:
            log.warning("bug %s: an update write failed: %s", bug.id, exc)
            return False
        self._finish_update_record(intent, bug, proposal)
        return True

    def _record_taken(self, intent: IntentRow, bug: Any, proposal: BugEdit) -> None:
        """The steps of an update-own Launchpad took before a crash kept
        them from the store, recorded from the bug when recovery makes no
        further write (slice 18a review): its reopen, the task open now or
        closed since the intent (pmtriage's doing, whatever a person did
        after), and its comment, posted by pmtriage's account since the
        intent. Each found is recorded before the next read; a read that
        fails for good raises ``LookupFailedError``."""
        if not isinstance(proposal, UpdateOwnProposal):
            return
        reopen = proposal.reopen_task
        since = intent.created_at
        if reopen is not None and reopen_step(reopen) not in intent.steps:
            tasks = retrying_read(
                lambda: _tasks_on(bug, reopen), what=f"bug {proposal.bug}", sleep=self._sleep
            )
            if any(str(t.status) in OPEN_STATUSES or _closed_since(t, since) for t in tasks):
                self.store.add_intent_step(intent.id, reopen_step(reopen), done_at=self._now())
        comment = proposal.comment
        if comment is not None and COMMENT_STEP not in intent.steps:
            lp = self._client()
            if retrying_read(
                lambda: self._commented(lp, bug, comment, since),
                what=f"comments of bug {proposal.bug}",
                sleep=self._sleep,
            ):
                self.store.add_intent_step(intent.id, COMMENT_STEP, done_at=self._now())

    def _finish_update_record(self, intent: int, bug: Any | None, proposal: BugEdit) -> None:
        """The intent ``done``; an ``update-own``'s task, if on the bug, on
        record as the own bug's."""
        link = None
        if isinstance(proposal, UpdateOwnProposal) and proposal.add_task is not None:
            assert bug is not None  # read for the task's link
            found = _tasks_on(bug, proposal.add_task.target)
            link = str(found[0].self_link) if found else None
        steps = self.store.intent(intent).steps
        commented = (
            isinstance(proposal, UpdateOwnProposal)
            and proposal.condition_comment
            and COMMENT_STEP in steps
        )
        # Reopened on Launchpad: the task is the new blockage's on record.
        reopened = (
            isinstance(proposal, UpdateOwnProposal)
            and proposal.reopen_task is not None
            and reopen_step(proposal.reopen_task) in steps
        )
        self.store.finish_update(
            intent,
            finished_at=self._now(),
            task_link=link,
            commented=commented,
            reopened=reopened,
        )

    @staticmethod
    def _commented(lp: Any, bug: Any, comment: str, since: datetime.datetime) -> bool:
        """Whether pmtriage's account posted ``comment`` on ``bug`` since
        ``since``: a comment Launchpad took before a crash kept it from the
        store is not posted twice."""
        me = str(lp.me.self_link)
        return any(
            str(m.owner_link) == me
            and aware(m.date_created) >= since
            and str(m.content).strip() == comment.strip()
            for m in entries(bug.messages)
        )

    def file_bug(
        self,
        row: str,
        proposal: FileBugProposal,
        filing: Filing,
        *,
        current_age: float | None,
    ) -> WriteDecision:
        self._check_type("file_bug", proposal, FileBugProposal)
        filing = replace(filing, key=keyed(filing.key, filing.condition))
        decision = self._decide(row, "file", filing.key, filing.condition, current_age)
        if decision is not None:
            if decision.outcome == "would-file" and decision.reason == "dry-run":
                self.dry_run_filings.append(filing)
            return decision
        if self.prompter is None:
            return self._file(row, proposal, filing)
        context = (
            f"{filing.key.source} {filing.version}: {filing.key.case} (policy row {row}), "
            f"blocked since {filing.key.blockage_start}"
        )
        response = interactive.ask_proposal(
            self.prompter,
            interactive.render_file(proposal, context=context),
            interactive.file_question(proposal),
            extracted=filing.extracted,
        )
        if response.assessment == "wrong":
            return WriteDecision(outcome="would-file", reason="declined", response=response)
        # A yes is a person's judgement of the proposal: it stands whatever
        # happens to the write (_file checks the stop file again). Passed
        # to _file so it is committed with the intent, before any write: a
        # crash or Ctrl-C during the write never loses it (backlog "Filings
        # a crash left without a case evaluation").
        decision = self._file(row, proposal, filing, answered="yes")
        if decision.outcome == "filed" and decision.bug is not None:
            self.prompter.show(interactive.filed_line(decision.bug))
        return decision.model_copy(update={"response": response})

    def _file(
        self,
        row: str,
        proposal: FileBugProposal,
        filing: Filing,
        *,
        answered: Literal["yes", "no"] | None = None,
    ) -> WriteDecision:
        package = proposal.target.removeprefix(_TARGET_PREFIX)
        try:
            lp = self._client()
            target = lp.distributions["ubuntu"].getSourcePackage(name=package)
        except WriterError:
            raise
        except Exception as exc:  # launchpadlib raises many kinds; nothing is written yet
            log.warning("cannot read %s: %s", proposal.target, exc)
            return WriteDecision(
                outcome="lookup-failed", reason=None, failed_lookup=WRITE_TARGET_LOOKUP
            )
        # Again, now that the read is done: the file may have appeared since.
        # Not between the create and its follow-ups, which are one write.
        if self.check_stop_file():
            return WriteDecision(outcome="would-file", reason="stopped")
        self.counts[(row, "file")] += 1
        intent = self.store.add_filing_intent(
            filing.run_id,
            filing.key,
            proposal=proposal,
            filed_version=filing.version,
            condition=filing.condition,
            created_at=self._now(),
            answered=answered,
        )
        try:
            self._wrote()
            bug = lp.bugs.createBug(
                target=target,
                title=proposal.title,
                description=proposal.body,
                tags=list(proposal.tags),
            )
        except Exception as exc:
            # Whether the bug exists is unknown: the pending intent with no
            # bug number blocks the key until recovery looks (slice 6).
            log.warning("filing on %s failed: %s", proposal.target, exc)
            return WriteDecision(outcome="report-only", reason="write-failed")
        if self._crash_pending:
            self._crash_pending = False
            self._crash()
        bug_id = int(bug.id)
        self.store.set_intent_bug(intent, bug_id)
        if not self._finish(intent, bug, proposal, done=[]):
            return WriteDecision(outcome="filed", reason="follow-up-failed", bug=bug_id)
        return WriteDecision(outcome="filed", reason=None, bug=bug_id)

    def _finish(
        self, intent: int, bug: Any, proposal: FileBugProposal, *, done: list[str]
    ) -> bool:
        """The follow-up writes not in ``done``, each committed as it returns,
        then the own-bug row; False if one failed."""
        lp = self._client()
        try:
            for name in subscriptions_left(proposal, done):
                person = lp.people[name]
                self._wrote()
                bug.subscribe(person=person)
                self.store.add_intent_step(intent, subscribe_step(name), done_at=self._now())
            task = _own_task(bug, proposal.target)
            assignee = assignment_left(proposal, done)
            if assignee is not None:
                self._assign(intent, bug, task, assignee)
            task_link = str(task.self_link)
            others = [
                (_package(other.target), str(self._add_task(intent, bug, other, done).self_link))
                for other in proposal.other_tasks
            ]
        except Exception as exc:
            # A failed follow-up is a failed step, not a warning: the intent
            # stays pending with its bug number, for recovery to finish.
            log.warning("bug %s: a follow-up write failed: %s", bug.id, exc)
            return False
        self.store.finish_filing(
            intent,
            task_link=task_link,
            finished_at=self._now(),
            package=_package(proposal.target),
            other_tasks=others,
        )
        return True

    def _add_task(self, intent: int, bug: Any, task: TaskProposal, done: list[str]) -> Any:
        """Add ``task`` to ``bug``, then its status and assignee, each step
        committed as it returns; return the task. Each is checked on the bug first (ticket
        03): a step Launchpad made before a crash kept it from the store is
        recorded, not made twice."""
        lp = self._client()
        if add_task_step(task) not in done:
            if not _tasks_on(bug, task.target):
                package = lp.distributions["ubuntu"].getSourcePackage(name=_package(task.target))
                self._wrote()
                bug.addTask(target=package)
            self.store.add_intent_step(intent, add_task_step(task), done_at=self._now())
        added = _own_task(bug, task.target)
        if task.status is not None and task_status_step(task) not in done:
            # Launchpad creates a task New: any other status was set since,
            # by this step before a crash or by a human, and stands.
            if str(added.status) == NEW_TASK_STATUS:
                added.status = task.status
                self._wrote()
                added.lp_save()
            self.store.add_intent_step(intent, task_status_step(task), done_at=self._now())
        if task.assignee is not None and not {
            task_assign_step(task),
            task_assign_fallback_step(task),
        } & set(done):
            self._assign(
                intent,
                bug,
                added,
                task.assignee,
                steps=(task_assign_step(task), task_assign_fallback_step(task)),
            )
        return added

    def _assign(
        self,
        intent: int,
        bug: Any,
        task: Any,
        name: str,
        steps: tuple[str, str] | None = None,
    ) -> None:
        """Assign pmtriage's task to ``name``; if Launchpad refuses (no
        right to assign), subscribe them instead (ticket 01). Checked on
        the task first (ticket 03): an assignment Launchpad made before a
        crash is recorded, not sent again, and someone a human assigned
        since is kept, ``name`` subscribed instead."""
        lp = self._client()
        person = lp.people[name]
        step = steps[0] if steps else assign_step(name)
        fallback = steps[1] if steps else assign_fallback_step(name)
        current = task.assignee
        if current is not None and _person_name(current) == name:
            self.store.add_intent_step(intent, step, done_at=self._now())
            return
        if current is not None:
            log.warning(
                "bug %s: %s is assigned already; subscribing %s instead",
                bug.id,
                _person_name(current),
                name,
            )
            self._wrote()
            bug.subscribe(person=person)
            self.store.add_intent_step(intent, fallback, done_at=self._now())
            return
        task.assignee = person
        try:
            self._wrote()
            task.lp_save()
        except Exception as exc:
            if not _refused(exc):
                raise
            log.warning(
                "bug %s: assigning %s refused (%s); subscribing instead",
                bug.id,
                name,
                _refusal(exc),
            )
            self._wrote()
            bug.subscribe(person=person)
            self.store.add_intent_step(intent, fallback, done_at=self._now())
            return
        self.store.add_intent_step(intent, step, done_at=self._now())

    def recover(self) -> Iterator[Recovery]:
        """Look at every pending intent, at run start (ticket 03): filings,
        then edits of either kind, each finished before the next is even
        looked at (an iterator, not a list built up front, backlog
        "recover()'s own interrupt window", review of e78bc2e): a Ctrl-C
        or end of input at a later intent's prompt, read or write never
        takes back an earlier one's, already recorded by the caller."""
        for intent in self.store.pending_filings():
            yield self._recover(intent)
        for intent in self.store.pending_updates():
            yield self._recover_update(intent)
        for intent in self.store.pending_closes():
            yield self._recover_close(intent)

    def _recover_close(self, intent: IntentRow) -> Recovery:
        """Finish a close from its recorded steps (ticket 03): the bug's
        state is read again first. A status Launchpad set before the crash
        is recorded, not set again; a task a person set otherwise since
        stands, with no comment."""
        proposal = intent.proposal
        number = intent.bug
        if not isinstance(proposal, CloseBugProposal) or number is None:
            raise AssertionError(f"intent {intent.id}: a close without its bug or proposal")

        def result(outcome: RecoveryOutcome, reason: str | None = None, **kw: Any) -> Recovery:
            return Recovery(
                intent_id=intent.id,
                key=intent.key,
                outcome=outcome,
                reason=reason,
                bug=number,
                matches=None,
                failed_lookup=kw.get("failed_lookup"),
                wrote=kw.get("wrote", False),
            )

        if self.mode == "dry-run":
            return result("blocked", "dry-run")
        if self.check_stop_file():
            return result("blocked", "stopped")
        left = close_steps_left(proposal, intent.steps)
        if self.prompter is not None and left:
            self.prompter.show(interactive.render_close_recovery(intent, proposal, left))
            if not interactive.confirmed(
                self.prompter, interactive.recovery_question(number, left)
            ):
                return result("blocked", "declined")
        case_tag = tags.CASE_TAG[intent.case] if intent.case in tags.CASE_TAG else None
        try:
            read = _read_for_close(
                self._client(),
                proposal,
                case_tag,
                since=intent.created_at,
                status_done=CLOSE_STATUS_STEP in intent.steps,
            )
        except LookupFailedError as exc:
            log.warning("recovery of intent %d: %s", intent.id, exc)
            return result("blocked", "bug-read-failed", failed_lookup=RECOVERY_BUG_LOOKUP)
        if read.why == "no-own-task":
            return result("blocked", read.why)
        if read.why is not None:
            # A person acted since the crash: no further write (tickets 04,
            # 05). pmtriage's status, if it was set, is on record as its
            # close, whatever the person did after; the read-back shows that.
            closed = proposal.status if read.ours else None
            self._finish_close_record(intent.id, read.tasks, proposal, status=closed)
            return result("finished", read.why)
        if self.check_stop_file():
            return result("blocked", "stopped")
        before = self._lp_writes
        failed = self._finish_close(
            intent.id, read.bug, proposal, done=intent.steps, since=intent.created_at
        )
        wrote = self._lp_writes > before
        if failed is not None:
            return result("blocked", "follow-up-failed", wrote=wrote)
        return result("finished", wrote=wrote)

    def _recover_update(self, intent: IntentRow) -> Recovery:
        """Finish an update of either kind from its recorded steps. Each step left
        is checked on the bug before it is made, so one Launchpad took before
        a crash is never made twice."""
        proposal = intent.proposal
        number = intent.bug
        if not isinstance(proposal, (UpdateOtherProposal, UpdateOwnProposal)) or number is None:
            raise AssertionError(f"intent {intent.id}: an update without its bug or proposal")

        def result(outcome: RecoveryOutcome, reason: str | None = None, **kw: Any) -> Recovery:
            return Recovery(
                intent_id=intent.id,
                key=None,
                outcome=outcome,
                reason=reason,
                bug=number,
                matches=None,
                failed_lookup=kw.get("failed_lookup"),
                wrote=kw.get("wrote", False),
            )

        if self.mode == "dry-run":
            return result("blocked", "dry-run")
        if self.check_stop_file():
            return result("blocked", "stopped")
        left = update_steps_left(proposal, intent.steps)
        if not left:
            # Every step was made and recorded: nothing to write. An
            # update-own's task goes on record, so the bug is read for its
            # link.
            if isinstance(proposal, UpdateOwnProposal) and proposal.add_task is not None:
                try:
                    bug, _ = _read_bug(self._client(), number)
                except LookupFailedError as exc:
                    log.warning("recovery of intent %d: %s", intent.id, exc)
                    return result("blocked", "bug-read-failed", failed_lookup=RECOVERY_BUG_LOOKUP)
                self._finish_update_record(intent.id, bug, proposal)
            else:
                # The comment or the reopen goes on record from the steps.
                self._finish_update_record(intent.id, None, proposal)
            return result("finished")
        # The same order as the first attempt: the person answers from the
        # record, then the bug is read, so a close while the prompt waits
        # counts.
        if self.prompter is not None:
            self.prompter.show(interactive.render_update_recovery(intent, proposal, left))
            if not interactive.confirmed(
                self.prompter, interactive.recovery_question(number, left)
            ):
                return result("blocked", "declined")
        try:
            case_tag = (
                tags.CASE_TAG[intent.case]
                if isinstance(proposal, UpdateOwnProposal) and intent.case is not None
                else None
            )
            reopened = (
                isinstance(proposal, UpdateOwnProposal)
                and proposal.reopen_task is not None
                and reopen_step(proposal.reopen_task) in intent.steps
            )
            bug, why = _read_for_update(
                self._client(),
                proposal,
                started=True,
                case_tag=case_tag,
                reopened=reopened,
                since=intent.created_at,
            )
            if why is not None:
                # What Launchpad took before the crash kept it from the
                # store goes on record first; unread, the intent waits.
                self._record_taken(intent, bug, proposal)
        except LookupFailedError as exc:
            log.warning("recovery of intent %d: %s", intent.id, exc)
            return result("blocked", "bug-read-failed", failed_lookup=RECOVERY_BUG_LOOKUP)
        if why is not None:
            # A person closed the package's task, or the MIR's, or removed
            # the case tag, since the crash: their decision stands, no
            # further edit (tickets 04, 05). A
            # task an update-own added before the crash is on record.
            self._finish_update_record(intent.id, bug, proposal)
            return result("finished", why)
        # Last, right before the writes: it may have appeared while the
        # prompt waited or during the read.
        if self.check_stop_file():
            return result("blocked", "stopped")
        before = self._lp_writes
        failed = not self._finish_update(
            intent.id, bug, proposal, done=intent.steps, since=intent.created_at
        )
        # Past the "not left" shortcut above there was something to try;
        # whether Launchpad took a new write for it is the delta (some of
        # what was "left" may already have held on Launchpad since the
        # crash, recognised and recorded, never sent again).
        wrote = self._lp_writes > before
        if failed:
            return result("blocked", "follow-up-failed", wrote=wrote)
        return result("finished", wrote=wrote)

    def _recover(self, intent: IntentRow) -> Recovery:
        """Finish a filing the store records as pending, in the same order
        as an update's recovery: find the bug (from the store, else
        Launchpad's search), ask the person from the record, then read the
        bug and check it, the stop file last, then write what is left. A
        task a person closed since the crash stands: no follow-up."""
        key = intent.key
        proposal = intent.proposal
        if key is None or not isinstance(proposal, FileBugProposal):
            raise AssertionError(f"intent {intent.id}: a filing without its key or proposal")

        def result(outcome: RecoveryOutcome, reason: str | None = None, **kw: Any) -> Recovery:
            return Recovery(
                intent_id=intent.id,
                key=key,
                outcome=outcome,
                reason=reason,
                bug=kw.get("bug", intent.bug),
                matches=kw.get("matches"),
                failed_lookup=kw.get("failed_lookup"),
                wrote=kw.get("wrote", False),
            )

        # Finishing a filing is a write: never in a dry run, and never
        # past the stop file. The key stays blocked meanwhile.
        if self.mode == "dry-run":
            return result("blocked", "dry-run")
        if self.check_stop_file():
            return result("blocked", "stopped")
        adopted = intent.bug is None
        if intent.bug is not None:
            number = intent.bug
            found: dict[str, Any] = {}
        else:
            try:
                number = self._adopt(self._client(), intent, key)
            except LookupFailedError as exc:
                log.warning("recovery of intent %d: %s", intent.id, exc)
                return result("blocked", "search-failed", failed_lookup=RECOVERY_SEARCH_LOOKUP)
            except _NoSingleMatchError as exc:
                return result("blocked", exc.reason, matches=exc.matches)
            found = {"bug": number, "matches": [number]}
        done: RecoveryOutcome = "adopted" if adopted else "finished"
        left = follow_ups_left(proposal, intent.steps)
        if self.prompter is not None and left:
            # A no is not annotated: it judges no answer and no case
            # evaluation.
            self.prompter.show(
                interactive.render_recovery(intent, proposal, number, left, adopted=adopted)
            )
            if not interactive.confirmed(
                self.prompter, interactive.recovery_question(number, left)
            ):
                return result("blocked", "declined", **found)
        try:
            bug, tasks = _read_bug(self._client(), number)
        except LookupFailedError as exc:
            log.warning("recovery of intent %d: %s", intent.id, exc)
            return result("blocked", "bug-read-failed", failed_lookup=RECOVERY_BUG_LOOKUP, **found)
        ours = _tasks_in(tasks, proposal.target)
        if len(ours) != 1:
            # Moved or removed by a person: the follow-ups need it, and no
            # write is made on a guess; listed for a person each run.
            return result("blocked", "no-own-task", **found)
        if str(ours[0].status) not in OPEN_STATUSES:
            # The bug is filed: on record as the key's own, closed by a
            # person, with no follow-up after their decision (ticket 05).
            # The other tasks added before the crash are on record too.
            others = [
                (_package(t.target), str(added[0].self_link))
                for t in proposal.other_tasks
                if (added := _tasks_in(tasks, t.target))
            ]
            self.store.finish_filing(
                intent.id,
                task_link=str(ours[0].self_link),
                finished_at=self._now(),
                package=_package(proposal.target),
                other_tasks=others,
            )
            return result(done, "task-closed", **found)
        # Last, right before the writes: it may have appeared while the
        # prompt waited or during the reads.
        if self.check_stop_file():
            return result("blocked", "stopped", **found)
        before = self._lp_writes
        failed = not self._finish(intent.id, bug, proposal, done=intent.steps)
        wrote = self._lp_writes > before
        if failed:
            return result("blocked", "follow-up-failed", wrote=wrote, **found)
        return result(done, wrote=wrote, **found)

    def _adopt(self, lp: Any, intent: IntentRow, key: OwnBugKey) -> int:
        """The bug a crash after ``createBug`` left unrecorded: the one bug
        by pmtriage's account on the source since the intent, put on record
        (the store only), so the next recovery finishes it whatever happens
        to this one. Raises ``_NoSingleMatchError`` if none, or several."""
        assert isinstance(intent.proposal, FileBugProposal)
        found = self._search(lp, _package(intent.proposal.target), intent.created_at)
        known = self.store.known_bugs()
        # Launchpad filters on the task's creation, which can follow the
        # bug's: the bug itself must be newer than the intent.
        matches = sorted(
            bug_id
            for bug_id, created, _ in found
            if bug_id not in known and created >= intent.created_at
        )
        if len(matches) != 1:
            raise _NoSingleMatchError("no-match" if not matches else "several-matches", matches)
        [bug_id] = matches
        self.store.set_intent_bug(intent.id, bug_id)
        return bug_id

    @staticmethod
    def _search(
        lp: Any, package: str, since: datetime.datetime
    ) -> list[tuple[int, datetime.datetime, Any]]:
        """Bugs on ``package``, where the bug was created, reported by
        pmtriage's account since ``since``,
        whatever their status: ``(number, creation, bug)``. Each bug's
        fields are read inside the retried read, since launchpadlib fetches
        a linked bug only when it is first used."""

        def read() -> list[tuple[int, datetime.datetime, Any]]:
            target = lp.distributions["ubuntu"].getSourcePackage(name=package)
            tasks = target.searchTasks(
                bug_reporter=lp.me,
                created_since=since,
                status=ALL_STATUSES,
                omit_duplicates=False,
            )
            found = []
            for t in entries(tasks):
                bug = t.bug
                found.append((int(bug.id), aware(bug.date_created), bug))
            return found

        return retrying_read(read, what=f"bugs pmtriage reported on {package}")
