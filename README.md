# pmtriage

`pmtriage` is an agentic command-line tool for triaging Ubuntu source
packages stuck in proposed-migration.  For one package, or for the packages in
one team worklist, it gathers the proposed-migration and Launchpad evidence,
classifies why the package is blocked, and records a concrete proposed action.

It is propose-only.  The model never writes to Launchpad directly.  Write
operations are represented as structured data, shown to a human at a gate, and
then replayed by deterministic Python only if approved.

The project is written by Sébastien Bacher (Canonical, Ubuntu Desktop).  The
long-term direction is a service that files `update-excuse` bugs, updates
existing bugs with findings, and notifies Mattermost; today it is a manually
run CLI with a human gate on every write.

## How it works

The core contract is:

```text
gather facts → classify → propose action (+report) → human gate → execute
```

As much as possible is decided by deterministic Python.  The scripts fetch the
full proposed-migration excuses data, query Launchpad where needed, build
`reports/<pkg>/facts.yaml`, fetch deeper per-case facts such as `builds.yaml`,
and dispatch only the judgement that still needs model reasoning to an
opencode-driven agent skill.

The interface between those worlds is file-based:

- `reports/<pkg>/facts.yaml` and, for build cases, `builds.yaml` are the
  deterministic evidence.
- `reports/<pkg>/report.md` is the human-readable reasoning.
- `reports/<pkg>/action.yaml` is the structured, op-based proposal that can be
  validated and replayed.

The agent reads `skills/orchestrator.md` plus the selected `skills/*/SKILL.md` file.  The
executor reads only `action.yaml` and uses `launchpadlib` for approved writes.

## Quick start

The usual development environment needs Python 3, `python3-yaml`, `pytest`,
`ruff`, `curl`, `git`, `xz-utils`, `opencode`, and `lpcli` on `PATH` for the
agent's Launchpad lookups.  `python3-launchpadlib` is needed for Launchpad
reads and for `pmtriage execute` to perform approved writes.  In the sandbox
VM, see `doc/SANDBOX.md` for the concrete package list.

```sh
git clone <repo-url> pmtriage
cd pmtriage
export PATH="$HOME/.cargo/bin:$PATH"   # if lpcli is installed there
make all
```

Common commands, as reported by the CLI help:

```sh
./pmtriage <name>              # triage a source package or team name
./pmtriage <name> -v           # print progress to stderr
./pmtriage <name> -f           # re-run even if report+action are fresh
./pmtriage <name> --refresh    # force re-download of the excuses cache
./pmtriage <name> --recheck-bugs
./pmtriage <name> --model <model>
./pmtriage <name> --patch-model <model>

./pmtriage corpus              # list committed fixtures
./pmtriage corpus --promote <pkg> --note "why this fixture matters"
./pmtriage corpus --bless      # re-record generated expected.yaml files
./pmtriage corpus --verdict <fixture> --op <op> [--agreed|--disagreed]

./pmtriage metrics             # report run history and archive snapshots
./pmtriage metrics --snapshot  # record what is stuck in proposed now
./pmtriage metrics --export <dir>
```

`./pmtriage <name>` auto-detects teams using the package-team mapping.  If
`<name>` is a team, it triages that team's packages that are currently in
proposed; otherwise it treats the name as a source package.

`./pmtriage execute <name>` replays a recorded `action.yaml` after a human
gate.  Do not use it casually: it is the command that can write to Launchpad.

## Cases handled

