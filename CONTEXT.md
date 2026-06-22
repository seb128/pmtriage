# pmtriage — Session Handoff / Context

Living handoff so a future session (or person) can resume quickly. The authoritative
design lives in `plan.md` (engineering view) and `PRD.md` (user-story/decision view);
this file is the **current-state snapshot + next steps**.

_Last updated: 2026-06-20._

---

## What pmtriage is

An agentic CLI that helps an Ubuntu packaging team triage packages stuck in
**proposed-migration**. Deterministic Python gathers "base facts" from the
proposed-migration excuses data + Launchpad; an LLM orchestrator (**opencode**)
classifies each blockage against a markdown **playbook** and writes a human-readable
`report.md` plus a structured, replayable `action.yaml`. Nothing is written to Launchpad
without a human gate.

## Status: Phase 2 (FTBFS) — FUNCTIONALLY COMPLETE, ready to commit ✅🚧

Phase 1 (foundation + the two trivial cases) is **complete** (see history below).
Phase 2 is the **FTBFS deep dive**. The deterministic slice is **built, tested,
and wired end-to-end** (`make all` green: ruff + **73 pytest tests**, up from 26),
and has been **validated end-to-end on three real packages** with the **premium**
orchestrator model (`github-copilot/claude-sonnet-4.6`; the local 4B was too weak —
decision: design for a working model, not around a broken one):

- **acl** → `op: skip` — bug 2138215 carries a `stonking` series *task*, surfaced
  deterministically as `targets-devel-series: true` (no LLM dedupe needed).
- **bubblewrap** → `op: file-bug` — a genuine `compiler-error` FTBFS on ppc64el only
  (title names the arch); `pmtriage execute` validates the payload and reports the
  writer is a gated follow-up (no write).
- **libchewing** → `op: nothing-to-do` — a `Failed to build` whose real cause is an
  **unmet build-dependency** (`cargo`), gated out of file-bug; `blocked-build-deps:
  [cargo]` recorded.

Remaining before Phase 2 is "done": **commit**, plus the two intentionally-deferred
pieces (LLM build-log sub-agent + the authenticated write path) and the agreed
**build-dependency-wait watcher** backlog feature (below).

### Two design improvements this session (found via live validation; implemented + tested)
1. **Recheck enrichment — authoritative series-task signal.** The deterministic
   recheck only text-matched the bug *description* (the acl description predates the
   series, so both `mentions-*` flags were false) — it missed the real signal. Now
   `facts._recheck_evidence` records **`targets-devel-series`** + **`series-tasks`**
   (package-filtered, deduped) from the linked bug's Launchpad *bug tasks*
   (`launchpad.BugSummary.series_tasks`, via `_extract_series_tasks` / `_parse_target`).
   `rules.md` + `bug-already-linked.md`: a task targeting the devel series **outranks**
   the text flags → skip. Model-independent.
2. **Unmet-build-dependency gating.** A regressing `Failed to build` whose log shows
   `Depends: <x> but it is not going to be installed` is **not** a code FTBFS — it is
   waiting on an uninstallable build-dep. `buildlog.NON_CODE_FTBFS_LABELS` +
   `extract_unmet_build_deps`; `prep.write_builds` sets
   `classification.reportable-ftbfs` + `blocked-build-deps`; `ftbfs.md` decision
   **step 0** routes it to **nothing-to-do** (naming the blocking dep), never file-bug.

### BACKLOG (agreed, not this session): build-dependency-wait watcher
Be smart about the unmet-build-dep case instead of just waiting: (1) record the
blocking dep(s) — *done* (`blocked-build-deps`); (2) optionally verify reproduction in
a container (schroot/lxd; qemu for foreign arches) mirroring the build pocket
(release+proposed) and arch; (3) a background job (e.g. daily) that re-checks
installability over time — really tracking whether the blocking dep migrated/rebuilt
(ties into NBS + dependencies-only; the dep may itself be FTBFS/NBS — trace the chain);
(4) when it clears, propose a **new gated `op: retry-build`** (Launchpad build
give-back) — recorded propose-only, human approves, executor performs it.

