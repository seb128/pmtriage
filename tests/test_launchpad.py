"""Tests for the pure Launchpad-bug-task helpers (no real Launchpad calls)."""

from pmtriage_lib import launchpad


class _FakeTask:
    def __init__(self, bug_target_name, status=None, assignee_link=None):
        self.bug_target_name = bug_target_name
        self.status = status
        self.assignee_link = assignee_link


class _FakeBug:
    def __init__(self, tasks):
        self.bug_tasks = tasks


def test_parse_target_splits_package_and_series():
    assert launchpad._parse_target("acl (Ubuntu Stonking)") == ("acl", "stonking")
    assert launchpad._parse_target("acl (Ubuntu)") == ("acl", None)
    assert launchpad._parse_target("rust-coreutils (Ubuntu Stonking)") == (
        "rust-coreutils",
        "stonking",
    )
    assert launchpad._parse_target(None) == (None, None)
    assert launchpad._parse_target("weird-name") == (None, None)


def test_parse_series_from_target_name():
    assert launchpad._parse_series("acl (Ubuntu Stonking)") == "stonking"
    assert launchpad._parse_series("acl (Ubuntu)") is None
    assert launchpad._parse_series("acl (Debian)") is None
    assert launchpad._parse_series(None) is None
    assert launchpad._parse_series("weird-name") is None


def test_extract_series_tasks_keeps_only_series_tasks_and_dedupes():
    bug = _FakeBug(
        [
            _FakeTask("acl (Ubuntu)", status="Confirmed"),
            _FakeTask(
                "acl (Ubuntu Stonking)",
                status="Confirmed",
                assignee_link="https://api.launchpad.net/devel/~jchittum",
            ),
            # exact duplicate -> collapsed
            _FakeTask(
                "acl (Ubuntu Stonking)",
                status="Confirmed",
                assignee_link="https://api.launchpad.net/devel/~jchittum",
            ),
            _FakeTask("rust-coreutils (Ubuntu Stonking)", status="New"),
        ]
    )
    tasks = launchpad._extract_series_tasks(bug)
    assert tasks == [
        {
            "package": "acl",
            "series": "stonking",
            "status": "Confirmed",
            "assignee": "jchittum",
        },
        {
            "package": "rust-coreutils",
            "series": "stonking",
            "status": "New",
            "assignee": None,
        },
    ]


def test_extract_series_tasks_swallows_errors():
    class _Boom:
        @property
        def bug_tasks(self):
            raise RuntimeError("boom")

    assert launchpad._extract_series_tasks(_Boom()) == []


# ---------------------------------------------------------------------------
# file_bug / retry_builds write functions (stub LP client)
# ---------------------------------------------------------------------------

from pmtriage_lib.launchpad import _load_lp_target, file_bug  # noqa: E402


class _Bug:
    def __init__(self, title, description):
        self.tags = []
        self.web_link = "https://bugs.launchpad.net/ubuntu/+source/x/+bug/1"
        self._subscribed = []
        self._saved = False
        self.title = title
        self.description = description

    def lp_save(self):
        self._saved = True

    def subscribe(self, *, person):
        self._subscribed.append(person)


class _LPForWrite:
    class _Bugs:
        def __init__(self, outer):
            self._outer = outer

        def createBug(self, *, target, title, description):
            b = _Bug(title, description)
            self._outer.last_bug = b
            return b

    def __init__(self):
        self.last_bug = None
        self.people = type("P", (), {"__getitem__": lambda s, k: f"p:{k}"})()
        self.bugs = self._Bugs(self)

    def load(self, url):
        return url


def _lp_for_write():
    return _LPForWrite()


def test_file_bug_returns_web_link():
    lp = _lp_for_write()
    action = {
        "op": "file-bug",
        "target": "ubuntu/+source/bubblewrap",
        "title": "bubblewrap FTBFS",
        "body": "It fails on ppc64el.",
        "tags": ["stonking", "ftbfs"],
        "subscribers": [],
    }
    url = file_bug(action, client=lp)
    assert url == lp.last_bug.web_link


def test_file_bug_sets_tags_and_saves():
    lp = _lp_for_write()
    action = {
        "op": "file-bug",
        "target": "ubuntu/+source/foo",
        "title": "foo FTBFS",
        "body": "body",
        "tags": ["stonking", "update-excuses", "ftbfs"],
        "subscribers": [],
    }
    file_bug(action, client=lp)
    assert lp.last_bug.tags == ["stonking", "update-excuses", "ftbfs"]
    assert lp.last_bug._saved is True


def test_file_bug_subscribes_people():
    lp = _lp_for_write()
    action = {
        "op": "file-bug",
        "target": "ubuntu/+source/foo",
        "title": "foo MIR",
        "body": "body",
        "tags": ["stonking", "mir"],
        "subscribers": ["ubuntu-mir"],
    }
    file_bug(action, client=lp)
    assert "p:ubuntu-mir" in lp.last_bug._subscribed


def test_load_lp_target_prepends_base():
    class _LP:
        def load(self, url):
            return url

    lp = _LP()
    result = _load_lp_target(lp, "ubuntu/+source/bubblewrap")
    assert "api.launchpad.net" in result
    assert "ubuntu/+source/bubblewrap" in result


def test_load_lp_target_passthrough_http():
    class _LP:
        def load(self, url):
            return url

    lp = _LP()
    url = "https://api.launchpad.net/devel/ubuntu/+source/bubblewrap"
    assert _load_lp_target(lp, url) == url
