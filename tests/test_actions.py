"""Tests for structured action loading and execution (the replay seam)."""

import os

import pytest
import yaml
from pmtriage_lib import actions


def _write(tmp_path, payload):
    path = os.path.join(tmp_path, "action.yaml")
    with open(path, "w") as handle:
        yaml.safe_dump(payload, handle)
    return path


def test_load_actions_requires_op(tmp_path):
    path = _write(tmp_path, {"reason": "x"})
    with pytest.raises(actions.ActionError):
        actions.load_actions(path)


def test_load_actions_reads_legacy_single_action(tmp_path):
    """A bare ``op:`` mapping predates the Phase 11 ``actions:`` list."""
    path = _write(tmp_path, {"op": "skip", "reason": "bug 123 linked"})
    loaded = actions.load_actions(path)
    assert [a["op"] for a in loaded] == ["skip"]


def test_load_actions_reads_action_list(tmp_path):
    path = _write(
        tmp_path,
        {"actions": [{"op": "skip", "reason": "r"}, {"op": "nothing-to-do"}]},
    )
    loaded = actions.load_actions(path)
    assert [a["op"] for a in loaded] == ["skip", "nothing-to-do"]


def test_load_actions_rejects_malformed_entry(tmp_path):
    path = _write(tmp_path, {"actions": [{"reason": "no op here"}]})
    with pytest.raises(actions.ActionError):
        actions.load_actions(path)


def test_execute_skip_is_noop(tmp_path):
    path = _write(tmp_path, {"op": "skip", "reason": "bug 123 linked"})
    result = actions.execute_action(actions.load_actions(path)[0])
    assert result.op == "skip"
    assert result.performed is False
    assert "bug 123 linked" in result.message


def test_execute_nothing_to_do_is_noop(tmp_path):
    path = _write(tmp_path, {"op": "nothing-to-do", "reason": "deps only"})
    result = actions.execute_action(actions.load_actions(path)[0])
    assert result.performed is False
    assert "deps only" in result.message


def test_execute_unknown_op_raises(tmp_path):
    path = _write(tmp_path, {"op": "frobnicate"})
    with pytest.raises(actions.ActionError):
        actions.execute_action(actions.load_actions(path)[0])


def test_execute_write_op_without_writer_raises():
    with pytest.raises(actions.ActionError):
        actions.execute_action(_file_bug_payload())


def _file_bug_payload(**overrides):
    payload = {
        "op": "file-bug",
        "target": "ubuntu/+source/widget",
        "title": "widget 1.0-2 FTBFS",
        "body": "fails to build",
        "tags": ["stonking", "update-excuse", "ftbfs"],
    }
    payload.update(overrides)
    return payload


def test_execute_write_op_delegates_to_writer():
    seen = {}

    def writer(action):
        seen.update(action)
        return "filed bug 42"

    result = actions.execute_action(_file_bug_payload(), writer=writer)
    assert result.performed is True
    assert result.message == "filed bug 42"
    assert seen["title"] == "widget 1.0-2 FTBFS"


def test_validate_file_bug_missing_fields_raises():
    with pytest.raises(actions.ActionError) as exc:
        actions.validate_action({"op": "file-bug", "title": "t"})
    msg = str(exc.value)
    assert "target" in msg and "body" in msg and "tags" in msg


def test_validate_file_bug_complete_ok():
    actions.validate_action(_file_bug_payload())  # does not raise


def test_validate_noop_needs_only_op():
    actions.validate_action({"op": "skip"})  # does not raise


def test_execute_invalid_file_bug_raises_before_writer():
    called = []

    def writer(action):
        called.append(action)
        return "should not happen"

    with pytest.raises(actions.ActionError):
        actions.execute_action({"op": "file-bug", "title": "t"}, writer=writer)
    assert called == []


def _nbs_file_bug_payload(**overrides):
    payload = {
        "op": "file-bug",
        "target": "ubuntu/+source/widget",
        "title": "widget 1.0-2: NBS — remove stale binary package(s) from the archive",
        "body": "widget 1.0-2 no longer builds widget-data",
        "tags": ["stonking", "update-excuse", "nbs"],
        "subscribers": ["ubuntu-archive"],
    }
    payload.update(overrides)
    return payload


def test_validate_nbs_file_bug_ok():
    """NBS file-bug with subscribers validates without error."""
    actions.validate_action(_nbs_file_bug_payload())  # does not raise