| Case | Skill / owner | Typical result |
|---|---|---|
| `bug-already-linked` | `investigate-bug-already-linked` | `skip`, unless recheck evidence says the linked bug is stale |
| `dependencies-only` | `investigate-dependencies-only` | `nothing-to-do` |
| `ftbfs` | `investigate-ftbfs` plus `debug-build` | bug proposal only for a regressing candidate build failure |
| `debug-build` | `debug-build` | deeper FTBFS diagnosis, existing fix search, optional debdiff metadata |
| `nbs` | `investigate-nbs` | archive-admin NBS removal bug proposal |
| `arch-restriction-nbs` | `investigate-arch-restriction-nbs` | archive-admin stale-binary removal bug proposal |
| `autopkgtest` | `investigate-autopkgtest` | grouped by trigger source; bug or no-op based on log diagnosis |
| `mir` | `report-mir` | MIR bug proposal subscribed to `ubuntu-mir` |
| `unsatisfiable-dep` | `investigate-unsatisfiable-dep` | dependency investigation proposal/no-op, depending on evidence |
| `debian-removal` | `investigate-debian-removal` | removal bug for `ubuntu-archive` when Debian dropped the package; supersedes other bug proposals |

The dispatcher may also resolve some findings without invoking the model, for
example regressions already superseded by later passing autopkgtest results.
Unknown or unrouted shapes should be reported honestly rather than guessed.

## Output and disposable state

Per-package output lives under `reports/<pkg>/`:

- `facts.yaml` — deterministic base facts.
- `builds.yaml` — deeper build facts for missing-build cases.
- `debug_build.yaml` — optional FTBFS diagnosis from the debug-build skill.
- `report.md` — human-readable classification and reasoning.
- `action.yaml` — structured proposal, such as `skip`, `nothing-to-do`,
  `file-bug`, or `retry-build`.

`reports/` is gitignored and disposable.  Proposed-migration state moves
quickly; durable examples belong in `corpus/`, not in `reports/`.

## Metrics

`./pmtriage metrics` reads append-only JSONL records from
`~/.cache/pmtriage/metrics/` unless `PMTRIAGE_METRICS_DIR` overrides it.
`runs.jsonl` records triage and human-gate events; `population.jsonl` records
archive-wide snapshots from `./pmtriage metrics --snapshot`.

This data is not regenerable.  Before destroying a disposable sandbox VM, run
`./pmtriage metrics --export <dir>`.  Repeated exports are intended to
accumulate rather than clobber earlier history.

## Development

Use the Makefile entry points:

```sh
make all     # ruff check scripts/ tests/ pmtriage; python3 -m pytest tests/ -q
make lint
make test
make corpus  # same as ./pmtriage corpus
make bless   # re-record corpus expected.yaml files; review the diff
```

The committed fixture corpus is under `corpus/<pkg>_<version>/`.  Each fixture
freezes real `facts.yaml`/`builds.yaml` inputs and generated `expected.yaml`
dispatch output; some also carry a human `verdict.yaml` reference that is not
regenerated by `--bless`.

At the time this README was added, `make all` passed with 395 pytest tests and
ruff clean.

## Project status

The tool is working and useful for manual triage.  It is not autonomous, it has
known open issues around agent-output parsing, multi-reason reduction, and
agent safeguards, and it should be run with the sandbox guidance in mind for
real work.  Every Launchpad write remains behind a human gate.

## Where to read next

| Question | Read |
|---|---|
| What is the current state, how do I resume, and what are the gotchas? | `CONTEXT.md` |
| What problem is this solving, and what is deliberately out of scope? | `PRD.md` |
| What is the living architecture and phase history? | `plan.md` |
| What rules must the orchestrator follow for one package? | `skills/orchestrator.md` |
| Why are findings grouped by trigger source, and why is `reports/` disposable? | `doc/design_journal.md` entry #1 |
| What is the current security/sandbox gap? | `doc/design_journal.md` entry #2 and `doc/SANDBOX.md` |
| Why did the first real run produce a wrong verdict? | `doc/design_journal.md` entry #3 |
| Why is `action.yaml` the model-portability interface? | `doc/design_journal.md` entry #4 |
| What do metrics record, and why are they outside the repo? | `doc/design_journal.md` entry #5 |
| How do I run it inside a disposable multipass VM? | `doc/SANDBOX.md` |
| How do I add or adjust a triage case? | `skills/<case>/SKILL.md` plus `scripts/pmtriage_lib/orchestrator.py` |
