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
from collections import Counter
from dataclasses import dataclass
from typing import Any, Callable, Literal, NoReturn

from pydantic import BaseModel

from . import interactive
from .annotations import ProposalResponse
from .lp_read import (
    OPEN_STATUSES,
    SERVICE_ROOT,
    TIMEOUT_S,
    LookupFailedError,
    aware,
    entries,
    retrying_read,
)
from .model import Model, RunMode, WriteKind, WriteOutcome
from .policy import Policy
from .proposals import CloseBugProposal, FileBugProposal, UpdateOtherProposal, UpdateOwnProposal
from .store import IntentRow, OwnBugKey, Store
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

_TARGET_PREFIX = "ubuntu/+source/"

DecisionOutcome = Literal[WriteOutcome, "report-only", "lookup-failed", "covered"]


class WriterNotBuiltError(RuntimeError):
    """The requested run mode has no writer yet."""


class WriteRefusedError(RuntimeError):
    """A write the writer never makes, whatever the policy says (ticket 05)."""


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


class WriteDecision(Model):
    outcome: DecisionOutcome
    reason: str | None
    failed_lookup: str | None = None
    #: The bug filed, or the own bug covering the key.
    bug: int | None = None
    #: In an interactive run, the person's answer to the proposal.
    response: ProposalResponse | None = None


def _own_task(bug: Any, target: str) -> Any:
    """The bug's task on ``target`` (``ubuntu/+source/<pkg>``): the task
    pmtriage filed on, wherever a human added others."""
    marker = f"/{target}/+bug/"
    tasks = entries(bug.bug_tasks)
    found = [t for t in tasks if marker in str(t.self_link)]
    if len(found) != 1:
        links = [str(t.self_link) for t in tasks]
        raise LookupFailedError(f"bug {bug.id}: no single task on {target} in {links}")
    return found[0]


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


def subscriptions_left(proposal: FileBugProposal, done: list[str]) -> list[str]:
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


def follow_ups_left(proposal: FileBugProposal, done: list[str]) -> list[str]:
    """The follow-up writes not in ``done``, as a person reads them."""
    left = [f"subscribe ~{name}" for name in subscriptions_left(proposal, done)]
    assignee = assignment_left(proposal, done)
    if assignee is not None:
        left.append(f"assign ~{assignee} {ASSIGN_FALLBACK}")
    return left


#: HTTP statuses Launchpad answers a write the account may not make with.
_REFUSED = (401, 403)


def _refused(exc: Exception) -> bool:
    return getattr(getattr(exc, "response", None), "status", None) in _REFUSED


RecoveryOutcome = Literal["adopted", "finished", "blocked"]


