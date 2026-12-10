"""Command line: ``pmtriage run``, ``summary``, ``review`` and ``report``."""

from __future__ import annotations

import argparse
import math
import os
import sys
import time

from . import excuses, fetch, interactive, policy, report, review, run, summary, teams
from .lp_read import LaunchpadReader, LookupFailedError
from .progress import LaunchpadPace, Progress
from .store import LockHeldError, Store, StoreError, default_state_dir, run_lock
from .writer import Writer, WriterError

#: Said when a run is interrupted: what stopping it left behind.
STOPPED = "stopped; answers given are recorded, a write in progress is finished at the next run"

DEFAULT_POLICY = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "policy.toml"
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pmtriage", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    run_p = sub.add_parser("run", help="evaluate every package in -proposed")
    mode = run_p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", dest="mode", action="store_const", const="dry-run")
    mode.add_argument("--interactive", dest="mode", action="store_const", const="interactive")
    mode.add_argument("--unattended", dest="mode", action="store_const", const="unattended")
    run_p.set_defaults(mode="dry-run")
    run_p.add_argument("--policy", default=DEFAULT_POLICY, help="policy table (TOML)")
    run_p.add_argument("--state-dir", help="state directory")
    run_p.add_argument("--excuses", help="read this excuses file instead of downloading")
    run_p.add_argument("--team-mapping", help="read this team mapping instead of downloading")
    run_p.add_argument("--package", action="append", help="evaluate only this source")
    run_p.add_argument(
        "--newest",
        type=int,
        metavar="N",
        help="evaluate only the N youngest late entries (current-age over --min-age days)",
    )
    run_p.add_argument(
        "--min-age",
        type=float,
        metavar="DAYS",
        help=f"--newest's floor in days (default: {run.LATE_DAYS:g})",
    )
    run_p.add_argument(
        "--verbose",
        action="store_true",
        help="print a progress line on stderr every 100 packages evaluated or 5 minutes",
    )
    run_p.add_argument(
        "--crash-after-create",
        action="store_true",
        help="fault injection, with --interactive only: stop the process right after "
        "Launchpad returns the first new bug, before its number is recorded",
    )
    run_p.add_argument(
        "--credentials",
        help="Launchpad write credentials, read only by an interactive run, before "
        "its first prompt, or when a real write is due "
        "(default: $PMTRIAGE_LP_CREDENTIALS or ~/.cache/pmtriage/credentials)",
    )

    sum_p = sub.add_parser("summary", help="print a run's summary from the store")
    sum_p.add_argument("--run", type=int, help="run id (default: the latest)")
    sum_p.add_argument("--state-dir", help="state directory")

    rev_p = sub.add_parser(
        "review", help="judge a sample of the latest run; records annotations only"
    )
    rev_p.add_argument(
        "--bucket", action="append", choices=review.BUCKETS, help="only this bucket"
    )
    rev_p.add_argument("--count", type=int, default=review.DEFAULT_COUNT, help="items per bucket")
    rev_p.add_argument("--state-dir", help="state directory")

    rep_p = sub.add_parser("report", help="read-only figures: accuracy or promotion")
    rep_p.add_argument("view", choices=("accuracy", "promotion"))
    rep_p.add_argument(
        "--runs",
        type=int,
        default=report.DEFAULT_RUNS,
        help="promotion: runs shown per case and write kind",
    )
    rep_p.add_argument("--state-dir", help="state directory")
    return parser


def _refused(args: argparse.Namespace) -> str | None:
    """A run flag combination refused before any work, even the lock."""
    if args.crash_after_create and args.mode != "interactive":
        # So an unattended run can never crash itself on purpose.
        return "--crash-after-create needs --interactive"
    if args.newest is not None and args.newest < 1:
        return "--newest must be at least 1"
    if args.newest is not None and args.package:
        return "--newest and --package select differently: give one"
    if args.min_age is not None and args.newest is None:
        return "--min-age needs --newest"
    if args.min_age is not None and not (math.isfinite(args.min_age) and args.min_age >= 0):
        return "--min-age must be a number of days, 0 or more"
    if args.mode == "interactive" and not interactive.is_terminal():
        return "--interactive needs a terminal: every write waits for [y/N]"
    return None


def _run(args: argparse.Namespace) -> int:
    refused = _refused(args)
    if refused is not None:
        print(f"pmtriage: {refused}", file=sys.stderr)
        return 2
    # The lock comes next: a run skipped because another holds it reports
    # that, whatever else is wrong with its arguments.
    state_dir = args.state_dir or default_state_dir()
    try:
        with run_lock(state_dir):
            return _locked_run(args, state_dir)
    except (KeyboardInterrupt, EOFError):
        # Ctrl-C anywhere, or end of input at a prompt (journal #35): every
        # decision made is stored, and a write in progress is an intent the
        # next run finishes. No answer is guessed.
        print(f"\npmtriage: {STOPPED}", file=sys.stderr)
        return 1
    except LockHeldError as exc:
        print(f"pmtriage: run skipped: {exc}", file=sys.stderr)
        return 3
    except StoreError as exc:
        print(f"pmtriage: {exc}", file=sys.stderr)
        return 1


def _team_mapping(path: str | None) -> teams.TeamMapping | None:
    """The mapping, or None when the read failed: team-scoped cases are
    then ``lookup-failed`` and the rest of the run goes on (ticket 05)."""
    try:
        if path is not None:
            return teams.load(path)
        print(f"downloading {teams.TEAM_MAPPING_URL}", file=sys.stderr)
        return teams.download()
    except teams.TeamMappingError as exc:
        print(f"pmtriage: team-scoped cases are lookup-failed: {exc}", file=sys.stderr)
        return None


