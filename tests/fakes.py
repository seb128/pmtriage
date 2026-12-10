"""Hand-written fakes for the Launchpad reader."""

import datetime

from pmtriage.facts import PackageFacts
from pmtriage.lp_read import (
    BinaryPublication,
    Bug,
    BugHit,
    BugTask,
    LookupFailedError,
    SourcePublication,
)

UTC = datetime.timezone.utc


def package_facts(source="eclib", **fields):
    """PackageFacts with empty excuse facts: a test names only the fields it
    is about, so a new field is added here, not at every test."""
    defaults = {
        "old_version": "1",
        "new_version": "2",
        "reasons": [],
        "current_age": None,
        "old_binaries_left": [],
        "old_binaries": {},
        "linked_bugs": [],
        "missing_builds": [],
        "missing_build_on": [],
    }
    return PackageFacts(source=source, **{**defaults, **fields})


def pub(arch, source, version, binary_version=None, pocket="Proposed"):
    return BinaryPublication(
        architecture=arch,
        pocket=pocket,
        source=source,
        source_version=version,
        binary_version=binary_version or version,
    )


def spub(version, created, ended=None, status=None, series="tenacious", **fields):
    return SourcePublication(
        series=series,
        version=version,
        status=status or ("Published" if ended is None else "Superseded"),
        created=created,
        ended=ended,
        **fields,
    )


def make_bug(
    bug_id,
    source="eclib",
    *,
    title="a bug",
    description="",
    tags=(),
    created=datetime.datetime(2026, 1, 1, tzinfo=UTC),
    status="New",
    series_tasks=(),
):
    tasks = [BugTask(target=f"{source} (Ubuntu)", package=source, series=None, status=status)]
    tasks += [
        BugTask(
            target=f"{source} (Ubuntu {s.capitalize()})", package=source, series=s, status=status
        )
        for s in series_tasks
    ]
    return Bug(
        id=bug_id,
        title=title,
        description=description,
        tags=list(tags),
        created=created,
        tasks=tasks,
    )


OPEN = {"New", "Incomplete", "Opinion", "Confirmed", "Triaged", "In Progress", "Fix Committed"}


