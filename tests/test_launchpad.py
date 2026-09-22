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
        self.id = 9999
        self.tags = []
        self.web_link = "https://bugs.launchpad.net/ubuntu/+source/x/+bug/9999"
        self._subscribed = []
        self._saved = False
        self._attachments = []
        self.title = title
        self.description = description

    def lp_save(self):
        self._saved = True

    def subscribe(self, *, person):
        self._subscribed.append(person)

    def addAttachment(self, *, comment, filename, data, content_type, is_patch):
        self._attachments.append(
            {
                "comment": comment,
                "filename": filename,
                "data": data,
                "is_patch": is_patch,
            }
        )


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
        "tags": ["stonking", "update-excuse", "ftbfs"],
        "subscribers": [],
    }
    file_bug(action, client=lp)
    assert lp.last_bug.tags == ["stonking", "update-excuse", "ftbfs"]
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


def test_file_bug_attaches_debdiff_and_substitutes_bug_id(tmp_path):
    lp = _lp_for_write()
    debdiff = tmp_path / "pkg_1.0-1ubuntu1.debdiff"
    debdiff.write_bytes(b"LP: #TODO\nBug-Ubuntu: .../+bug/TODO\n+fix\n")
    action = {
        "op": "file-bug",
        "target": "ubuntu/+source/pkg",
        "title": "pkg FTBFS",
        "body": "body",
        "tags": [],
        "subscribers": [],
        "debdiff-path": str(debdiff),
        "new-version": "1.0-1ubuntu1",
    }
    file_bug(action, client=lp)
    bug = lp.last_bug
    assert len(bug._attachments) == 1
    att = bug._attachments[0]
    # TODO replaced with real bug id
    assert b"TODO" not in att["data"]
    assert str(bug.id).encode() in att["data"]
    assert att["is_patch"] is True
    # On-disk file also updated
    assert b"TODO" not in debdiff.read_bytes()
    # patch tag added automatically
    assert "patch" in bug.tags


def test_file_bug_no_debdiff_no_attachment():
    lp = _lp_for_write()
    action = {
        "op": "file-bug",
        "target": "ubuntu/+source/pkg",
        "title": "pkg FTBFS",
        "body": "body",
        "tags": [],
        "subscribers": [],
    }
    file_bug(action, client=lp)
    assert lp.last_bug._attachments == []


def test_file_bug_patch_model_in_comment(tmp_path):
    """patch-model from action.yaml appears in the attachment comment."""
    lp = _lp_for_write()
    debdiff = tmp_path / "pkg_1.0-1ubuntu1.debdiff"
    debdiff.write_bytes(b"+fix\n")
    action = {
        "op": "file-bug",
        "target": "ubuntu/+source/pkg",
        "title": "pkg FTBFS",
        "body": "body",
        "tags": [],
        "subscribers": [],
        "debdiff-path": str(debdiff),
        "new-version": "1.0-1ubuntu1",
        "patch-model": "claude-opus-4.8",
    }
    file_bug(action, client=lp)
    comment = lp.last_bug._attachments[0]["comment"]
    assert "claude-opus-4.8" in comment


def test_file_bug_no_patch_model_falls_back_to_copilot(tmp_path):
    """When patch-model is absent the comment falls back to 'GitHub Copilot'."""
    lp = _lp_for_write()
    debdiff = tmp_path / "pkg_1.0-1ubuntu1.debdiff"
    debdiff.write_bytes(b"+fix\n")
    action = {
        "op": "file-bug",
        "target": "ubuntu/+source/pkg",
        "title": "pkg FTBFS",
        "body": "body",
        "tags": [],
        "subscribers": [],
        "debdiff-path": str(debdiff),
    }
    file_bug(action, client=lp)
    comment = lp.last_bug._attachments[0]["comment"]
    assert "GitHub Copilot" in comment


def test_file_bug_debdiff_nested_under_patch_key(tmp_path):
    """debdiff-path nested under 'patch:' sub-key is handled gracefully."""
    lp = _lp_for_write()
    debdiff = tmp_path / "pkg_1.0-1ubuntu1.debdiff"
    debdiff.write_bytes(b"LP: #TODO\n+fix\n")
    action = {
        "op": "file-bug",
        "target": "ubuntu/+source/pkg",
        "title": "pkg FTBFS",
        "body": "body",
        "tags": [],
        "subscribers": [],
        "patch": {
            "debdiff-path": str(debdiff),
            "new-version": "1.0-1ubuntu1",
        },
    }
    url = file_bug(action, client=lp)
    assert url == lp.last_bug.web_link
    # attachment was found via the nested key
    assert len(lp.last_bug._attachments) == 1
    assert b"9999" in lp.last_bug._attachments[0]["data"]
    assert "patch" in lp.last_bug.tags