@dataclass(frozen=True)
class Recovery:
    """What recovery did with one pending filing intent (ticket 03).

    ``adopted``: the one matching bug is now the intent's, follow-ups done;
    ``finished``: the intent had its bug number, its follow-ups are done;
    ``blocked``: the key stays blocked, ``reason`` says why.
    """

    intent_id: int
    key: OwnBugKey
    outcome: RecoveryOutcome
    reason: str | None
    bug: int | None
    #: The bugs the search found; None when no search was made.
    matches: list[int] | None
    #: The read that failed, counted on the run.
    failed_lookup: str | None = None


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
        #: The stop file was seen at least once this run.
        self.writes_stopped = False
        path = credentials or default_credentials_path()
        self._connect = connect or (lambda: authenticated_client(path))
        self._lp: Any = None
        self._now = now

    @property
    def failed_lookups(self) -> list[str]:
        """Run-level reads the writer was built without (the team mapping)."""
        return [TEAM_MAPPING_LOOKUP] if self.team_mapping is None else []

    @staticmethod
    def check_mode(mode: RunMode, policy: Policy) -> None:
        """Refuse a run mode this build must not run; cheap, so the run calls
        it before reading anything. Unattended runs may file (recovery at
        run start keeps a crash from filing twice); an automatic row of a
        write kind with no writer yet (close, update-own, update-other)
        stops the run rather than being silently ignored. An interactive
        run never writes such a kind: no case proposes one yet."""
        unbuilt = [(row, kind) for row, kind in policy.automatic_rules() if kind != "file"]
        if mode == "unattended" and unbuilt:
            names = ", ".join(f"{row} {kind}" for row, kind in unbuilt)
            raise WriterNotBuiltError(
                f"unattended writes of these kinds are not built yet: automatic rows ({names})"
            )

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

    def key_hold(self, key: OwnBugKey) -> WriteDecision | None:
        """What pmtriage's own record says about filing for ``key``: a
        pending filing intent blocks it (ticket 03), an own bug holds it,
        and one a human closed suppresses refiling (ticket 04)."""
        intent = self.store.pending_filing(key)
        if intent is not None:
            return WriteDecision(outcome="report-only", reason="intent-pending", bug=intent.bug)
        own = self.store.open_own_bug(key)
        if own is None:
            return None
        # A closed status pmtriage did not set is a human close: no
        # refiling for the key (a new blockage start is a new key). From
        # the latest read that succeeded, so a failed read changes nothing.
        seen = self.store.last_read(own.id)
        if seen is not None and seen.task_status is not None:
            if seen.task_status not in OPEN_STATUSES:
                return WriteDecision(outcome="report-only", reason="human-closed", bug=own.bug)
        return WriteDecision(outcome="covered", reason="own-bug", bug=own.bug)

    def _decide(
        self,
        row_name: str,
        kind: WriteKind,
        key: OwnBugKey,
        current_age: float | None,
    ) -> WriteDecision | None:
        """The decision, or None when the write is to be made now."""
        # The pipeline asks precheck before its bug lookups, and the own-bug
        # record before "is it already reported"; asked again here so that
        # the writer enforces the whole policy on its own.
        held = self.precheck(row_name, kind, key.source)
        if held is not None:
            return held
        held = self.key_hold(key)
        if held is not None:
            return held
        row = self.policy.cases[row_name]
        rule = row.rule(kind)
        assert rule is not None  # checked by precheck
        if current_age is None or current_age < row.wait_days:
            return WriteDecision(outcome="report-only", reason="waiting")
        if self.check_stop_file():
            return WriteDecision(outcome="would-file", reason="stopped")
        # A person decides each write: neither the row's mode nor its cap
        # applies (ticket 05).
        if self.mode == "interactive":
            return None
        # Dry-run would-files count too, so a dry run shows where the cap
        # would bite once the row is automatic.
        if self.counts[(row_name, kind)] >= rule.cap:
            return WriteDecision(outcome="would-file", reason="cap-exceeded")
        if self.mode == "dry-run" or rule.mode == "dry-run":
            self.counts[(row_name, kind)] += 1
            return WriteDecision(outcome="would-file", reason="dry-run")
        # A real write counts once it is attempted (``_file``): a read that
        # fails before it uses up nothing.
        return None

    def _client(self) -> Any:
        """The authenticated client, created on the first real write."""
        if self._lp is None:
            self._lp = self._connect()
        return self._lp

    @staticmethod
    def _check_type(method: str, proposal: object, cls: type[Model]) -> None:
        if not isinstance(proposal, cls):
            raise TypeError(f"{method} takes a {cls.__name__}, not {type(proposal).__name__}")

    def _check_own(self, kind: WriteKind, bug: int) -> None:
        own = self.store.own_bug(bug)
        if own is None:
            raise WriteRefusedError(f"{kind} on bug {bug}: not an own bug")

    def close_bug(self, row: str, proposal: CloseBugProposal) -> WriteDecision:
        self._check_type("close_bug", proposal, CloseBugProposal)
        self._check_own("close", proposal.bug)
        raise WriterNotBuiltError("close is not built yet")

    def update_own(self, row: str, proposal: UpdateOwnProposal) -> WriteDecision:
        self._check_type("update_own", proposal, UpdateOwnProposal)
        self._check_own("update-own", proposal.bug)
        raise WriterNotBuiltError("update-own is not built yet")

    def update_other(self, row: str, proposal: UpdateOtherProposal) -> WriteDecision:
        self._check_type("update_other", proposal, UpdateOtherProposal)
        if proposal.status is not None and proposal.status not in OPEN_STATUSES:
            raise WriteRefusedError(
                f"update-other on bug {proposal.bug}: never closes (status {proposal.status!r})"
            )
        raise WriterNotBuiltError("update-other is not built yet")

    def file_bug(
        self,
        row: str,
        proposal: FileBugProposal,
        filing: Filing,
        *,
        current_age: float | None,
    ) -> WriteDecision:
        self._check_type("file_bug", proposal, FileBugProposal)
        decision = self._decide(row, "file", filing.key, current_age)
        if decision is not None:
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
        # happens to the write (_file checks the stop file again).
        decision = self._file(row, proposal, filing)
        if decision.outcome == "filed" and decision.bug is not None:
            self.prompter.show(interactive.filed_line(decision.bug))
        return decision.model_copy(update={"response": response})

    def _file(self, row: str, proposal: FileBugProposal, filing: Filing) -> WriteDecision:
        lp = self._client()
        package = proposal.target.removeprefix(_TARGET_PREFIX)
        try:
            target = lp.distributions["ubuntu"].getSourcePackage(name=package)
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
        )
        try:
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
                bug.subscribe(person=lp.people[name])
                self.store.add_intent_step(intent, subscribe_step(name), done_at=self._now())
            task = _own_task(bug, proposal.target)
            assignee = assignment_left(proposal, done)
            if assignee is not None:
                self._assign(intent, bug, task, assignee)
            task_link = str(task.self_link)
        except Exception as exc:
            # A failed follow-up is a failed step, not a warning: the intent
            # stays pending with its bug number, for recovery to finish.
            log.warning("bug %s: a follow-up write failed: %s", bug.id, exc)
            return False
        self.store.finish_filing(intent, task_link=task_link, finished_at=self._now())
        return True

    def _assign(self, intent: int, bug: Any, task: Any, name: str) -> None:
        """Assign pmtriage's task to ``name``; if Launchpad refuses (no
        right to assign), subscribe them instead (ticket 01)."""
        lp = self._client()
        person = lp.people[name]
        task.assignee = person
        try:
            task.lp_save()
        except Exception as exc:
            if not _refused(exc):
                raise
            log.warning(
                "bug %s: assigning %s refused (%s); subscribing instead", bug.id, name, exc
            )
            bug.subscribe(person=person)
            self.store.add_intent_step(intent, assign_fallback_step(name), done_at=self._now())
            return
        self.store.add_intent_step(intent, assign_step(name), done_at=self._now())

    def recover(self) -> list[Recovery]:
        """Look at every pending filing intent, at run start (ticket 03)."""
        return [self._recover(intent) for intent in self.store.pending_filings()]

    def _recover(self, intent: IntentRow) -> Recovery:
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
            )

        # Finishing a filing is a write: never in a dry run, and never
        # past the stop file. The key stays blocked meanwhile.
        if self.mode == "dry-run":
            return result("blocked", "dry-run")
        if self.check_stop_file():
            return result("blocked", "stopped")
        lp = self._client()
        if intent.bug is not None:
            number = intent.bug
            try:
                bug = retrying_read(lambda: lp.bugs[number], what=f"bug {number}")
            except LookupFailedError as exc:
                log.warning("recovery of intent %d: %s", intent.id, exc)
                return result("blocked", "bug-read-failed", failed_lookup=RECOVERY_BUG_LOOKUP)
            held = self._held_before_finish(intent, number, adopted=False)
            if held is not None:
                return result("blocked", held)
            if not self._finish(intent.id, bug, proposal, done=intent.steps):
                return result("blocked", "follow-up-failed")
            return result("finished")
        try:
            found = self._search(lp, key, intent.created_at)
        except LookupFailedError as exc:
            log.warning("recovery of intent %d: %s", intent.id, exc)
            return result("blocked", "search-failed", failed_lookup=RECOVERY_SEARCH_LOOKUP)
        known = self.store.known_bugs()
        # Launchpad filters on the task's creation, which can follow the
        # bug's: the bug itself must be newer than the intent.
        matches = {
            bug_id: bug
            for bug_id, created, bug in found
            if bug_id not in known and created >= intent.created_at
        }
        if len(matches) != 1:
            reason = "no-match" if not matches else "several-matches"
            return result("blocked", reason, matches=sorted(matches))
        [(bug_id, bug)] = matches.items()
        # The match goes on record (the store only) even if the stop file
        # holds the follow-ups back: the next recovery finishes it.
        self.store.set_intent_bug(intent.id, bug_id)
        held = self._held_before_finish(intent, bug_id, adopted=True)
        if held is not None:
            return result("blocked", held, bug=bug_id, matches=[bug_id])
        if not self._finish(intent.id, bug, proposal, done=intent.steps):
            return result("blocked", "follow-up-failed", bug=bug_id, matches=[bug_id])
        return result("adopted", bug=bug_id, matches=[bug_id])

    def _held_before_finish(self, intent: IntentRow, bug: int, *, adopted: bool) -> str | None:
        """Why recovery must not finish the filing now, or None.

        The stop file, checked again now that the reads are done; then, in
        an interactive run with a follow-up left to write, the ``[y/N]``
        prompt, and the stop file once more, since it may have appeared
        while the prompt waited. A no is not annotated: it judges no
        answer and no case evaluation."""
        if self.check_stop_file():
            return "stopped"
        proposal = intent.proposal
        assert isinstance(proposal, FileBugProposal)
        left = follow_ups_left(proposal, intent.steps)
        if self.prompter is None or not left:
            return None
        self.prompter.show(
            interactive.render_recovery(intent, proposal, bug, left, adopted=adopted)
        )
        if not interactive.confirmed(self.prompter, interactive.recovery_question(bug, left)):
            return "declined"
        if self.check_stop_file():
            return "stopped"
        return None

    @staticmethod
    def _search(
        lp: Any, key: OwnBugKey, since: datetime.datetime
    ) -> list[tuple[int, datetime.datetime, Any]]:
        """Bugs on the source reported by pmtriage's account since ``since``,
        whatever their status: ``(number, creation, bug)``. Each bug's
        fields are read inside the retried read, since launchpadlib fetches
        a linked bug only when it is first used."""

        def read() -> list[tuple[int, datetime.datetime, Any]]:
            target = lp.distributions["ubuntu"].getSourcePackage(name=key.source)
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

        return retrying_read(read, what=f"bugs pmtriage reported on {key.source}")