class FakeReader:
    """Answers from dicts: binary publications ``{binary: [...]}``, source
    publications ``{source: [...]}``, build records ``{(source, version):
    [...]}`` in the reader's order (newest series first), and bugs, searched
    by any open task's package. Any lookup whose name is in ``failing``
    raises ``LookupFailedError``: a binary name, ``"source:<src>"``,
    ``"builds:<src>/<version>"``, ``"dsc:<src>/<version>"``, ``"revdeps:<src>"``,
    ``"bug:<id>"``, ``"log:<url>"``, ``"release:<src>"``,
    ``"upload:<src>/<version>"``, ``"component:<src>"``,
    ``"search:<src>"`` for every search, ``"debian:<src>"`` (madison), or ``"tags:<tag>"``,
    ``"text:<phrase>"`` and ``"recent"`` for one kind of search."""

    def __init__(
        self,
        publications=None,
        failing=(),
        series="tenacious",
        sources=None,
        bugs=(),
        builds=None,
        architecture_fields=None,
        reverse_dependencies=None,
        logs=None,
        uploads=None,
        archive=None,
        components=None,
        architectures=("amd64", "arm64", "armhf", "i386", "ppc64el", "riscv64", "s390x"),
        debian=None,
        release=None,
    ):
        #: Release-pocket source publications, ``{source: [...]}``.
        self.release = release or {}
        #: Debian statuses by source; any other is in testing.
        self.debian = debian or {}
        #: The devel series' architectures.
        self.architectures = list(architectures)
        #: Source components by pocket, ``{source: {"Release": "main"}}``.
        self.components = components or {}
        #: The archive indexes; by default, empty on every architecture.
        self.archive = archive or FakeArchive()
        #: Upload facts by (source, version); any other is an auto-sync.
        self.uploads = uploads or {}
        #: Build logs by URL; any other log failed at the ``build`` stage.
        self.logs = logs or {}
        self.publications = publications or {}
        self.reverse = reverse_dependencies or {}
        self.architecture_fields = architecture_fields or {}
        self.builds = builds or {}
        #: The real reader's request count; a fake sends none.
        self.http_requests = 0
        self.sources = sources or {}
        self.bugs = {b.id: b for b in bugs}
        self.failing = set(failing)
        self.series = series
        self.released = {
            "tenacious": None,
            # As Launchpad gave them on 2026-11-18.
            "stonking": datetime.datetime(2026, 10, 15, 13, 6, 23, tzinfo=UTC),
            "resolute": datetime.datetime(2026, 4, 23, 17, 22, 28, tzinfo=UTC),
            "questing": datetime.datetime(2025, 10, 9, 10, 24, 29, tzinfo=UTC),
        }
        self.calls = []

    def _fail(self, name):
        if name in self.failing:
            raise LookupFailedError(f"timeout reading {name}")

    def devel_series(self):
        return self.series

    def proposed_binary_publications(self, series, binary):
        self.calls.append((series, binary))
        self._fail(binary)
        return [p for p in self.publications.get(binary, []) if p.pocket == "Proposed"]

    def series_binary_publications(self, series, binary):
        self.calls.append(("series-binaries", series, binary))
        self._fail(binary)
        return list(self.publications.get(binary, []))

    def source_components(self, series, source):
        self.calls.append(("components", series, source))
        self._fail(f"component:{source}")
        return dict(self.components.get(source, {}))

    def proposed_source_publications(self, source):
        self.calls.append(("source", source))
        self._fail(f"source:{source}")
        return list(self.sources.get(source, []))

    def release_source_publications(self, source):
        self.calls.append(("release", source))
        self._fail(f"release:{source}")
        return list(self.release.get(source, []))

    def source_builds(self, source, version, architectures=None):
        self.calls.append(("builds", source, version, architectures))
        self._fail(f"builds:{source}/{version}")
        return list(self.builds.get((source, version), []))

    def architecture_field(self, source, version):
        self.calls.append(("dsc", source, version))
        self._fail(f"dsc:{source}/{version}")
        # "any" unless a test says otherwise: nothing was narrowed.
        return self.architecture_fields.get((source, version), "any")

    def build_log(self, url):
        self.calls.append(("log", url))
        self._fail(f"log:{url}")
        return self.logs.get(url, b"Fail-Stage: build\n")

    def upload(self, source, version):
        from pmtriage.lp_read import Upload

        self.calls.append(("upload", source, version))
        self._fail(f"upload:{source}/{version}")
        return self.uploads.get(
            (source, version), Upload(kind="auto-sync", author=None, sponsor=None)
        )

    def reverse_dependencies(self, source, series, *, architecture=None, build=False):
        """``{(source, architecture or "build"): ReverseDependencies}``; any
        other query has none."""
        from pmtriage.revdeps import ReverseDependencies

        self.calls.append(("revdeps", source, "build" if build else architecture))
        self._fail(f"revdeps:{source}")
        key = (source, "build" if build else architecture)
        command = (
            f"reverse-depends -r {series} "
            + ("-b" if build else f"-a {architecture}")
            + f" src:{source}"
        )
        return self.reverse.get(
            key,
            ReverseDependencies(
                command=command, output="No reverse dependencies found", hard=[], soft=[]
            ),
        )

    def debian_statuses(self, sources):
        from pmtriage.debian import MADISON_LOOKUP, DebianRead, DebianStatus

        self.calls.append(("debian", tuple(sources)))
        found = {}
        for source in sources:
            if f"debian:{source}" in self.failing:
                found[source] = DebianStatus(status="unknown", failed_lookup=MADISON_LOOKUP)
            else:
                found[source] = self.debian.get(source, DebianStatus(status="in-testing"))
        # As one batched request: failed once if any source of it failed.
        failed = [MADISON_LOOKUP] if any(s.failed_lookup for s in found.values()) else []
        return DebianRead(statuses=found, failed_lookups=failed)

    def archive_index(self, architecture):
        return self.archive.index(architecture)

    def failed_archive_indexes(self):
        return self.archive.failed()

    def source_index(self):
        return self.archive.sources()

    def series_architectures(self):
        self._fail("architectures")
        return list(self.architectures)

    def series_release_dates(self):
        self._fail("series")
        return dict(self.released)

    def bug(self, bug_id):
        self.calls.append(("bug", bug_id))
        self._fail(f"bug:{bug_id}")
        if bug_id not in self.bugs:
            raise LookupFailedError(f"no bug {bug_id}")
        return self.bugs[bug_id]

    def search_bugs(
        self,
        source,
        *,
        tags=None,
        search_text=None,
        created_since=None,
        limit=None,
        statuses=None,
    ):
        self.calls.append(("search", source, tuple(tags or ()), search_text, created_since))
        wanted = set(statuses) if statuses else OPEN
        self._fail(f"search:{source}")
        for tag in tags or ():
            self._fail(f"tags:{tag}")
        if search_text is not None:
            self._fail(f"text:{search_text}")
        if created_since is not None:
            self._fail("recent")
        found = []
        for b in self.bugs.values():
            # As Launchpad's task search: an open task on the package.
            if not any(
                t.package == source and t.series is None and t.status in wanted for t in b.tasks
            ):
                continue
            if tags and not set(tags) <= set(b.tags):
                continue
            if search_text and search_text.lower() not in (b.title + b.description).lower():
                continue
            if created_since and b.created < created_since:
                continue
            found.append(BugHit(id=b.id, title=b.title, created=b.created))
        found.sort(key=lambda h: h.created, reverse=True)
        return found if limit is None else found[:limit]


