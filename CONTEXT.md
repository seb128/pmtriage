# pmtriage — Session Handoff / Context

Living handoff so a future session (or person) can resume quickly. The authoritative
design lives in `plan.md` (engineering view) and `PRD.md` (user-story/decision view);
this file is the **current-state snapshot + next steps**.

_Last updated: 2026-06-22.

---

## What pmtriage is

An agentic CLI that helps an Ubuntu packaging team triage packages stuck in
**proposed-migration**. Deterministic Python gathers "base facts" from the
proposed-migration excuses data + Launchpad; an LLM orchestrator (**opencode**)
classifies each blockage against a markdown **playbook** and writes a human-readable
`report.md` plus a structured, replayable `action.yaml`. Nothing is written to Launchpad
without a human gate.

## Status: Phase 4–6 (NBS, retry-build, MIR) — COMPLETE ✅

Phases 1–4 plus the retry-build and MIR cases are all **committed and validated**.

`make all` green: ruff + **100 pytest tests**.

### Phase 4 validated: cracklib2 → `op: file-bug` (NBS) ✅

- `cracklib2` 2.9.6-5.3: all 8 arches built successfully including riscv64, but 4
  binary packages (`cracklib-runtime`, `libcrack2`, `libcrack2-dev`, `python3-cracklib`)
  still listed as missing from the old version on riscv64 in the excuses snapshot.
  `builds.yaml` `sub-verdict: nbs`.
- Orchestrator correctly matched `playbook/nbs.md`, extracted the 4 NBS binary
  names from the excuse lines, dismissed the autopkgtest blockage as transient
  (48 RUNNING, 0 REGRESSION — riscv64 build landed after the excuses snapshot).
- LP dedupe via `lpcli`: 11 existing bugs, none an NBS report for this version →
  `op: file-bug` with `subscribers: [ubuntu-archive]`, tags `stonking update-excuses nbs`.
- Did **not** misfile as FTBFS.  Cost: $0.36 (430k cache_read tokens).

### retry-build validated: pcsc-lite → `op: retry-build` (no build logs) ✅

- pcsc-lite had `sub-verdict: ftbfs` with regressions on i386/ppc64el but **null
  `buildlog_url`** on those arches — main-archive logs never expire so a null URL
  means a builder infrastructure crash before any output was produced.
- `prep.py` gate: `regressions non-empty but buildlog-urls empty` →
  `reportable-ftbfs: False` + `no-build-logs: True`.
- Orchestrator followed `playbook/ftbfs.md` `no-build-logs` case →
  `op: retry-build` (not `file-bug`).
- Two autopkgtest REGRESSION entries correctly dismissed: openjdk-27/s390x (flaky
  hotspot timeout), wpa/arm64 (self-regression — history page showed subsequent
  pass; `regressions[].history` URL now captured in facts.yaml).

### MIR validated: manpages → move to universe; fonts-font-awesome → MIR ✅

- **manpages**: `component-mismatches` present (`manpages-utils` in universe blocks
  main). `manpages-utils` is a new binary (not in current version) and
  `reverse-depends -r stonking manpages-utils` returns "not published" → nothing
  depends on it → `op: file-bug` against `ubuntu/+source/manpages` to move the
  binary to universe. **Not** a full MIR.
- **fonts-font-awesome**: `fonts-font-awesome-legacy` in universe blocks main.
  `fonts-font-awesome` binary is pre-existing in main with many rdeps → cannot
  move to universe. No existing MIR bug found → `op: file-bug` against
  `ubuntu/+source/fonts-font-awesome-legacy` to pursue MIR, `subscribers: [ubuntu-mir]`.

### dependency-wait improvement: libportal ✅

- libportal had `sub-verdict: dependency-wait` on all arches. Orchestrator correctly
  chose `nothing-to-do`, but listed apt cascade failures from the build log rather
  than the real missing dep (`debhelper-compat (= 14)` only).
