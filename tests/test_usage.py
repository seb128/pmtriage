"""Tests for reading per-call cost and tokens back from opencode's session DB."""

import sqlite3

from pmtriage_lib import usage


def _db(tmp_path, rows):
    path = tmp_path / "opencode.db"
    db = sqlite3.connect(path)
    db.execute(
        "CREATE TABLE session (id TEXT, parent_id TEXT, title TEXT, cost REAL,"
        " tokens_input INT, tokens_output INT, tokens_reasoning INT,"
        " tokens_cache_read INT, tokens_cache_write INT)"
    )
    db.executemany("INSERT INTO session VALUES (?,?,?,?,?,?,?,?,?)", rows)
    db.commit()
    db.close()
    return str(path)


def test_sums_the_session_and_its_sub_agents(tmp_path):
    path = _db(
        tmp_path,
        [
            ("root", None, "pmtriage gprbuild s abc", 0.5, 10, 100, 5, 1000, 50),
            ("child", "root", "sub-agent", 0.25, 1, 20, 0, 200, 10),
            ("grandchild", "child", "sub-sub", 0.05, 0, 5, 0, 10, 0),
            ("other", None, "unrelated", 9.0, 9, 9, 9, 9, 9),
        ],
    )
    u = usage.session_usage("pmtriage gprbuild s abc", path)
    assert u["sessions"] == 3
    assert u["cost"] == 0.8
    assert u["tokens"] == {
        "input": 11,
        "output": 125,
        "reasoning": 5,
        "cache-read": 1210,
        "cache-write": 60,
    }


def test_unknown_title_is_empty(tmp_path):
    path = _db(tmp_path, [("a", None, "x", 1.0, 0, 0, 0, 0, 0)])
    assert usage.session_usage("nope", path) == {}


def test_missing_or_foreign_db_is_empty(tmp_path):
    assert usage.session_usage("t", str(tmp_path / "absent.db")) == {}
    other = tmp_path / "other.db"
    sqlite3.connect(other).execute("CREATE TABLE unrelated (x)").connection.close()
    assert usage.session_usage("t", str(other)) == {}


def test_titles_are_unique_per_call():
    a, b = usage.new_title("pkg", "skill"), usage.new_title("pkg", "skill")
    assert a != b and a.startswith("pmtriage pkg skill ")