def test_file_bug_attachment_failure_still_returns_url(tmp_path, capsys):
    """If addAttachment raises (LP infra), the bug URL is still returned."""
    lp = _lp_for_write()
    debdiff = tmp_path / "pkg_1.0-1ubuntu1.debdiff"
    debdiff.write_bytes(b"LP: #TODO\n+fix\n")

    # Make addAttachment blow up
    lp.last_bug  # ensure attribute exists
    original_create = lp.bugs.createBug

    def create_bug_with_broken_attach(**kwargs):
        bug = original_create(**kwargs)

        def boom(**kw):
            raise RuntimeError("LP is on fire")

        bug.addAttachment = boom
        return bug

    lp.bugs.createBug = create_bug_with_broken_attach

    action = {
        "op": "file-bug",
        "target": "ubuntu/+source/pkg",
        "title": "pkg FTBFS",
        "body": "body",
        "tags": [],
        "subscribers": [],
        "debdiff-path": str(debdiff),
    }
    import pytest
    from pmtriage_lib.launchpad import AttachmentPendingError

    with pytest.raises(AttachmentPendingError) as excinfo:
        file_bug(action, client=lp)

    # Bug URL is attached to the exception
    assert "bug/9999" in excinfo.value.bug_url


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


# ---------------------------------------------------------------------------
# retry_builds tests
# ---------------------------------------------------------------------------

from pmtriage_lib.launchpad import retry_builds  # noqa: E402


class _FakeBuild:
    def __init__(self, arch_tag, state="Failed to build"):
        self.arch_tag = arch_tag
        self.buildstate = state
        self._retried = False

    def retry(self):
        self._retried = True


class _FakePub:
    def __init__(self, builds, version="1.0-1"):
        self._builds = builds
        self.source_package_version = version

    def getBuilds(self):
        return iter(self._builds)


class _LPForRetry:
    class _Distro:
        def __init__(self, outer):
            self._outer = outer
            self.main_archive = self  # reuse as archive

        def getSeries(self, *, name_or_version):
            return f"series:{name_or_version}"

        def getPublishedSources(self, **kwargs):
            self._outer._query_kwargs = kwargs
            return iter(self._outer._pubs)

    def __init__(self, pubs):
        self._pubs = pubs
        self._query_kwargs = {}
        self._distro = self._Distro(self)
        self.distributions = {"ubuntu": self._distro}

    def load(self, url):
        return url


def test_retry_builds_retries_matching_arches():
    b_i386 = _FakeBuild("i386")
    b_ppc64el = _FakeBuild("ppc64el")
    b_amd64 = _FakeBuild("amd64")
    lp = _LPForRetry([_FakePub([b_i386, b_ppc64el, b_amd64])])
    action = {
        "op": "retry-build",
        "target": "ubuntu/+source/pcsc-lite",
        "arches": ["i386", "ppc64el"],
        "reason": "no log",
    }
    result = retry_builds(action, client=lp)
    assert b_i386._retried
    assert b_ppc64el._retried
    assert not b_amd64._retried
    assert "i386" in result
    assert "ppc64el" in result


def test_retry_builds_passes_series_not_version_in_kwargs():
    """version is filtered locally, not passed to getPublishedSources."""
    lp = _LPForRetry([_FakePub([], version="2.5.1-1")])
    action = {
        "op": "retry-build",
        "target": "ubuntu/+source/pcsc-lite",
        "series": "plucky",
        "version": "2.5.1-1",
        "arches": ["i386"],
        "reason": "no log",
    }
    retry_builds(action, client=lp)
    kw = lp._query_kwargs
    assert "version" not in kw  # version filter is done locally
    assert kw.get("distro_series") == "series:plucky"
    assert kw.get("exact_match") is True


def test_retry_builds_version_mismatch_raises():
    """If published version doesn't match the action version, raise."""
    lp = _LPForRetry([_FakePub([], version="2.4.0-1")])
    action = {
        "op": "retry-build",
        "target": "ubuntu/+source/pcsc-lite",
        "version": "2.5.1-1",
        "arches": ["i386"],
        "reason": "no log",
    }
    import pytest
    from pmtriage_lib.launchpad import LaunchpadError

    with pytest.raises(LaunchpadError, match="no Published"):
        retry_builds(action, client=lp)


def test_retry_builds_no_publication_raises():
    lp = _LPForRetry([])
    action = {
        "op": "retry-build",
        "target": "ubuntu/+source/nosuchpkg",
        "arches": ["i386"],
        "reason": "no log",
    }
    import pytest
    from pmtriage_lib.launchpad import LaunchpadError

    with pytest.raises(LaunchpadError, match="no Published"):
        retry_builds(action, client=lp)