- **Fix**: `BuildRecord` now captures LP's `dependencies` field directly; `classify_builds`
  deduplicates them into `classification.dependency-wait-deps` in `builds.yaml`.
  Orchestrator instructed (playbook) to use this field, not parse build logs.

### Phase 3 validated: libpsl → `op: nothing-to-do` (infrastructure fluke)

- `autopkgtest.counts`: 1 `REGRESSION`, 17 `ALWAYSFAIL`, 9 `OLD_PASS`, 24 `PASS`.
- The single `REGRESSION` is `curl/8.18.0-1ubuntu2` on `armhf`. The model fetched
  the gzip log, identified the failure as an **LXD infrastructure fluke** (TLS
  cert mismatch on `remote-armhf-67`; `copyup source failed` after the test
  completed — not a test failure), and correctly proposed `nothing-to-do` with a
  retry hint for the human reviewer. **Not** `file-bug`.
- All 17 `ALWAYSFAIL` correctly dismissed as pre-existing / non-blocking.
- No existing LP bug; none needed.

### Phase 2 validated (three packages, all committed)

- **acl** → `op: skip` (bug 2138215 has a `stonking` series task → `targets-devel-series`).
- **bubblewrap** → `op: file-bug` (genuine `compiler-error` FTBFS, ppc64el only).
- **libchewing** → `op: nothing-to-do` (unmet build-dep `cargo`).

### Design improvements (implemented + tested)
1. **Recheck enrichment** — `targets-devel-series` (LP series task) outranks text flags.
2. **Unmet-build-dep gating** — `reportable-ftbfs: false` + `blocked-build-deps` → nothing-to-do.
3. **Token stats** — `opencode run --format json` streams events; verbose mode shows
   `in=`, `out=`, `cache_read=`, `generated=`, `processed=`, `cost=` at run end.

### BACKLOG
- **`failed-to-upload`** — `sub-verdict: failed-to-upload` in builds.yaml; rare but
  needs a playbook case + bug with the upload log. No live example found yet.
- **Dropped architecture** — debdiff check + `ubuntu-archive` subscription.
- **Reduce cache_read token cost** — front-load context, slim playbook/AGENTS.md.
- **LLM build-log sub-agent** — fallback when `diagnosis.label == unknown`.
- **Authenticated `launchpadlib` writer** — `file-bug` (and `retry-build`).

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
  `ftbfs.md`, `nbs.md`, `autopkgtest.md`, `mir.md`.
- `AGENTS.md` — opencode orchestrator standing instructions.
- `reports/<pkg>/` working files: `facts.yaml` (base), `builds.yaml` (deep, FTBFS only),
  `report.md`, `action.yaml` — all **gitignored**.
- `tests/` — fixture-driven (`fixtures/excuses_sample.yaml`); launchpadlib + executor stubbed,
  so **no real Launchpad calls in tests** (`test_builds.py` uses a stub LP client chain).
  The LLM step is intentionally untested.
- `data/` (excuses cache) and `reports/<pkg>/` are **gitignored**.

## Notes / gotchas

- **Nothing is committed yet** — NOTE: now committed. Two commits on `main` cover all
  session work (NBS, retry-build, MIR, dependency-wait-deps, 100 tests).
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

## Next steps — resume here (Phase 4 and beyond)

**Phase 3 (autopkgtest regressions) is complete. Next deep dives (one per session):**
- **`failed-to-upload`** — packaging problem; bug carrying the *upload* log.
- Dropped-architecture, `main`-depends-on-`universe` / MIR, new cases as encountered.

**Deferred backlog (intentional):**
1. **Build-dependency-wait watcher** — verify-in-container + daily installability poll +
   `op: retry-build` (Launchpad give-back).
2. **Reduce cache_read token cost** — front-load context in the initial prompt.
3. **LLM build-log sub-agent** — fallback on `diagnosis.label == unknown`.
4. **Authenticated `launchpadlib` writer** — `file-bug` (and future `retry-build`).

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