def test_nbs_file_bug_subscribers_passed_to_writer():
    """The subscribers list is forwarded verbatim to the writer."""
    seen = {}

    def writer(action):
        seen.update(action)
        return "filed bug 99"

    result = actions.execute_action(_nbs_file_bug_payload(), writer=writer)
    assert result.performed is True
    assert seen["subscribers"] == ["ubuntu-archive"]
    assert "nbs" in seen["tags"]


def test_validate_nbs_file_bug_missing_required_field_raises():
    """subscribers is optional, but the core required fields are still enforced."""
    payload = _nbs_file_bug_payload()
    del payload["body"]
    with pytest.raises(actions.ActionError) as exc:
        actions.validate_action(payload)
    assert "body" in str(exc.value)


def _retry_build_payload(**overrides):
    payload = {
        "op": "retry-build",
        "target": "ubuntu/+source/widget",
        "arches": ["i386", "ppc64el"],
        "reason": "No build log — builder infra problem",
    }
    payload.update(overrides)
    return payload


def test_validate_retry_build_ok():
    actions.validate_action(_retry_build_payload())  # does not raise


def test_validate_retry_build_missing_fields_raises():
    with pytest.raises(actions.ActionError) as exc:
        actions.validate_action({"op": "retry-build", "target": "ubuntu/+source/x"})
    msg = str(exc.value)
    assert "arches" in msg and "reason" in msg


def test_execute_retry_build_without_writer_raises():
    with pytest.raises(actions.ActionError):
        actions.execute_action(_retry_build_payload())


# ---------------------------------------------------------------------------
# make_lp_writer + file_bug / retry_builds integration
# ---------------------------------------------------------------------------


class _StubBug:
    """Minimal stub mimicking a launchpadlib Bug object."""

    def __init__(self):
        self.tags = []
        self.web_link = "https://bugs.launchpad.net/ubuntu/+source/bubblewrap/+bug/99999"
        self._subscribed = []
        self._saved = False

    def lp_save(self):
        self._saved = True

    def subscribe(self, *, person):
        self._subscribed.append(person)


class _StubTarget:
    pass


class _StubPeople:
    def __getitem__(self, name):
        return f"person:{name}"


class _StubBugs:
    def __init__(self):
        self.last_bug = None

    def createBug(self, *, target, title, description):
        bug = _StubBug()
        bug._title = title
        bug._description = description
        bug._target = target
        self.last_bug = bug
        return bug


class _StubLP:
    def __init__(self):
        self.bugs = _StubBugs()
        self.people = _StubPeople()
        self._loaded = {}

    def load(self, url):
        return _StubTarget()


def _writer_file_bug_payload(**overrides):
    payload = {
        "op": "file-bug",
        "target": "ubuntu/+source/bubblewrap",
        "title": "bubblewrap 0.11.2-2 FTBFS on ppc64el",
        "body": "It fails.",
        "tags": ["stonking", "update-excuse", "ftbfs"],
        "subscribers": [],
    }
    payload.update(overrides)
    return payload


def test_make_lp_writer_file_bug_creates_bug():
    stub_lp = _StubLP()
    writer = actions.make_lp_writer(client=stub_lp)
    action = _writer_file_bug_payload()
    url = writer(action)
    assert url == stub_lp.bugs.last_bug.web_link
    assert stub_lp.bugs.last_bug._title == action["title"]


def test_make_lp_writer_file_bug_sets_tags():
    stub_lp = _StubLP()
    writer = actions.make_lp_writer(client=stub_lp)
    writer(_writer_file_bug_payload())
    assert stub_lp.bugs.last_bug.tags == ["stonking", "update-excuse", "ftbfs"]
    assert stub_lp.bugs.last_bug._saved is True


def test_make_lp_writer_file_bug_subscribes():
    stub_lp = _StubLP()
    writer = actions.make_lp_writer(client=stub_lp)
    writer(_writer_file_bug_payload(subscribers=["ubuntu-mir"]))
    assert "person:ubuntu-mir" in stub_lp.bugs.last_bug._subscribed


def test_make_lp_writer_file_bug_no_tags_skips_save():
    stub_lp = _StubLP()
    writer = actions.make_lp_writer(client=stub_lp)
    writer(_writer_file_bug_payload(tags=[]))
    assert stub_lp.bugs.last_bug._saved is False


def test_make_lp_writer_unknown_op_raises():
    stub_lp = _StubLP()
    writer = actions.make_lp_writer(client=stub_lp)
    with pytest.raises(actions.ActionError):
        writer({"op": "unknown-op"})
