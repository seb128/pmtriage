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


def test_load_action_requires_op(tmp_path):
    path = _write(tmp_path, {"reason": "x"})
    with pytest.raises(actions.ActionError):
        actions.load_action(path)


def test_execute_skip_is_noop(tmp_path):
    path = _write(tmp_path, {"op": "skip", "reason": "bug 123 linked"})
    result = actions.execute_action(actions.load_action(path))
    assert result.op == "skip"
    assert result.performed is False
    assert "bug 123 linked" in result.message


def test_execute_nothing_to_do_is_noop(tmp_path):
    path = _write(tmp_path, {"op": "nothing-to-do", "reason": "deps only"})
    result = actions.execute_action(actions.load_action(path))
    assert result.performed is False
    assert "deps only" in result.message


def test_execute_unknown_op_raises(tmp_path):
    path = _write(tmp_path, {"op": "frobnicate"})
    with pytest.raises(actions.ActionError):
        actions.execute_action(actions.load_action(path))


def test_execute_write_op_without_writer_raises():
    with pytest.raises(actions.ActionError):
        actions.execute_action({"op": "file-bug", "title": "t"})


def test_execute_write_op_delegates_to_writer():
    seen = {}

    def writer(action):
        seen.update(action)
        return "filed bug 42"

    result = actions.execute_action(
        {"op": "file-bug", "title": "t"}, writer=writer
    )
    assert result.performed is True
    assert result.message == "filed bug 42"
    assert seen["title"] == "t"