ARCHES_BRIAL = ["amd64", "amd64v3", "arm64", "riscv64"]
ARCHES_ECLIB = ["amd64", "amd64v3", "arm64", "ppc64el", "riscv64", "s390x"]


def _t(*args):
    return datetime.datetime(*args, tzinfo=UTC)


#: -proposed publications as Launchpad gave them on 2026-11-18 (trimmed):
#: eclib has been blocked since 20250627-1 reached resolute-proposed, through
#: two series openings; brial is a new package.
ECLIB_START = _t(2025, 10, 27, 18, 32, 17)
BRIAL_START = _t(2025, 10, 9, 15, 5)
ECLIB_PUBS = [
    spub("20260707-4", _t(2026, 11, 2, 11, 12, 3)),
    spub("20260707-3", _t(2026, 10, 15, 14, 40, 17), _t(2026, 11, 2, 11, 43)),
    spub("20260707-3", _t(2026, 9, 30, 22, 5), _t(2026, 10, 19, 18, 43), "Deleted", "stonking"),
    spub("20260707-2", _t(2026, 8, 3, 23, 10), _t(2026, 9, 30, 22, 54), series="stonking"),
    spub("20250627-1", _t(2026, 4, 24, 8, 45), _t(2026, 8, 3, 23, 22), series="stonking"),
    spub("20250627-1", ECLIB_START, _t(2026, 4, 28, 7, 56), "Deleted", "resolute"),
    spub("20250122-2", _t(2025, 5, 1, 15, 47), _t(2025, 5, 3, 14, 44), "Deleted", "questing"),
]
BRIAL_PUBS = [
    spub("1.2.15-1", _t(2026, 11, 7, 21, 37, 57)),
    spub("1.2.12-2", _t(2026, 10, 15, 14, 40, 17), _t(2026, 11, 7, 22, 3)),
    spub("1.2.12-2", _t(2026, 5, 24, 17, 31), _t(2026, 10, 19, 20, 11), "Deleted", "stonking"),
    spub("1.2.12-1.1build1", _t(2026, 4, 24, 8, 45), _t(2026, 5, 24, 17, 45), series="stonking"),
    spub("1.2.12-1.1build1", BRIAL_START, _t(2026, 4, 28, 7, 56), "Deleted", "resolute"),
]


def live_like_reader(bugs=(), pace=None):
    """What Launchpad returned for the fixture's two cruft sources on 2026-11-17.
    ``pace`` is the real reader's, which a fake never reports to."""
    return FakeReader(
        {
            "python3-brial": [pub(a, "brial", "1.2.12-2") for a in ARCHES_BRIAL],
            "libec14": [pub(a, "eclib", "20250627-1") for a in ARCHES_ECLIB],
        },
        sources={"eclib": list(ECLIB_PUBS), "brial": list(BRIAL_PUBS)},
        bugs=bugs,
    )


class RecordingWriter:
    """Wraps a real writer and records every ``file_bug`` call with the
    decision it returned, so a test can see what the pipeline asked for."""

    def __init__(self, inner):
        self.inner = inner
        self.calls = []

    def __getattr__(self, name):
        # Everything but file_bug is the real writer's, so the fake follows
        # the writer's surface as it grows.
        return getattr(self.inner, name)

    def file_bug(self, row, proposal, filing, **kwargs):
        decision = self._decide(row, proposal, filing, **kwargs)
        self.calls.append((row, proposal.target, decision.outcome))
        return decision

    def _decide(self, row, proposal, filing, **kwargs):
        return self.inner.file_bug(row, proposal, filing, **kwargs)


