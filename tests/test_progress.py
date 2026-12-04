"""``pmtriage run --verbose``: a progress line every 100 packages evaluated,
with the time so far and an estimate of the time left (journal #35)."""

from pmtriage import cli, run
from pmtriage.progress import Progress

from .fakes import live_like_reader
from .test_pipeline import EXCUSES, NOW, _writer


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def _counter():
    lines = []
    clock = Clock()
    return Progress(lines.append, clock=clock), lines, clock


def test_a_line_every_100_packages_with_the_time_left_from_the_average_so_far():
    progress, lines, clock = _counter()
    clock.now = 1000.0
    progress.start(3112)
    for _ in range(1199):
        progress.package_done()
    assert len(lines) == 11  # at 100, 200, ..., 1100

    clock.now = 1000.0 + 14 * 60  # 0.7 s a package: 1912 left, about 22 min
    progress.package_done()

    assert lines[-1] == "pmtriage: 1200/3112 packages, 14 min, about 22 min left"
    assert len(lines) == 12


def test_minutes_are_rounded_to_the_nearest():
    progress, lines, clock = _counter()
    progress.start(200)
    clock.now = 45.0  # 0.75 min so far, and as long again left
    for _ in range(100):
        progress.package_done()

    assert lines == ["pmtriage: 100/200 packages, 1 min, about 1 min left"]


def test_no_line_for_the_remainder_past_the_last_hundred():
    progress, lines, _ = _counter()
    progress.start(250)
    for _ in range(250):
        progress.package_done()

    assert [line.split()[1] for line in lines] == ["100/250", "200/250"]


class Recording:
    """Records what the pipeline told it, and which sources had their case
    evaluations stored each time a package was said done."""

    def __init__(self, store):
        self.store = store
        self.totals = []
        self.decided = []

    def start(self, total):
        self.totals.append(total)

    def package_done(self):
        rows = self.store.case_evaluations(self.store.latest_run_id())
        self.decided.append(sorted({c.source for c in rows}))


def test_the_pipeline_counts_the_selected_packages_once_their_cases_are_decided(tmp_path):
    writer = _writer(tmp_path)
    progress = Recording(writer.store)

    run.run_pipeline(
        store=writer.store,
        reader=live_like_reader(),
        writer=writer,
        excuses_path=EXCUSES,
        packages=["eclib", "brial", "no-such-source"],
        now=lambda: NOW,
        progress=progress,
    )

    assert progress.totals == [2]  # no-such-source is not in the excuses
    assert progress.decided == [["eclib"], ["brial", "eclib"]]


def _cli_run(tmp_path, monkeypatch, *flags):
    """``pmtriage run`` over a pipeline that reports 200 packages, then
    fails so that no summary is needed; returns what it was given."""
    given = {}

    def run_pipeline(**kwargs):
        given.update(kwargs)
        progress = kwargs["progress"]
        if progress is not None:
            progress.start(200)
            for _ in range(200):
                progress.package_done()
        raise run.RunError("pipeline faked")

    monkeypatch.setattr(cli, "LaunchpadReader", live_like_reader)  # never the network
    monkeypatch.setattr(run, "run_pipeline", run_pipeline)
    mapping = tmp_path / "mapping.json"
    mapping.write_text('{"debcrafters-packages": ["eclib"]}')
    state = str(tmp_path / "state")
    argv = ["run", "--state-dir", state, "--excuses", EXCUSES, "--team-mapping", str(mapping)]
    cli.main([*argv, *flags])
    return given


def test_verbose_prints_plain_progress_lines_on_stderr(tmp_path, monkeypatch, capsys):
    _cli_run(tmp_path, monkeypatch, "--verbose")

    out, err = capsys.readouterr()
    assert err.splitlines() == [
        "pmtriage: 100/200 packages, 0 min, about 0 min left",
        "pmtriage: 200/200 packages, 0 min, about 0 min left",
        "pmtriage: pipeline faked",
    ]
    assert "\r" not in err
    assert out == ""


def test_without_verbose_a_run_counts_nothing(tmp_path, monkeypatch, capsys):
    given = _cli_run(tmp_path, monkeypatch)

    assert given["progress"] is None
    assert capsys.readouterr().err == "pmtriage: pipeline faked\n"
