# pmtriage — Session Handoff / Context

Living handoff so a future session (or person) can resume quickly. The authoritative
design lives in `plan.md` (engineering view) and `PRD.md` (user-story/decision view);
this file is the **current-state snapshot + next steps**.

_Last updated: 2026-06-19._

---

## What pmtriage is

An agentic CLI that helps an Ubuntu packaging team triage packages stuck in
**proposed-migration**. Deterministic Python gathers "base facts" from the
proposed-migration excuses data + Launchpad; an LLM orchestrator (**opencode**)
classifies each blockage against a markdown **playbook** and writes a human-readable
`report.md` plus a structured, replayable `action.yaml`. Nothing is written to Launchpad
without a human gate.

## Status: Phase 1 COMPLETE ✅

The end-to-end thin slice is built, tested, and **proven on the real `acl` package with a
real LLM**:

1. `./pmtriage package acl` → deterministic prep wrote `reports/acl/facts.yaml`
   (live `devel-series` = `stonking`, candidate `2.3.2-3`, missing builds on all arches,
   linked bug `2138215`).
2. opencode read the facts + playbook, classified it **`bug-already-linked`**, correctly
   applied the *outdated linked bug* rule (bug is 122 days old, no mention flags) and chose
   **`op: nothing-to-do` with a human-review flag** instead of silently skipping — exactly
   the "hidden work behind a stale bug" guard we designed.
3. It wrote `reports/acl/report.md` + `reports/acl/action.yaml`.
4. `./pmtriage execute acl` replayed the action cleanly (no write needed).

`make all` is green: **ruff + 26 pytest tests**.

## How to run

```sh
cd pmtriage
export PATH="$HOME/.cargo/bin:$PATH"   # only needed so the agent can reach lpcli
./pmtriage package <name>      # triage one package (NOT team-scoped; first match in report)
./pmtriage team <team-name>    # triage every blocked package for a team
./pmtriage execute <name>      # replay reports/<name>/action.yaml
./pmtriage package <name> -v   # -v/--verbose: print progress to stderr (any subcommand)
./pmtriage package <name> -f   # -f/--force: re-run even if results are up to date
make all                       # ruff + pytest
```

Devel series is queried live from Launchpad (anonymous read). opencode's model is set in
**opencode's own config** (not in this repo) — keep it on a capable model; a too-small
local model stalls.

## Key design decisions (already settled — don't relitigate)

- **launchpadlib for the deterministic scripts** (reads now, approved writes later, incl.
  `pmtriage execute`). **`lpcli` is the LLM agent's tool only** — on PATH, invoked by
  opencode for deeper Launchpad work; the Python never shells out to it. (Upstream lpcli
  has no JSON output; the user may file a feature request — we will not patch it.)
- **`action.yaml` is structured/op-based** (`op: skip` / `nothing-to-do` / `file-bug` …),
  not free text, so `execute` can replay it deterministically.
- **No config file, no env vars** (removed `PMTRIAGE_OPENCODE` / `PMTRIAGE_LPCLI`): single
  run environment (dev box now, Workshop container later — both have opencode + lpcli).
- **`package <name>` is not team-scoped.** A package's blockage data is byte-identical
  across teams (verified: 14/304 appear under multiple teams, identical entries), so we take
  the first matching `package-in-proposed` entry anywhere via
  `excuses.find_package_anywhere`. **Team is only the worklist selector for the `team`
  subcommand and is NOT a base fact.**
