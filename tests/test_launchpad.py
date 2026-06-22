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
