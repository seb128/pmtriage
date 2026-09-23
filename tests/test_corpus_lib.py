"""Tests for the corpus machinery itself (promotion, blessing, keying)."""

from __future__ import annotations

import os
import sys

import pytest
import yaml

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

from pmtriage_lib import corpus  # noqa: E402


@pytest.fixture
def reports(tmp_path):
    """A minimal reports/ tree with one package in it."""
    pkg = tmp_path / "reports" / "widget"
    pkg.mkdir(parents=True)
    (pkg / "facts.yaml").write_text(
        yaml.safe_dump(
            {
                "package": "widget",
                "candidate-version": "1.2-3",
                "reasons": ["autopkgtest"],
                "autopkgtest": {
                    "regressions": [
                        {"trigger": "cmd2/1", "arch": "amd64"},
                        {"trigger": "cmd2/1", "arch": "s390x"},
                    ]
                },
            }
        )
    )
    return tmp_path


def test_fixture_name_includes_the_candidate_version():
    assert corpus.fixture_name("acl", "2.4.0-1") == "acl_2.4.0-1"


def test_fixture_name_sanitises_epochs():
    """Epoch versions contain a colon, which is a poor directory name."""
    assert ":" not in corpus.fixture_name("diffutils", "1:3.12-1ubuntu2")
    assert corpus.fixture_name("diffutils", "1:3.12-1ubuntu2") == "diffutils_1_3.12-1ubuntu2"


def test_fixture_name_without_a_version():
    assert corpus.fixture_name("acl", None) == "acl"


def test_promote_writes_inputs_and_golden_file(reports, tmp_path):
    dest = corpus.promote(
        "widget",
        reports_dir=str(tmp_path / "reports"),
        corpus_dir=str(tmp_path / "corpus"),
    )
    assert os.path.basename(dest) == "widget_1.2-3"
    assert os.path.exists(os.path.join(dest, "facts.yaml"))
    assert os.path.exists(os.path.join(dest, "expected.yaml"))

    _, _, expected = corpus.load_fixture(dest)
    assert expected["package"] == "widget"
    assert expected["agent-calls"] == 1  # two arches of one trigger source


def test_promote_records_a_note(reports, tmp_path):
    dest = corpus.promote(
        "widget",
        reports_dir=str(tmp_path / "reports"),
        corpus_dir=str(tmp_path / "corpus"),
        note="why this one matters",
    )
    assert "why this one matters" in open(os.path.join(dest, "NOTES.md")).read()


def test_promote_without_a_note_writes_no_notes_file(reports, tmp_path):
    dest = corpus.promote(
        "widget",
        reports_dir=str(tmp_path / "reports"),
        corpus_dir=str(tmp_path / "corpus"),
    )
    assert not os.path.exists(os.path.join(dest, "NOTES.md"))


def test_promote_on_a_package_with_no_report(tmp_path):
    with pytest.raises(FileNotFoundError):
        corpus.promote(
            "nope",
            reports_dir=str(tmp_path / "reports"),
            corpus_dir=str(tmp_path / "corpus"),
        )


def test_promote_copies_builds_when_present(reports, tmp_path):
    pkg = tmp_path / "reports" / "widget"
    (pkg / "builds.yaml").write_text(
        yaml.safe_dump({"candidate-version": "1.2-3", "classification": {"sub-verdict": "ftbfs"}})
    )
    dest = corpus.promote(
        "widget",
        reports_dir=str(tmp_path / "reports"),
        corpus_dir=str(tmp_path / "corpus"),
    )
    assert os.path.exists(os.path.join(dest, "builds.yaml"))


def test_bless_reports_when_nothing_changed(reports, tmp_path):
    corpus_dir = str(tmp_path / "corpus")
    corpus.promote("widget", reports_dir=str(tmp_path / "reports"), corpus_dir=corpus_dir)
    assert corpus.bless(corpus_dir) == [("widget_1.2-3", False)]


def test_bless_reports_a_changed_fixture(reports, tmp_path):
    corpus_dir = str(tmp_path / "corpus")
    dest = corpus.promote("widget", reports_dir=str(tmp_path / "reports"), corpus_dir=corpus_dir)

    stale = {"package": "widget", "agent-calls": 99, "tasks": []}
    corpus.write_expected(dest, stale)
    assert corpus.bless(corpus_dir) == [("widget_1.2-3", True)]

    _, _, refreshed = corpus.load_fixture(dest)
    assert refreshed["agent-calls"] == 1


