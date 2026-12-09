"""Interactive FTBFS runs (slice 11; ticket 10): ``n`` offers ``e``
(excerpt) and ``l`` (label) when the proposal was built from a
failure-extraction answer, and the ``wrong`` annotation lands on that
architecture's answer; ``y`` marks each such answer ``right``."""

import pytest

from pmtriage import run

from .fakes import FakeReader, FakeWriteLaunchpad, ScriptedPrompter, build, sbuild_log, spub
from .test_pipeline import NOW, _writer
from .test_pipeline_ftbfs import EXCUSES, MAPPING, NEW, OLD, UPLOADED

TESTSUITE = "FAILED tests/test_pens.py::test_draw - AssertionError: 2 != 3"
COMPILER = "src/a.c:1:1: error: boom"


@pytest.fixture(autouse=True)
def _local_user(monkeypatch):
    monkeypatch.setenv("LOGNAME", "sebastien")


def _reader(arm64_line, amd64_line=TESTSUITE):
    """fontpens regresses on amd64 and arm64, whose build stages hold these lines."""

    def failed(arch):
        return build(arch, "Failed to build", version=NEW)

    return FakeReader(
        sources={"fontpens": [spub(NEW, UPLOADED)]},
        builds={
            ("fontpens", NEW): [failed("amd64"), failed("arm64")],
            ("fontpens", OLD): [
                build("amd64", "Successfully built", version=OLD),
                build("arm64", "Successfully built", version=OLD),
            ],
        },
        logs={
            failed("amd64").build_log_url: sbuild_log([amd64_line]).encode(),
            failed("arm64").build_log_url: sbuild_log([arm64_line]).encode(),
        },
    )


def _excuses(tmp_path):
    """The FTBFS excuses, with fontpens (the first entry) missing on arm64 too."""
    with open(EXCUSES) as handle:
        text = handle.read()
    one = "    on-architectures:\n    - amd64\n"
    path = tmp_path / "excuses.yaml"
    path.write_text(text.replace(one, one + "    - arm64\n", 1))
    return str(path)


def _run(tmp_path, answers, arm64_line=COMPILER, amd64_line=TESTSUITE):
    prompter = ScriptedPrompter(answers)
    lp = FakeWriteLaunchpad()
    writer = _writer(
        tmp_path, mode="interactive", mapping=MAPPING, connect=lambda: lp, prompter=prompter
    )
    run_id = run.run_pipeline(
        store=writer.store,
        reader=_reader(arm64_line, amd64_line),
        writer=writer,
        excuses_path=_excuses(tmp_path),
        packages=["fontpens"],
        now=lambda: NOW,
    )
    return writer.store, run_id, prompter, lp


def _extraction_ids(store, run_id):
    return {
        a.input.architecture: a.id
        for a in store.answers_for_run(run_id)
        if a.point == "failure-extraction"
    }


def _annotations(store, run_id):
    return {
        (a.case_evaluation_id, a.answer_id, a.assessment, a.part, a.note)
        for a in store.annotations(run_id)
    }


def _case_id(store, run_id):
    return next(c.id for c in store.case_evaluations(run_id) if c.case == "ftbfs")


@pytest.mark.parametrize(("key", "part"), [("e", "excerpt"), ("l", "label")])
def test_e_and_l_put_wrong_on_the_extraction_answer_of_that_architecture(tmp_path, key, part):
    store, run_id, prompter, lp = _run(tmp_path, ["n", key, "arm64", "not the root cause"])

    assert lp.bugs_created == []
    menu = next(q for q in prompter.asked if q.startswith("What was wrong?"))
    assert "[e]xcerpt" in menu and "[l]abel" in menu
    assert prompter.asked[2] == "Which architecture? amd64, arm64: "
    arm64 = _extraction_ids(store, run_id)["arm64"]
    assert _annotations(store, run_id) == {(None, arm64, "wrong", part, "not the root cause")}


def test_with_one_extracted_architecture_e_does_not_ask_which(tmp_path):
    store, run_id, prompter, _ = _run(
        tmp_path, ["n", "e", ""], arm64_line="nothing the heuristic knows"
    )
    assert not any(q.startswith("Which architecture?") for q in prompter.asked)
    amd64 = _extraction_ids(store, run_id)["amd64"]
    assert _annotations(store, run_id) == {(None, amd64, "wrong", "excerpt", None)}


def test_e_and_l_are_not_offered_without_an_extraction_answer_found(tmp_path):
    unknown = "nothing the heuristic knows"
    _, _, prompter, _ = _run(tmp_path, ["n", "e", "o", ""], arm64_line=unknown, amd64_line=unknown)
    menu = prompter.asked[1]
    assert "[e]xcerpt" not in menu and "[l]abel" not in menu
    # "e" is no key there: the menu is asked again, then answered "o".
    assert prompter.asked[2] == menu


def test_y_marks_right_the_case_and_each_extraction_answer_found(tmp_path):
    store, run_id, _, lp = _run(tmp_path, ["y"], arm64_line="nothing the heuristic knows")

    assert len(lp.bugs_created) == 1
    ids = _extraction_ids(store, run_id)
    assert _annotations(store, run_id) == {
        (_case_id(store, run_id), None, "right", None, None),
        # arm64's answer was unsure: the bug has its log link only.
        (None, ids["amd64"], "right", None, None),
    }