class FilingWriter(RecordingWriter):
    """Answers ``filed`` to every call, as a real write would, and records it
    like ``RecordingWriter``; writes nothing."""

    def precheck(self, row, kind, source):
        return None

    def _decide(self, row, proposal, filing, **kwargs):
        from pmtriage.writer import WriteDecision

        return WriteDecision(outcome="filed", reason=None)


def keep_log(data):
    """A ``save_log`` that keeps nothing: the log's name in the store."""
    import hashlib

    return hashlib.sha256(data).hexdigest()


def no_client():
    """A writer's ``connect`` for tests that must never write."""
    raise AssertionError("the authenticated client was constructed")


class Crash(BaseException):
    """Stands for the process dying: nothing in pmtriage catches it."""


class LaunchpadWriteError(Exception):
    """What a failing Launchpad call raises in the fake."""


class RefusedError(Exception):
    """What Launchpad raises for a write the account has no right to make:
    an HTTP 401, as lazr.restfulclient's ``Unauthorized``: its text holds
    the response headers, Launchpad's message is the body (``content``)."""

    MESSAGE = (
        "User does not have permission to assign others: only project owners, "
        "bug supervisors, drivers and release managers can assign others."
    )

    def __init__(self):
        self.content = self.MESSAGE.encode()
        super().__init__(
            "HTTP Error 401: Unauthorized\nResponse headers:\n---\n"
            "content-length: 115\nx-powered-by: Zope\n---\n"
            f"Response body:\n---\n{self.content!r}\n---\n"
        )
        self.response = type("Response", (), {"status": 401, "reason": "Unauthorized"})()


class _FakeTask:
    """One task of a bug, with its own status and assignee; ``lp_save``
    sends what changed (``status``, ``assign``) as Launchpad does."""

    def __init__(self, bug_id, target, bug=None):
        self.target_name = str(target)
        self.self_link = f"https://api.launchpad.net/devel/{target}/+bug/{bug_id}"
        self._bug = bug
        self._assignee = None
        self._assignee_set = False
        self.status = "New"
        self._saved = (None, "New")
        #: When Launchpad last closed the task, as its ``date_closed``.
        self.date_closed = None

    def hold(self, status, *, closed_at=None):
        """``status`` as Launchpad holds it, set by someone else: a later
        change of it is a real status write. A closed status is dated
        ``closed_at``, by default a day before the fake's now: before any
        intent of the test."""
        self.status = status
        self._saved = (self._saved[0], status)
        if status not in OPEN:
            self.date_closed = closed_at or self._bug._lp.now - datetime.timedelta(days=1)

    @property
    def assignee(self):
        return self._assignee

    @assignee.setter
    def assignee(self, value):
        # As launchpadlib: setting an attribute marks it for the next save,
        # whether or not the value changed.
        self._assignee = value
        self._assignee_set = True

    def lp_save(self):
        lp = self._bug._lp
        assignee, status = self._saved
        assigned = self._assignee_set
        try:
            if self.status != status:
                lp._call("status", (self.target_name, self.status))
            if assigned:
                lp._call("assign", self.assignee)
        except Exception:
            # Nothing was saved: the task reads back as before.
            self._assignee, self.status = self._saved
            self._assignee_set = False
            raise
        self._assignee_set = False
        if self.status != status and self.status not in OPEN:
            self.date_closed = lp.now
        self._saved = (self.assignee, self.status)
        lp._after("status" if self.status != status else "assign")


def task_link(bug_id, target):
    """A bug task's API link, as Launchpad gives it."""
    return _FakeTask(bug_id, target).self_link


class _FakeTarget:
    """``ubuntu/+source/<name>``: what ``getSourcePackage`` returns."""

    def __init__(self, lp, name):
        self._lp = lp
        self.name = name

    def __str__(self):
        return f"ubuntu/+source/{self.name}"

    def searchTasks(self, *, bug_reporter, created_since, status, omit_duplicates):
        """Launchpad's filters: reporter, the task's creation, the statuses."""
        lp = self._lp
        lp._call("searchTasks", self.name)
        assert omit_duplicates is False
        return [
            _FakeSearchTask(b)
            for b in lp.all_bugs
            if str(b._target) == str(self)
            and b.owner == bug_reporter
            and b.task_created >= created_since
            and b.status in status
        ]