### Earlier validation findings (session 2, acl) — all FIXED
1. **Matcher was dead code.** `buildlog.py` (the deterministic error-signature
   matcher) was wired into *nothing* — only used by tests — so its diagnosis never
   reached the bug body. **Fixed:** added `buildlog.diagnose_failures()` (runs the
   matcher over the regressing arches' logs, returns a headline + per-arch block);
   `prep.write_builds` now records `classification.diagnosis` in `builds.yaml` when
   `sub-verdict == ftbfs`. `ftbfs.md` updated so the agent **uses that label
   verbatim** instead of inventing one. Live-checked on acl → all 7 arches
   `testsuite-failure` (0.8), evidence = the `dh_auto_test` line.
2. **Stale playbook line.** `rules.md` still said `op: file-bug` "arrives in later
   phases" (Phase-1 text) — it literally told the orchestrator file-bug was
   unavailable, so the weak model fell back to `nothing-to-do`. **Fixed:** the op
   list now includes `file-bug` (propose-only).
3. **Outdated-linked-bug rule dead-ended.** It said "needs human review" but never
   told the agent to *proceed* to classify the underlying blockage. **Fixed:** now
   "flag for human review **and** proceed to the case's real action" (the review
   note rides along with e.g. the FTBFS `file-bug`). After the fix the (local 4B)
   re-run did the `lpcli` dedupe search, judged bug 2138215 outdated, and proposed
   `op: file-bug` correctly.

**Model decision:** the local 4B (`Qwen3.5-4B-GGUF`) also *garbled* the armhf
buildlog URL when transcribing `builds.yaml` → `action.yaml` (the source fact was
correct). Rather than add defensive deterministic URL-templating, we **switch the
orchestrator to a premium online model** — design for a working model, not around
a broken one. The stale `report.md`/`action.yaml` for acl are from the 4B run;
editing the playbook invalidates the skip-if-fresh cache, so the next run
regenerates them.

### What's built this session (FTBFS)
- **`scripts/pmtriage_lib/builds.py`** — deep-facts gatherer + pure classifier.
  `get_builds(pkg, version)` reads per-arch Launchpad build records via
  `launchpadlib` (injectable client for tests). `classify_builds(candidate,
  missing_arches, release)` returns a `sub-verdict`. **Key domain facts learned:**
  - `missingbuild` in the excuses is **ambiguous** — the same excuse line covers a
    real FTBFS, an NBS, and a still-building package. **Only the candidate's actual
    Launchpad `buildstate` disambiguates them.** (`acl 2.3.2-3` IS a genuine FTBFS.)
  - Only **`Failed to build`** is a reportable FTBFS. The look-alikes are split out:
    `Failed to upload` = packaging problem (needs the *upload* log, own case),
    `Chroot problem` = infra flake (**retry**, don't report), `Needs/Currently
    building` = transient, all-built-but-binary-missing = **NBS** (archive-admin
    removal, own case), `Dependency wait`, `Build for superseded Source`.
  - **Regression check vs the release pocket:** an arch that *already* failed to
    build with the current version and still fails is **not a regression** — mention
    it, don't file. So prep fetches builds for **both** candidate and release
    versions; `classify_builds` splits `regressions` (reportable) from
    `pre-existing-failures` (mention only). Sub-verdict `ftbfs` needs a regression;
    all-pre-existing → `ftbfs-not-regression` (nothing-to-do).
- **`scripts/pmtriage_lib/buildlog.py`** — deterministic error-signature matcher
  (escalation-ladder tier 1): `fetch_log`/`trim`/`classify_log` with an ordered
  regex `SIGNATURES` table (testsuite-failure, unmet-build-dependency,
  dpkg-gensymbols-mismatch, dh-missing-files, missing-library-or-header,
  configure-error, compiler-error). `trim` is **teardown-aware** (windows around
  the failure *conclusion*, dropping launchpad-buildd teardown noise that trails
  the real error). `diagnose_failures(buildlog_urls, arches)` runs the matcher over
  the regressing arches and returns a headline (strongest match) + `per-arch`
  block. `unknown` is the cue to escalate to the LLM.
- **`prep.write_builds`** — when `missingbuild` is in `reasons`, gathers candidate
  + release builds and writes **`reports/<pkg>/builds.yaml`** (per-arch records +
  `classification`). When `sub-verdict == ftbfs` it also records a
  `classification.diagnosis` block (the deterministic matcher's verdict). Called
  from `write_facts`; failures are surfaced, not fatal.
- **`actions.py`** — `validate_action()` checks write-op payload shape
  (`file-bug` requires `target`/`title`/`body`/`tags`); `execute_action` validates
  before any write. Without an authenticated writer a `file-bug` raises a clear
  "recorded but not executed (gated follow-up)" — strictly **propose-only**.
- **`playbook/ftbfs.md`** — full case doc: signature, precedence (linked-bug skip
  wins), the build-state taxonomy, the regression check, decision logic, and the
  `op: file-bug` action template (tags `<devel-series> update-excuses ftbfs`;
  title only names arches when failure is arch-specific).
- **`AGENTS.md`** updated: FTBFS in scope, `builds.yaml` deep fact, `lpcli` dedupe.
- Tests (73 total, all stubbed — no real Launchpad): `tests/test_builds.py`,
  `tests/test_buildlog.py`, `tests/test_launchpad.py` (series-task parsing),
  `tests/test_prep.py` (reportable-ftbfs / blocked-build-deps gating), plus
  `targets-devel-series` cases in `test_facts.py` and file-bug validation in
  `tests/test_actions.py`.

### Deferred (intentional, agreed) — pick up next
- **End-to-end validation** on real packages: `acl` (with `--recheck-bugs`, to
  exercise the linked-bug→outdated→FTBFS precedence handoff) **and** a fresh clean
  FTBFS with no linked bug (to exercise the `file-bug` path directly). Needs a
  live run (opencode + Launchpad reads).
- **Build-log diagnosis sub-agent** (LLM fallback on matcher `unknown`): only
  *documented* in `ftbfs.md`; implement once real matcher gaps appear.
- **Authenticated `launchpadlib` `file-bug` writer** (the real bug-creation write):
  gated follow-up. This session records + validates the payload and has `execute`
  recognize it, but does not file.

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
  (launchpadlib reads), `facts` (base-facts builder), `builds` (per-arch build-records
  gatherer + FTBFS/NBS/regression classifier), `buildlog` (deterministic error-signature
  matcher), `fetch` (excuses cache), `prep` (excuses+LP → `facts.yaml`, and `builds.yaml`
  when `missingbuild`), `actions` (op-based executor + payload validation), `orchestrator`
  (opencode call), `status` (opt-in `-v` progress reporter).
- `scripts/{fetch_excuses,build_facts,list_team_packages}.py` — thin CLI wrappers.
- `playbook/` — `rules.md` (cross-cutting), `bug-already-linked.md`, `dependencies-only.md`,
  `ftbfs.md`.
- `AGENTS.md` — opencode orchestrator standing instructions.
- `reports/<pkg>/` working files: `facts.yaml` (base), `builds.yaml` (deep, FTBFS only),
  `report.md`, `action.yaml` — all **gitignored**.
- `tests/` — fixture-driven (`fixtures/excuses_sample.yaml`); launchpadlib + executor stubbed,
  so **no real Launchpad calls in tests** (`test_builds.py` uses a stub LP client chain).
  The LLM step is intentionally untested.
- `data/` (excuses cache) and `reports/<pkg>/` are **gitignored**.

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

## Next steps — resume here (Phase 2 FTBFS, then beyond)

**Finish Phase 2 FTBFS (end-to-end validated; ready to commit):**
1. **Commit Phase 2** (with the `Co-authored-by: Copilot` trailer). Everything below
   is validated and `make all` is green (73 tests). Untracked Phase-2 files +
   modified Phase-1 files are all uncommitted.
2. **Build-log diagnosis sub-agent** — implement the LLM fallback once the matcher's
   real gaps show up (currently just documented in `ftbfs.md`; cue = `diagnosis.label
   == unknown`).
3. **Authenticated `launchpadlib` `file-bug` writer** — the gated write path. Decide
   auth (lpcli login / LP creds), wire it as the `writer` passed to `execute_action`.
4. **Build-dependency-wait watcher** (backlog feature, agreed) — see the status
   section above: verify-in-container + daily installability poll + a new gated
   `op: retry-build` (Launchpad give-back) when the blocking dep clears.

Validation is **done** (acl→skip, bubblewrap→file-bug, libchewing→nothing-to-do; the
stale `acl`/`bubblewrap`/`libchewing` reports in `reports/` are the live outputs).

**Then later deep dives (one per session):**
- **autopkgtest regressions** — classifier ladder.
- **NBS** (binary dropped → archive-admin removal) — the FTBFS gatherer already
  *detects* `sub-verdict: nbs`; this case adds the removal action (`ubuntu-archive`).
- **`failed-to-upload`** — packaging problem; bug carrying the *upload* log.
- Dropped-architecture, `main`-depends-on-`universe` / MIR, new cases as encountered.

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
