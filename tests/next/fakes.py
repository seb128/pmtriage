"""Hand-written fakes for the Launchpad reader."""

import datetime

from pmtriage.lp_read import (
    BinaryPublication,
    Bug,
    BugHit,
    BugTask,
    LookupFailedError,
    SourcePublication,
)

UTC = datetime.timezone.utc


def pub(arch, source, version, binary_version=None):
    return BinaryPublication(
        architecture=arch,
        source=source,
        source_version=version,
        binary_version=binary_version or version,
    )


def spub(version, created, status="Published"):
    return SourcePublication(version=version, status=status, created=created)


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
    tasks = [BugTask(target=f"{source} (Ubuntu)", series=None, status=status)]
    tasks += [
        BugTask(target=f"{source} (Ubuntu {s.capitalize()})", series=s, status=status)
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


OPEN = {"New", "Incomplete", "Confirmed", "Triaged", "In Progress", "Fix Committed"}


class FakeReader:
    """Answers from dicts: binary publications ``{binary: [...]}``, source
    publications ``{source: [...]}``, and bugs, searched by their first task's
    package. Any lookup whose name is in ``failing`` raises
    ``LookupFailedError``: a binary name, ``"source:<src>"``, ``"bug:<id>"``,
    ``"search:<src>"`` for every search, or ``"tags:<tag>"``,
    ``"text:<phrase>"`` and ``"recent"`` for one kind of search."""

    def __init__(self, publications=None, failing=(), series="tenacious", sources=None, bugs=()):
        self.publications = publications or {}
        self.sources = sources or {}
        self.bugs = {b.id: b for b in bugs}
        self.failing = set(failing)
        self.series = series
        self.calls = []

    def _fail(self, name):
        if name in self.failing:
            raise LookupFailedError(f"timeout reading {name}")

    def devel_series(self):
        return self.series

    def proposed_binary_publications(self, series, binary):
        self.calls.append((series, binary))
        self._fail(binary)
        return list(self.publications.get(binary, []))

    def proposed_source_publications(self, series, source):
        self.calls.append(("source", source))
        self._fail(f"source:{source}")
        return list(self.sources.get(source, []))

    def bug(self, bug_id):
        self.calls.append(("bug", bug_id))
        self._fail(f"bug:{bug_id}")
        if bug_id not in self.bugs:
            raise LookupFailedError(f"no bug {bug_id}")
        return self.bugs[bug_id]

    def search_bugs(self, source, *, tags=None, search_text=None, created_since=None):
        self.calls.append(("search", source, tuple(tags or ()), search_text, created_since))
        self._fail(f"search:{source}")
        for tag in tags or ():
            self._fail(f"tags:{tag}")
        if search_text is not None:
            self._fail(f"text:{search_text}")
        if created_since is not None:
            self._fail("recent")
        found = []
        for b in self.bugs.values():
            package = b.tasks[0].target.split()[0]
            if package != source or b.tasks[0].status not in OPEN:
                continue
            if tags and not set(tags) <= set(b.tags):
                continue
            if search_text and search_text.lower() not in (b.title + b.description).lower():
                continue
            if created_since and b.created < created_since:
                continue
            found.append(BugHit(id=b.id, title=b.title, created=b.created))
        return sorted(found, key=lambda h: h.created, reverse=True)


ARCHES_BRIAL = ["amd64", "amd64v3", "arm64", "riscv64"]
ARCHES_ECLIB = ["amd64", "amd64v3", "arm64", "ppc64el", "riscv64", "s390x"]

#: Upload dates to -proposed, as Launchpad gave them on 2026-11-18.
ECLIB_START = datetime.datetime(2026, 10, 15, 14, 40, 17, tzinfo=UTC)
BRIAL_START = datetime.datetime(2026, 11, 8, 5, 37, 0, tzinfo=UTC)


def live_like_reader(bugs=()):
    """What Launchpad returned for the fixture's two cruft sources on 2026-11-17."""
    return FakeReader(
        {
            "python3-brial": [pub(a, "brial", "1.2.12-2") for a in ARCHES_BRIAL],
            "libec14": [pub(a, "eclib", "20250627-1") for a in ARCHES_ECLIB],
        },
        sources={
            "eclib": [
                spub("20260707-4", datetime.datetime(2026, 11, 2, 11, 12, 3, tzinfo=UTC)),
                spub("20260707-3", ECLIB_START, "Superseded"),
            ],
            "brial": [spub("1.2.15-1", BRIAL_START)],
        },
        bugs=bugs,
    )


class RecordingWriter:
    """Wraps a real writer and records every ``file_bug`` call with the
    decision it returned, so a test can see what the pipeline asked for."""

    def __init__(self, inner):
        self.inner = inner
        self.mode = inner.mode
        self.calls = []

    def file_bug(self, case, proposal, rule):
        decision = self.inner.file_bug(case, proposal, rule)
        self.calls.append((case, proposal.target, decision.outcome))
        return decision


class FilingWriter:
    """Answers ``filed`` to every call, as a real write would; writes nothing."""

    mode = "dry-run"

    def file_bug(self, case, proposal, rule):
        from pmtriage.writer import WriteDecision

        return WriteDecision(outcome="filed", reason=None)