class _FakeSearchTask:
    def __init__(self, bug):
        self._bug = bug
        self.date_created = bug.task_created
        self.bug_link = f"https://api.launchpad.net/devel/bugs/{bug.id}"

    @property
    def bug(self):
        return _LazyBug(self._bug)


class _LazyBug:
    """launchpadlib's entry behind a link: fetched on the first attribute
    read (as ``search-bug``), which can fail like any read."""

    def __init__(self, bug):
        self._bug = bug
        self._fetched = False

    def __getattr__(self, name):
        if not self._fetched:
            self._bug._lp._call("search-bug", self._bug.id)
            self._fetched = True
        return getattr(self._bug, name)


class _FakeMessage:
    def __init__(self, owner, created, content):
        self.owner_link = getattr(owner, "self_link", f"https://api.launchpad.net/devel/{owner}")
        self.date_created = created
        self.content = content


class FakeWriteBug:
    def __init__(self, lp, bug_id, target, title, description, tags, *, created, owner):
        self._lp = lp
        self.id = bug_id
        self.title = title
        self.description = description
        #: The tags as last saved, and as set before a save (Launchpad's).
        self.saved_tags = list(tags)
        self.tags = list(tags)
        self._target = target
        self.subscribers = []
        self.date_created = created
        #: Launchpad filters on the task's creation, which can follow the bug's.
        self.task_created = created
        self.owner = owner
        #: Tasks a human added, as targets, listed before and after pmtriage's own.
        self.tasks_before = []
        self.tasks_after = []
        #: Tasks added through ``addTask``, in order, as targets.
        self.added = []
        self._tasks = {}
        #: The comments, the description first, as Launchpad lists them.
        self.messages = [_FakeMessage(owner, created, description)]

    def task(self, target):
        """The task on ``target`` (``ubuntu/+source/<pkg>``), kept across reads."""
        target = str(target)
        if target not in self._tasks:
            self._tasks[target] = _FakeTask(self.id, target, self)
        return self._tasks[target]

    @property
    def assignee(self):
        """The assignee of the task on the bug's own target."""
        return self.task(self._target).assignee

    @property
    def status(self):
        return self.task(self._target).status

    @status.setter
    def status(self, value):
        task = self.task(self._target)
        task.status = value
        task._saved = (task.assignee, value)

    def subscribe(self, *, person):
        """As Launchpad's: subscribing someone already subscribed returns
        the existing subscription and adds none."""
        self._lp._call("subscribe", person)
        if person not in self.subscribers:
            self.subscribers.append(person)
        self._lp._after("subscribe")

    @property
    def bug_tasks(self):
        self._lp._call("bug_tasks", self.id)
        targets = [*self.tasks_before, str(self._target), *self.added, *self.tasks_after]
        return [self.task(t) for t in targets]

    def addTask(self, *, target):  # noqa: N802 - launchpadlib's name
        """As Launchpad's: a task already there is a 400, not a second task."""
        self._lp._call("addTask", str(target))
        if str(target) in [str(self._target), *self.added, *self.tasks_before, *self.tasks_after]:
            raise LaunchpadWriteError(f"HTTP Error 400: {target} already affected")
        self.added.append(str(target))
        self._lp._after("addTask")
        return self.task(target)

    def lp_save(self):
        """Saves the tags: the only field pmtriage changes on a bug."""
        self._lp._call("tags", tuple(self.tags))
        self.saved_tags = list(self.tags)
        self._lp._after("tags")

    def newMessage(self, *, content):  # noqa: N802 - launchpadlib's name
        self._lp._call("comment", content)
        self.messages.append(_FakeMessage(self._lp.me, self._lp.now, content))
        self._lp._after("comment")

    @property
    def comments(self):
        """The comments after the description, as text."""
        return [m.content for m in self.messages[1:]]


class _Person:
    """A Launchpad person entry: a name and an API link."""

    def __init__(self, name):
        self.name = name
        self.self_link = f"https://api.launchpad.net/devel/{name}"

    def __eq__(self, other):
        return isinstance(other, _Person) and other.name == self.name

    def __hash__(self):
        return hash(self.name)

    def __str__(self):
        return self.name


