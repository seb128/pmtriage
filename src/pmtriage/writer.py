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
from collections import Counter
from dataclasses import dataclass
from typing import Any, Callable, Literal

from pydantic import BaseModel

from .lp_read import OPEN_STATUSES, SERVICE_ROOT, TIMEOUT_S
from .model import Model, RunMode, WriteKind, WriteOutcome
from .policy import Policy
from .proposals import CloseBugProposal, FileBugProposal, UpdateOtherProposal, UpdateOwnProposal
from .store import OwnBugKey, Store
from .teams import TeamMapping

log = logging.getLogger(__name__)

#: In the state directory; while it exists every write is held back.
STOP_FILE = "STOP-WRITES"

#: The name a failed team-mapping read is counted under.
TEAM_MAPPING_LOOKUP = "team-mapping"

#: The name a failed read of the filing target is counted under.
WRITE_TARGET_LOOKUP = "write-target"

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


class WriteDecision(Model):
    outcome: DecisionOutcome
    reason: str | None
    failed_lookup: str | None = None
    #: The bug filed, or the own bug covering the key.
    bug: int | None = None


def _utcnow() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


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
    ) -> None:
        if mode == "interactive":
            raise WriterNotBuiltError("--interactive is not built yet")
        self.mode = mode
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
        it before reading anything. Unattended writing waits for recovery at
        run start (slice 6): without it, a crash between the create and the
        commit of its bug number could file the same bug twice."""
        if mode == "interactive":
            raise WriterNotBuiltError("--interactive is not built yet")
        automatic = policy.automatic_rules()
        if mode == "unattended" and automatic:
            names = ", ".join(f"{row} {kind}" for row, kind in automatic)
            raise WriterNotBuiltError(
                f"unattended writes are not enabled yet (recovery at run start comes "
                f"first): automatic rows ({names})"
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
        own = self.store.open_own_bug(key)
        if own is not None:
            return WriteDecision(outcome="covered", reason="own-bug", bug=own.bug)
        row = self.policy.cases[row_name]
        rule = row.rule(kind)
        assert rule is not None  # checked by precheck
        if current_age is None or current_age < row.wait_days:
            return WriteDecision(outcome="report-only", reason="waiting")
        if self.check_stop_file():
            return WriteDecision(outcome="would-file", reason="stopped")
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
        return self._file(row, proposal, filing)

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
        bug_id = int(bug.id)
        self.store.set_intent_bug(intent, bug_id)
        try:
            for name in proposal.subscribers:
                bug.subscribe(person=lp.people[name])
                self.store.add_intent_step(intent, f"subscribe:{name}", done_at=self._now())
            task_link = str(bug.bug_tasks[0].self_link)
        except Exception as exc:
            # A failed follow-up is a failed step, not a warning: the intent
            # stays pending with its bug number, for recovery to finish.
            log.warning("bug %d: a follow-up write failed: %s", bug_id, exc)
            return WriteDecision(outcome="filed", reason="follow-up-failed", bug=bug_id)
        self.store.finish_filing(intent, task_link=task_link, finished_at=self._now())
        return WriteDecision(outcome="filed", reason=None, bug=bug_id)
