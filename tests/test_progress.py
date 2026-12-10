"""``pmtriage run --verbose``: a progress line every 100 packages evaluated,
with the time so far and an estimate of the time left (journal #35), which
leaves out the time at prompts, and a line when the package loop ends
(journal #36)."""

import pytest

from pmtriage import cli, interactive, run
from pmtriage import writer as writer_module
from pmtriage.progress import LaunchpadPace, Progress

from .fakes import FakeWriteLaunchpad, live_like_reader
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


def _interactive_counter(monkeypatch):
    """A counter over a terminal prompter whose answers take the seconds
    queued in ``answer_times``."""
    lines = []
    clock = Clock()
    answer_times = []

    def slow_input(question):
        clock.now += answer_times.pop(0)
        return "y"

    monkeypatch.setattr(interactive.sys.stdin, "isatty", lambda: False, raising=False)
    monkeypatch.setattr("builtins.input", slow_input)
    prompter = interactive.TerminalPrompter(clock=clock)
    progress = Progress(lines.append, clock=clock, waiting=lambda: prompter.waited)
    return progress, prompter, lines, clock, answer_times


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


def test_the_time_at_prompts_is_said_apart_and_left_out_of_the_time_left(monkeypatch):
    """Run 73 (journal #36): 1,000 of 3,232 packages in 28 min, 14 of them
    at prompts, came out at 63 min left for some 26."""
    progress, prompter, lines, clock, answer_times = _interactive_counter(monkeypatch)
    progress.start(3232)
    for n in range(1000):
        clock.now += 0.84  # 14 min of the machine's time over 1,000 packages
        if n == 400:
            answer_times.append(14 * 60)
            prompter.ask("File this? [y/N] ")
        progress.package_done()

    assert lines[-1] == "pmtriage: 1000/3232 packages, 28 min (14 at prompts), about 31 min left"


def test_prompts_before_the_package_loop_are_not_counted(monkeypatch):
    progress, prompter, lines, clock, answer_times = _interactive_counter(monkeypatch)
    answer_times.append(10 * 60)
    prompter.ask("Finish this recovery? [y/N] ")
    progress.start(200)
    clock.now += 60
    for _ in range(100):
        progress.package_done()

    assert lines == ["pmtriage: 100/200 packages, 1 min (0 at prompts), about 1 min left"]


def test_an_answer_cut_by_ctrl_c_still_counts_as_time_at_prompts(monkeypatch):
    _, prompter, _, clock, _ = _interactive_counter(monkeypatch)

    def interrupted(question):
        clock.now += 30
        raise KeyboardInterrupt

    monkeypatch.setattr("builtins.input", interrupted)
    try:
        prompter.ask("File this? [y/N] ")
    except KeyboardInterrupt:
        pass

    assert prompter.waited == 30


def test_a_line_when_the_package_loop_ends(monkeypatch):
    progress, prompter, lines, clock, answer_times = _interactive_counter(monkeypatch)
    progress.start(3232)
    answer_times.append(27 * 60)
    prompter.ask("File this? [y/N] ")
    clock.now += 27 * 60  # the machine's time
    for _ in range(3232):
        progress.package_done()
    lines.clear()

    progress.loop_done()

    assert lines == [
        "pmtriage: 3232 packages evaluated, 54 min (27 at prompts); "
        "now the close check and update comments"
    ]


def test_without_prompts_the_loop_end_line_gives_the_time_alone():
    progress, lines, clock = _counter()
    progress.start(50)
    clock.now = 120.0
    for _ in range(50):
        progress.package_done()
    progress.loop_done()

    assert lines == [
        "pmtriage: 50 packages evaluated, 2 min; now the close check and update comments"
    ]


class Recording:
    """Records what the pipeline told it, and which sources had their case
    evaluations stored each time a package was said done."""

    def __init__(self, store):
        self.store = store
        self.totals = []
        self.decided = []
        self.loop_ends = 0

    def start(self, total):
        self.totals.append(total)

    def package_done(self):
        rows = self.store.case_evaluations(self.store.latest_run_id())
        self.decided.append(sorted({c.source for c in rows}))

    def loop_done(self):
        assert self.decided and self.loop_ends == 0
        self.loop_ends += 1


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
    assert progress.loop_ends == 1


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
            progress.loop_done()
        raise run.RunError("pipeline faked")

    monkeypatch.setattr(cli, "LaunchpadReader", live_like_reader)  # never the network
    monkeypatch.setattr(run, "run_pipeline", run_pipeline)
    mapping = tmp_path / "mapping.json"
    mapping.write_text('{"debcrafters-packages": ["eclib"]}')
    state = str(tmp_path / "state")
    argv = ["run", "--state-dir", state, "--excuses", EXCUSES, "--team-mapping", str(mapping)]
    cli.main([*argv, *flags])
    return given