def _locked_run(args: argparse.Namespace, state_dir: str) -> int:
    try:
        pol = policy.load(args.policy)
        mapping = _team_mapping(args.team_mapping)
        if mapping is not None:
            pol.check_teams(mapping)
    except policy.PolicyError as exc:
        print(f"pmtriage: invalid policy: {exc}", file=sys.stderr)
        return 2
    store = Store.open(state_dir)
    prompter = (
        interactive.TerminalPrompter(stop_notice=True) if args.mode == "interactive" else None
    )
    writer = Writer(
        args.mode,
        pol,
        state_dir=state_dir,
        team_mapping=mapping,
        store=store,
        credentials=args.credentials,
        prompter=prompter,
        crash_after_create=args.crash_after_create,
    )
    excuses_path = args.excuses
    if excuses_path is None:
        excuses_path = os.path.join(state_dir, "update_excuses.yaml")
        print(f"downloading {excuses.EXCUSES_URL}", file=sys.stderr)
        try:
            excuses.download(excuses_path)
        except fetch.FetchError as exc:
            print(f"pmtriage: {exc}", file=sys.stderr)
            return 1
    if args.mode == "interactive":
        # Before the first prompt, so an expired token stops the run here
        # and not at the first yes (journal #36). Dry runs never touch it.
        try:
            print(f"pmtriage: writing as {writer.check_token()}", file=sys.stderr)
        except WriterError as exc:
            print(f"pmtriage: {exc}", file=sys.stderr)
            return 1
        except LookupFailedError as exc:
            # As a failed write connection (slice 18a): each write tries again.
            print(f"pmtriage: the Launchpad token is not checked: {exc}", file=sys.stderr)
    # Always on, --verbose or not: a run that looks hung says why (journal #39).
    reader = LaunchpadReader(pace=LaunchpadPace(_stderr_line))
    started = time.monotonic()
    try:
        run_id = run.run_pipeline(
            store=store,
            reader=reader,
            writer=writer,
            excuses_path=excuses_path,
            packages=args.package,
            newest=args.newest,
            min_age=run.LATE_DAYS if args.min_age is None else args.min_age,
            progress=_progress(args, prompter),
        )
    except (excuses.ExcusesError, run.RunError, WriterError) as exc:
        print(f"pmtriage: {exc}", file=sys.stderr)
        return 1
    elapsed = time.monotonic() - started
    print(
        f"pmtriage: {reader.http_requests} Launchpad HTTP requests after connecting"
        f" in {elapsed:.0f} s",
        file=sys.stderr,
    )
    print(summary.render(summary.load(store, run_id)), end="")
    return 0


def _progress(
    args: argparse.Namespace, prompter: interactive.TerminalPrompter | None
) -> Progress | None:
    """``--verbose``'s counter; in an interactive run, it leaves the time
    at prompts out of the time left (journal #36)."""
    if not args.verbose:
        return None
    if prompter is None:
        return Progress(_stderr_line)
    return Progress(_stderr_line, waiting=lambda: prompter.waited)


def _stderr_line(line: str) -> None:
    print(line, file=sys.stderr, flush=True)


def _summary(args: argparse.Namespace) -> int:
    try:
        store = Store.open(args.state_dir or default_state_dir())
        print(summary.render(summary.load(store, args.run)), end="")
    except StoreError as exc:
        print(f"pmtriage: {exc}", file=sys.stderr)
        return 1
    return 0


def _review(args: argparse.Namespace) -> int:
    """Never builds a Launchpad client: annotations are its only writes,
    which WAL mode allows during a run."""
    if args.count < 1:
        print("pmtriage: --count must be at least 1", file=sys.stderr)
        return 2
    if not interactive.is_terminal():
        # Piped input must never pass for a person's answer.
        print("pmtriage: review needs a terminal: every item waits for an answer", file=sys.stderr)
        return 2
    try:
        store = Store.open(args.state_dir or default_state_dir())
        run_id = store.latest_run_id()
        if run_id is None:
            raise StoreError("no run recorded yet")
        try:
            result = review.review(
                store,
                review.TerminalPrompter(),
                run_id=run_id,
                buckets=args.bucket or review.BUCKETS,
                count=args.count,
            )
        except (EOFError, KeyboardInterrupt):
            # Every answer given is already recorded.
            print("\npmtriage: review stopped; answers given are recorded", file=sys.stderr)
            return 1
        print(review.render_result(result, run_id), end="")
    except StoreError as exc:
        print(f"pmtriage: {exc}", file=sys.stderr)
        return 1
    return 0


def _report(args: argparse.Namespace) -> int:
    """Read-only: opens the store without migrating it, so it works during a run."""
    if args.runs < 1:
        print("pmtriage: --runs must be at least 1", file=sys.stderr)
        return 2
    try:
        store = Store.open_read_only(args.state_dir or default_state_dir())
        try:
            if args.view == "accuracy":
                text = report.render_accuracy(report.accuracy(store))
            else:
                groups = report.promotion(store, runs=args.runs)
                text = report.render_promotion(groups, runs=args.runs)
        finally:
            store.close()
    except StoreError as exc:
        print(f"pmtriage: {exc}", file=sys.stderr)
        return 1
    print(text, end="")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "run":
        return _run(args)
    if args.command == "review":
        return _review(args)
    if args.command == "report":
        return _report(args)
    return _summary(args)