class FakeWriteLaunchpad:
    """An authenticated Launchpad stand-in that records every call.

    ``fail`` maps a call name (``getSourcePackage``, ``createBug``,
    ``subscribe``, ``bug_tasks``, ``assign``, ``status``, ``addTask``,
    ``tags``, ``comment``, ``searchTasks``, ``search-bug``, ``bug``) to the
    exception it raises before the call takes effect; ``fail_after``
    (``createBug``, ``subscribe``, ``addTask``, ``status``, ``assign``,
    ``tags``, ``comment``) to
    one it raises once Launchpad has done it, as when the process dies
    before the answer is recorded;
    ``on_call(name, arg)`` runs before each call, so a test can look at the
    store at that moment. ``me`` is the account the client is logged in as;
    a bug it creates is dated ``now``. ``add_bug`` puts an existing bug on
    Launchpad, for ``searchTasks`` (fails as ``searchTasks``) and
    ``bugs[n]`` (``bug``) to find.
    """

    ME = _Person("~pmtriage-bot")
    NOW = datetime.datetime(2026, 11, 19, 9, 0, 30, tzinfo=UTC)

    def __init__(self, fail=None, on_call=None, first_bug=3000001, fail_after=None):
        self.calls = []
        self.bugs_created = []
        #: Every bug on the fake Launchpad: created, or added by a test.
        self.all_bugs = []
        self.me = self.ME
        self.now = self.NOW
        self._fail = dict(fail or {})
        self._fail_after = dict(fail_after or {})
        self._on_call = on_call
        self._next_bug = first_bug
        lp = self

        class _Ubuntu:
            def getSourcePackage(self, *, name):
                lp._call("getSourcePackage", name)
                return _FakeTarget(lp, name)

        class _People:
            def __getitem__(self, name):
                lp._call("people", name)
                return f"~{name}"

        class _Bugs:
            def createBug(self, *, target, title, description, tags):
                lp._call("createBug", str(target))
                bug = lp._new_bug(target, title, description, tags, lp.now, lp.me)
                lp.bugs_created.append(bug)
                lp._after("createBug")
                return bug

            def __getitem__(self, bug_id):
                lp._call("bug", bug_id)
                return next(b for b in lp.all_bugs if b.id == bug_id)

        self.distributions = {"ubuntu": _Ubuntu()}
        self.people = _People()
        self.bugs = _Bugs()

    def _new_bug(self, target, title, description, tags, created, owner):
        bug = FakeWriteBug(
            self, self._next_bug, target, title, description, tags, created=created, owner=owner
        )
        self._next_bug += 1
        self.all_bugs.append(bug)
        return bug

    def add_bug(self, source, *, created, owner=ME, title="a bug", task_created=None, tags=()):
        """A bug already on Launchpad, not created through ``createBug``."""
        bug = self._new_bug(_FakeTarget(self, source), title, "", list(tags), created, owner)
        if task_created is not None:
            bug.task_created = task_created
        return bug

    def _call(self, name, arg):
        if self._on_call is not None:
            self._on_call(name, arg)
        self.calls.append((name, arg))
        if name in self._fail:
            raise self._fail[name]

    def _after(self, name):
        if name in self._fail_after:
            raise self._fail_after[name]


class ScriptedPrompter:
    """Answers each question from a script, in order, and records what was
    shown and asked; a question with no scripted answer fails the test."""

    def __init__(self, answers, on_ask=None):
        self.answers = list(answers)
        self.shown = []
        self.asked = []
        #: Runs before each answer, as a person's delay would let things happen.
        self._on_ask = on_ask

    def show(self, text):
        self.shown.append(text)

    def ask(self, question):
        self.asked.append(question)
        if self._on_ask is not None:
            self._on_ask(question)
        if not self.answers:
            raise AssertionError(f"unscripted question: {question}")
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            # A person pressing Ctrl-C (KeyboardInterrupt) or Ctrl-D (EOFError).
            raise answer
        return answer


def build(
    arch, state, series="tenacious", log=True, dependencies=None, version="1.0-1", source=None
):
    """One build record; ``log`` gives it a build log URL, named after
    ``source`` too when given, so that sources sharing a version do not
    share their logs."""
    from pmtriage.builds import BuildRecord

    where = f"{source}/{version}" if source else version
    return BuildRecord(
        architecture=arch,
        series=series,
        state=state,
        build_log_url=f"https://launchpad.net/{series}/{arch}/{where}/buildlog.txt.gz"
        if log
        else None,
        dependencies=dependencies,
    )


def _stage_header(name):
    rule = "+" + "-" * 78 + "+"
    return [rule, f"| {name:<44} Mon, 02 Nov 2026 11:49:32 +0000 |", rule]