def test_newest_and_min_age_reach_the_pipeline(tmp_path, monkeypatch):
    given = _cli_run(tmp_path, monkeypatch, "--newest", "20", "--min-age", "1.5")
    assert (given["newest"], given["min_age"]) == (20, 1.5)


def test_without_newest_a_run_selects_by_age_nothing(tmp_path, monkeypatch):
    given = _cli_run(tmp_path, monkeypatch)
    assert (given["newest"], given["min_age"]) == (None, run.LATE_DAYS)


def test_verbose_prints_plain_progress_lines_on_stderr(tmp_path, monkeypatch, capsys):
    _cli_run(tmp_path, monkeypatch, "--verbose")

    out, err = capsys.readouterr()
    assert err.splitlines() == [
        "pmtriage: 100/200 packages, 0 min, about 0 min left",
        "pmtriage: 200/200 packages, 0 min, about 0 min left",
        "pmtriage: 200 packages evaluated, 0 min; now the close check and update comments",
        "pmtriage: pipeline faked",
    ]
    assert "\r" not in err
    assert out == ""


def test_without_verbose_a_run_counts_nothing(tmp_path, monkeypatch, capsys):
    given = _cli_run(tmp_path, monkeypatch)

    assert given["progress"] is None
    assert capsys.readouterr().err == "pmtriage: pipeline faked\n"