def test_expected_file_carries_a_do_not_edit_header(reports, tmp_path):
    dest = corpus.promote(
        "widget",
        reports_dir=str(tmp_path / "reports"),
        corpus_dir=str(tmp_path / "corpus"),
    )
    assert "do not edit by hand" in open(os.path.join(dest, "expected.yaml")).read()


def test_iter_fixtures_on_a_missing_corpus_dir(tmp_path):
    assert corpus.iter_fixtures(str(tmp_path / "nope")) == []


def test_iter_fixtures_skips_directories_without_facts(tmp_path):
    corpus_dir = tmp_path / "corpus"
    (corpus_dir / "junk").mkdir(parents=True)
    assert corpus.iter_fixtures(str(corpus_dir)) == []


def test_snapshot_ignores_builds_for_another_version(reports, tmp_path):
    """The stale-builds guard must be visible in the golden file."""
    facts = {"package": "w", "candidate-version": "2.0", "reasons": ["missingbuild"]}
    builds = {"candidate-version": "1.0", "classification": {"sub-verdict": "nbs"}}
    snapshot = corpus.dispatch_snapshot("w", facts, builds)
    assert snapshot["sub-verdict"] is None
    assert [t["skill"] for t in snapshot["tasks"]] == ["investigate-ftbfs"]


# --- reference verdicts ---


def _fixture(tmp_path, name="foo_1.0-1"):
    d = tmp_path / name
    d.mkdir()
    (d / "facts.yaml").write_text("package: foo\n")
    return str(tmp_path)


def test_record_and_load_verdict(tmp_path):
    root = _fixture(tmp_path)
    corpus.record_verdict("foo_1.0-1", op="file-bug", corpus_dir=root, target="ubuntu/+source/foo")
    got = corpus.load_verdict(os.path.join(root, "foo_1.0-1"))
    assert got["op"] == "file-bug"
    assert got["target"] == "ubuntu/+source/foo"
    assert "date" in got


def test_load_verdict_absent_is_none(tmp_path):
    root = _fixture(tmp_path)
    assert corpus.load_verdict(os.path.join(root, "foo_1.0-1")) is None


def test_record_verdict_resolves_bare_package_name(tmp_path):
    root = _fixture(tmp_path)
    corpus.record_verdict("foo", op="skip", corpus_dir=root)
    assert corpus.load_verdict(os.path.join(root, "foo_1.0-1"))["op"] == "skip"


def test_record_verdict_rejects_ambiguous_package(tmp_path):
    root = _fixture(tmp_path)
    _fixture(tmp_path, "foo_2.0-1")
    with pytest.raises(ValueError, match="ambiguous"):
        corpus.record_verdict("foo", op="skip", corpus_dir=root)


def test_record_verdict_unknown_fixture(tmp_path):
    root = _fixture(tmp_path)
    with pytest.raises(FileNotFoundError):
        corpus.record_verdict("nope", op="skip", corpus_dir=root)


def test_disagreement_is_recorded(tmp_path):
    """`agreed: false` is the case the corpus exists to capture."""
    root = _fixture(tmp_path)
    corpus.record_verdict(
        "foo", op="inconclusive", agreed=False, model="gemini-2.5", corpus_dir=root
    )
    got = corpus.load_verdict(os.path.join(root, "foo_1.0-1"))
    assert got["agreed"] is False
    assert got["judged-model"] == "gemini-2.5"


def test_bless_does_not_touch_verdicts(tmp_path):
    root = _fixture(tmp_path)
    path = corpus.record_verdict("foo", op="skip", corpus_dir=root, note="reasoning")
    before = open(path).read()
    corpus.bless(corpus_dir=root)
    assert open(path).read() == before


def test_compare_verdict_matching():
    verdict = {"op": "file-bug", "target": "ubuntu/+source/foo", "tags": ["b", "a"]}
    action = {"op": "file-bug", "target": "ubuntu/+source/foo", "tags": ["a", "b"]}
    assert corpus.compare_verdict(verdict, action) == []


def test_compare_verdict_reports_op_mismatch():
    diffs = corpus.compare_verdict({"op": "file-bug"}, {"op": "nothing-to-do"})
    assert len(diffs) == 1
    assert "op" in diffs[0]


def test_compare_verdict_ignores_unconstrained_fields():
    """A reviewer who recorded only an op is asserting only that."""
    action = {"op": "skip", "target": "whatever", "tags": ["x"]}
    assert corpus.compare_verdict({"op": "skip"}, action) == []


def test_compare_verdict_ignores_prose():
    """Prose must never carry a decision, so it is not compared."""
    verdict = {"op": "skip", "note": "one wording"}
    action = {"op": "skip", "body": "a completely different wording"}
    assert corpus.compare_verdict(verdict, action) == []