def sbuild_log(build_lines, *, after_build=("E: Build failure (dpkg-buildpackage died)",)):
    """An sbuild log shaped as Launchpad's: stage headers, the ``Build``
    stage holding ``build_lines``, then Cleanup and Summary."""
    lines = [
        *_stage_header("Install package build dependencies"),
        "",
        "Setting up libfoo-dev (1.0-1) ...",
        "",
        *_stage_header("Build"),
        "",
        *build_lines,
        "",
        *_stage_header("Cleanup"),
        "",
        "Purging /<<BUILDDIR>>",
        *after_build,
        "",
        *_stage_header("Summary"),
        "",
        "Fail-Stage: build",
        "",
    ]
    return "\n".join(lines) + "\n"


def deb_stanza(name, version, **fields):
    """One ``Packages`` stanza; ``Pre_Depends`` names the ``Pre-Depends`` field."""
    lines = [f"Package: {name}", f"Version: {version}"]
    lines += [f"{k.replace('_', '-')}: {v}" for k, v in fields.items()]
    return "\n".join(lines) + "\n"


def source_stanza(name, version, binaries, architecture="any", **fields):
    """One ``Sources`` stanza; ``Build_Depends`` names ``Build-Depends``."""
    lines = [
        f"Package: {name}",
        f"Version: {version}",
        f"Binary: {', '.join(binaries)}",
        f"Architecture: {architecture}",
    ]
    lines += [f"{k.replace('_', '-')}: {v}" for k, v in fields.items()]
    return "\n".join(lines) + "\n"


class FakeArchive:
    """Archive indexes by architecture, from ``Packages`` stanzas:
    ``{arch: {"release": [...], "proposed": [...], "sources": [...]}}``; an
    architecture in ``failing`` raises ``ArchiveLookupFailedError``, one
    with no entry holds nothing. Each architecture is built once, as the
    real archive keeps it for the run. ``release_sources``: the release
    pocket's ``Sources`` stanzas; the -proposed ones are every
    architecture's ``sources``; ``"sources"`` in ``failing`` fails them."""

    def __init__(self, indexes=None, failing=(), release_sources=()):
        self.indexes = indexes or {}
        self.failing = set(failing)
        self.release_sources = list(release_sources)
        self.calls = []
        self._built = {}

    def sources(self):
        from pmtriage.archive import ArchiveLookupFailedError, SourceIndex

        self.calls.append("sources")
        if "sources" in self.failing:
            exc = ArchiveLookupFailedError("could not download Sources")
            exc.architecture = "sources"  # as Archive names it
            raise exc
        proposed = list(
            dict.fromkeys(s for held in self.indexes.values() for s in held.get("sources", []))
        )
        return SourceIndex.parse(
            release=["\n".join(self.release_sources).encode()],
            proposed=["\n".join(proposed).encode()],
        )

    def index(self, architecture):
        from pmtriage.archive import ArchiveIndex, ArchiveLookupFailedError

        self.calls.append(architecture)
        if architecture in self.failing:
            exc = ArchiveLookupFailedError(f"could not download binary-{architecture}")
            exc.architecture = architecture  # as Archive names it
            raise exc
        if architecture not in self._built:
            held = self.indexes.get(architecture, {})
            self._built[architecture] = ArchiveIndex.parse(
                architecture,
                **{
                    pocket: ["\n".join(held.get(key, [])).encode()]
                    for pocket, key in (
                        ("release", "release"),
                        ("proposed", "proposed"),
                        ("proposed_sources", "sources"),
                    )
                },
            )
        return self._built[architecture]

    def failed(self):
        return sorted(a for a in self.failing if a in self.calls)


def close_on_record(store, bug, package, *, status="Fix Released", run_id=None):
    """pmtriage's close of ``package``'s task on own bug ``bug``, through
    the store's close path, as a close the writer finished."""
    from pmtriage.proposals import CloseBugProposal

    own = store.own_bug(bug)
    when = datetime.datetime(2026, 11, 10, tzinfo=UTC)
    intent = store.add_close_intent(
        run_id or own.filed_in_run,
        own=own,
        package=package,
        proposal=CloseBugProposal(
            bug=bug, target=f"ubuntu/+source/{package}", status=status, comment="fixed"
        ),
        created_at=when,
    )
    store.finish_close(intent, finished_at=when, status=status, bug_closed=False)