def test_an_interactive_run_says_its_time_at_prompts(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(interactive, "is_terminal", lambda: True)
    # The token check before the first prompt (journal #36): never a real token.
    monkeypatch.setattr(writer_module, "authenticated_client", lambda path: FakeWriteLaunchpad())

    given = _cli_run(tmp_path, monkeypatch, "--verbose", "--interactive")

    assert given["progress"]._waiting() == given["writer"].prompter.waited == 0.0
    err = capsys.readouterr().err.splitlines()
    assert "pmtriage: 100/200 packages, 0 min (0 at prompts), about 0 min left" in err


def test_a_line_after_5_minutes_before_package_100():
    # Run 75 (journal #39): silent for 28 minutes before its 100th package.
    progress, lines, clock = _counter()
    progress.start(4012)
    for _ in range(9):
        clock.now += 30.0
        progress.package_done()
    assert lines == []

    clock.now += 30.0  # 5 min since the start, at the 10th package
    progress.package_done()
    assert lines == ["pmtriage: 10/4012 packages, 5 min, about 2001 min left"]

    for _ in range(89):  # quick ones: the next line is the 100th
        progress.package_done()
    clock.now += 1.0
    progress.package_done()
    assert lines[-1] == "pmtriage: 100/4012 packages, 5 min, about 196 min left"
    assert len(lines) == 2


def test_the_5_minutes_count_from_the_last_line():
    progress, lines, clock = _counter()
    progress.start(1000)
    for _ in range(100):
        progress.package_done()
    clock.now = 299.0
    progress.package_done()
    assert len(lines) == 1  # the 100th's line, at 0 s

    clock.now = 300.0
    progress.package_done()
    assert [line.split()[1] for line in lines] == ["100/1000", "102/1000"]


def _paced_reader(download):
    from pmtriage.lp_read import LaunchpadReader

    lines = []
    clock = Clock()
    reader = LaunchpadReader(
        connect=lambda: None,
        download=lambda url: download(clock, url),
        sleep=lambda s: setattr(clock, "now", clock.now + s),
        pace=LaunchpadPace(lines.append),
        clock=clock,
    )
    return reader, lines, clock


def test_slow_and_retried_reads_give_the_notice_once(monkeypatch):
    monkeypatch.setattr("pmtriage.buildlog.text", lambda data: "")
    calls = []

    def download(clock, url):
        calls.append(url)
        if url == "retried" and calls.count(url) == 1:
            raise TimeoutError("read timed out")
        clock.now += 90.0 if url == "slow" else 1.0
        return b"log"

    reader, lines, _ = _paced_reader(download)
    for url in ["quick", "slow", "quick", "retried", "slow", "slow", "slow", "retried"]:
        reader.build_log(url)

    assert lines == ["pmtriage: Launchpad slow: 2 of the last 5 reads over 30 s, 1 retried"]


def test_the_notice_says_when_launchpad_is_back():
    pace_lines = []
    pace = LaunchpadPace(pace_lines.append)
    for _ in range(3):
        pace.read(45.0, retried=False)
    for _ in range(9):
        pace.read(1.0, retried=False)
    assert len(pace_lines) == 1  # one slow read still in the last 10

    pace.read(1.0, retried=False)
    pace.read(1.0, retried=False)
    assert pace_lines == [
        "pmtriage: Launchpad slow: 3 of the last 3 reads over 30 s, 0 retried",
        "pmtriage: Launchpad back to speed: the last 10 reads quick",
    ]


def test_a_quick_run_gives_no_notice(monkeypatch):
    monkeypatch.setattr("pmtriage.buildlog.text", lambda data: "")

    def download(clock, url):
        clock.now += 29.0
        return b"log"

    reader, lines, _ = _paced_reader(download)
    for _ in range(50):
        reader.build_log("quick")

    assert lines == []


def test_a_read_inside_another_is_part_of_it():
    pace_reads = []

    class Pace:
        def read(self, seconds, *, retried):
            pace_reads.append((seconds, retried))

    from pmtriage.lp_read import LaunchpadReader

    clock = Clock()
    reader = LaunchpadReader(connect=lambda: object(), pace=Pace(), clock=clock)

    def outer():
        clock.now += 10.0
        return reader._read(lambda: "inner", "the inner read")

    assert reader._read(outer, "the outer read") == "inner"
    assert pace_reads == [(10.0, False)]


def test_a_run_says_launchpad_is_slow_without_verbose(tmp_path, monkeypatch, capsys):
    built = {}

    def reader(pace=None):
        built["pace"] = pace
        return live_like_reader()

    monkeypatch.setattr(cli, "LaunchpadReader", reader)
    monkeypatch.setattr(run, "run_pipeline", lambda **kw: _slow(built["pace"]))
    mapping = tmp_path / "mapping.json"
    mapping.write_text('{"debcrafters-packages": ["eclib"]}')
    argv = ["run", "--state-dir", str(tmp_path / "s"), "--excuses", EXCUSES]
    cli.main([*argv, "--team-mapping", str(mapping)])

    assert capsys.readouterr().err.splitlines() == [
        "pmtriage: Launchpad slow: 1 of the last 3 reads over 30 s, 2 retried",
        "pmtriage: pipeline faked",
    ]


def _slow(pace):
    pace.read(31.0, retried=False)
    pace.read(5.0, retried=True)
    pace.read(5.0, retried=True)
    raise run.RunError("pipeline faked")


class _RecordingPace:
    def __init__(self):
        self.reads = []

    def read(self, seconds, *, retried):
        self.reads.append((seconds, retried))


def _api_reader():
    from pmtriage.lp_read import LaunchpadReader

    clock = Clock()
    pace = _RecordingPace()
    reader = LaunchpadReader(
        connect=lambda: object(),
        sleep=lambda s: setattr(clock, "now", clock.now + s),
        pace=pace,
        clock=clock,
    )
    return reader, pace, clock


def test_a_retried_api_read_is_told_as_retried():
    reader, pace, _ = _api_reader()
    attempts = []

    def flaky():
        attempts.append(1)
        if len(attempts) == 1:
            raise TimeoutError("read timed out")
        return "ok"

    assert reader._read(flaky, "a flaky read") == "ok"
    assert pace.reads == [(5.0, True)]


def test_a_read_that_fails_for_good_still_counts():
    from pmtriage.lp_read import LookupFailedError

    reader, pace, _ = _api_reader()

    def broken():
        raise TimeoutError("read timed out")

    with pytest.raises(LookupFailedError):
        reader._read(broken, "a broken read")
    assert pace.reads == [(15.0, True)]  # waits of 5 and 10 s between 3 attempts


def test_a_read_cut_by_ctrl_c_is_not_counted():
    reader, pace, clock = _api_reader()

    def interrupted():
        clock.now += 40.0
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        reader._read(interrupted, "a read cut short")
    assert pace.reads == []
    assert reader._read(lambda: "next", "the next read") == "next"  # watched again
    assert pace.reads == [(0.0, False)]