- **`--recheck-bugs`** (layered): default skips `bug-already-linked`; with the flag we
  attach deterministic evidence (bug title, description excerpt, `mentions-candidate-version`
  / `mentions-devel-series` flags) and let the agent judge if the linked bug is **outdated**
  (the team's chosen word, not "stale"). Bug-dedupe must target the Ubuntu source-package
  bug space: `https://launchpad.net/ubuntu/+source/<pkg>/+bugs`.
- Devel series name (`stonking` today) is **never hardcoded** — substituted from the LP
  query so tags become `<series> update-excuse`.

## Layout / where things live

- `pmtriage` — main CLI (`package` / `team` / `execute`).
- `scripts/pmtriage_lib/` — `config`, `excuses` (YAML loader + finders), `launchpad`
  (launchpadlib reads), `facts` (base-facts builder), `fetch` (excuses cache), `prep`
  (excuses+LP → `facts.yaml`), `actions` (op-based executor), `orchestrator` (opencode call),
  `status` (opt-in `-v` progress reporter).
- `scripts/{fetch_excuses,build_facts,list_team_packages}.py` — thin CLI wrappers.
- `playbook/` — `rules.md` (cross-cutting), `bug-already-linked.md`, `dependencies-only.md`.
- `AGENTS.md` — opencode orchestrator standing instructions.
- `tests/` — fixture-driven (`fixtures/excuses_sample.yaml`); launchpadlib + executor stubbed,
  so **no real Launchpad calls in tests**. The LLM step is intentionally untested.
- `data/` (excuses cache) and `reports/<pkg>/` (facts/report/action) are **gitignored**.

## Notes / gotchas

- **Nothing is committed yet** — the whole tree is untracked in git. A future session may
  want to make the first commit (remember the Co-authored-by trailer).
- The parent-dir `../list_team_packages.py` and `../update_excuses_by_team.yaml` are the
  user's personal experiment scratch copies — **leave them alone** (intentionally not the
  repo's source of truth; the repo has its own copies under `scripts/` and `data/`).
- opencode model config is external to this repo; a slow/small local model will stall the
  run (we hit this once — switching models fixed it).
- lpcli is installed at `~/.cargo/bin` and is **anonymous (not authenticated)** — fine for
  Phase 1's read-only / no-write cases.

## Excuses YAML caching

The ~40 MB excuses YAML is **cached, not re-downloaded every run.** On each
`package`/`team` invocation `fetch.ensure_fresh()` reuses the local `data/` copy if it
exists, is non-empty, and is **younger than 6 h** (default `--max-age-hours 6.0`);
otherwise it re-downloads. Download is atomic (`.tmp` → `os.replace`), so an interrupted
fetch can't corrupt the cache.

- Force a fresh pull: `./pmtriage package <name> --refresh` (or tune `--max-age-hours`).
- Upstream proposed-migration data updates a few times a day, so 6 h is a sane default;
  use `--refresh` when you want the very latest before a run.
- Reusing one snapshot per session is also what keeps cross-team data consistent within a run.

## Skip-if-fresh (analysis caching)

Re-running `package`/`team` on an already-triaged package **skips the work** when
`reports/<pkg>/report.md` **and** `action.yaml` both exist and are newer than every
**input** — the excuses cache *and* the `playbook/*.md` files (classification depends on
both). Implemented in `prep.outputs_up_to_date()`, checked in the CLI's `_triage_one`
before prep/opencode. Override with **`-f`/`--force`**. So editing a playbook rule
correctly invalidates cached results and forces a re-triage on the next run.

## Next steps — Phase 2+ (one deep-dive session per hard case)

Order (subject to change as we learn):
1. **FTBFS** — most scriptable, clear bug-filing payoff. Likely first deep dive: design the
   evidence-gathering (build logs), an error-signature matcher (cheap deterministic tier),
   and the `file-bug` action payload (tag, subscribers e.g. `ubuntu-archive` for some cases).
2. **autopkgtest regressions** — classifier ladder.
3. Dropped-architecture, `main`-depends-on-`universe` / MIR, then new cases as encountered.

Deferred (see `plan.md` "Open / deferred topics"): whole-`team` run batching/parallelism;
error handling when a gather script can't fetch; exact mechanics of the agent proposing new
playbook signatures back into the scripts; report templates for dropped-arch / other filings.

## Wishlist / small UX improvements

- **`-v` / verbose status mode — DONE (2026-06-19).** All three subcommands accept
  `-v`/`--verbose`, printing timestamped progress to stderr (`[pmtriage +N.Ns] …`):
  cache hit/miss + download size, excuses load, package found, devel-series query,
  facts written, opencode dispatch/finish, and per-package start/done. Default stays
  quiet. Implemented via `scripts/pmtriage_lib/status.py` (`Status` callable; disabled
  instances are no-ops; `None` accepted everywhere), threaded through `fetch`/`prep`/
  `orchestrator` and the CLI. (The verbose output originally revealed loading the 40 MB
  YAML took ~20 s; switching the excuses parser to libyaml's `yaml.CSafeLoader` cut that
  to ~3 s. The Workshop runs an Ubuntu base where libyaml is always present, so no
  pure-Python fallback is kept.)
