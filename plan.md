# pmtriage — Proposed-Migration Triage System

## Goal

An agentic system to help an Ubuntu team work through their
**proposed-migration blocked packages** — the packages the team uploaded that are
stuck "in proposed" (i.e. *blocked*, not the ones *blocking* others). For each such
package the system analyses **why it is blocked** and **proposes a solution**,
documenting the triage knowledge so it grows and becomes increasingly autonomous over
time.

Data sources (fetched into `data/`, gitignored, ~100 MB combined):

- **Full excuses:** `update_excuses_full.yaml` (decompressed from xz) —
  <https://people.canonical.com/~ubuntu-archive/proposed-migration/update_excuses.yaml>
  (served as xz despite `.yaml` extension). Contains all packages in proposed; cache TTL 6 h.
- **Team mapping:** `package-team-mapping.json` —
  <https://static-reports.ubuntu.com/package-team-mapping.json>.
  Maps `{team: [source_packages]}`. Used only by `pmtriage team` to enumerate packages. Cache TTL 24 h.

The by-team YAML (`update_excuses_by_team.yaml`) is no longer used.

## Runtime

- Runs inside its **Canonical Workshop container** (`.workshop/pmtriage.yaml`), with
  **opencode** driving and **vscode** available.
- Model is **swappable via opencode's own config**: Copilot Enterprise now, a local
  model later — no change to our code or playbook.
- **Launchpad access is split by purpose (hybrid):**
  - **Reads** (devel series, bug status, build status, autopkgtest) use the native
    **`launchpadlib`** Python API — structured, typed, anonymous — in the deterministic
    scripts. (`lpcli` has no machine-readable output mode, so scraping its tables from
    Python would be brittle; an upstream `--format json` FR may revisit this later.)
  - **Writes** (bug filing, subscriptions) and the **replayable `action.yaml`** go through
    **`lpcli`** (<https://github.com/canonical/lpcli>), so the proposed action is a
    human-inspectable, verbatim command at the gate and `pmtriage execute` can replay it.
    `lpcli` is also the interface the opencode agent itself uses as a skill.

## Environment & references (concrete locators — current state)

- **Project root:** `pmtriage/` (git repo, currently holds only `.workshop/`, `plan.md`,
  `PRD.md`). Sibling dirs under the parent `AI/` workspace.
- **To be moved in:** `../list_team_packages.py` and its data `../update_excuses_by_team.yaml`
  (~41 MB, a copy of the excuses URL) currently live in the **parent** `AI/` dir.
- **`lpcli`** is a **sibling Rust repo** at `../lpcli` (build with `cargo build --release`,
  binary at `target/release/lpcli`; install via `cargo install --path .`). It ships a
  `SKILL.md` describing its CLI (bugs, packages, builds, people/teams, etc.). Auth: most
  reads are anonymous; writes need `lpcli login` (OAuth), creds in
  `~/.config/lpcli/credentials.toml`; check with `lpcli status`. `lpcli` is the **agent's**
  Launchpad tool (invoked by opencode, on PATH in the run environment); the deterministic
  Python never shells out to it.
- **`launchpadlib`** (`python3-launchpadlib`) provides the structured API used by the
  deterministic scripts for Launchpad reads (and Phase-2 approved writes).
- **Current team** (default in `list_team_packages.py` today): `debcrafters-packages`.
  In the system, team is a CLI argument **only** to the `team` subcommand (it selects
  the worklist). `package <name>` takes no team: a package's blockage data is identical
  across teams, so the tool finds the first matching `package-in-proposed` entry anywhere
  in the report. Team is **not** a base fact.
- **Full excuses URL:** <https://people.canonical.com/~ubuntu-archive/proposed-migration/update_excuses.yaml> (xz)
- **Team mapping URL:** <https://static-reports.ubuntu.com/package-team-mapping.json>
- **Launchpad per-source bug list (for the "check before filing" rule):**
  `https://launchpad.net/distros/ubuntu/+source/<pkg>/+bugs` (prefer querying via `lpcli`).
- **MIR process doc:** <https://ubuntu.com/project/docs/MIR/main-inclusion-review>
- **Workshop config note:** `.workshop/pmtriage.yaml` declares SDKs `opencode`, `vscode`,
  `project-dev-tools`.

---

## Core architecture (agreed)

### Control loop
**opencode is the single orchestrator.** It reasons over **facts gathered by
deterministic scripts**, guided by a **markdown playbook** of cases. No
langchain/langgraph/temporal — we add structure only when a concrete pain forces it.

Per-package contract:

```
gather facts → dispatcher rules (Python) → propose actions (+report) → [sequential human gate] → execute
```

### Agent topology
- **Orchestrator first**; add **lazy, specialized sub-agents** only when a task is
  *context-heavy* (e.g. ingesting a 10k-line log) or a *clearly distinct skill*.
  Sub-agents are scoped invocations with their own clean context window that return a
  short verdict; their messy context is discarded.
- First anticipated sub-agents: build-log diagnosis, autopkgtest-log diagnosis,
  MIR assessment.
- Avoid a flat single agent (context bloat) and a multi-agent graph (premature).

### Script vs. LLM boundary — escalation ladder
1. **Deterministic matcher first** — a script with known error signatures
   (keyword/regex) classifies common, well-understood cases. Fast, free, reproducible.
2. **LLM fallback only on low confidence / `unknown`** — spend tokens only when the
   matcher can't classify.
3. **Feedback loop** — when the LLM diagnoses a novel case it *proposes a new
   signature* to add to the matcher (or a playbook note). The system accretes
   deterministic knowledge and cost trends down over time.

### Human gate
- **Propose-only** before any Launchpad write.
- The agent always records a **fully-specified, structured op-based action**
  (`reports/<pkg>/action.yaml`, e.g. `op: file-bug` + params or `op: skip` + reason) and a
  human-readable `reports/<pkg>/report.md`.
- Gate is a **mix of interactive + replay**: on your OK the action is performed by the
  **deterministic executor via `launchpadlib`** (not by the agent), **and** the action is
  always stored so **`pmtriage execute <pkg>`** can replay it later. (Phase 1 actions are
  `skip` / `nothing-to-do` — no writes yet.)

---

## Project layout

`pmtriage/` is the project root and git repo.

```
pmtriage/
  .workshop/            # Workshop container definition (exists)
  AGENTS.md             # orchestrator standing instructions (opencode native)
  scripts/              # ALL deterministic scripts (shared capabilities), flat
                        #   - list_team_packages.py (moved in)
                        #   - fetch excuses yaml, base-facts builder, debdiff,
                        #     log fetch/trim, error-signature matchers, ...
  skills/               # Agent Skills (e.g. investigate-autopkgtest) with SKILL.md
  data/                 # fetched excuses yaml cache (GITIGNORED, ~41 MB)
  reports/              # per-package working state (GITIGNORED, ephemeral)
    <package>/
      facts.yaml        # base facts bundle
      builds.yaml       # deep facts: per-arch build records + classification (FTBFS)
      report.md         # human-readable triage + proposal
      action.yaml       # machine-readable, replayable action
  config: NONE
```

Outside the repo, in the XDG cache (`PMTRIAGE_METRICS_DIR` overrides):

```
~/.cache/pmtriage/
  credentials           # Launchpad OAuth
  metrics/
    runs.jsonl          # one record per triage run, plus human gate decisions
    population.jsonl    # archive-wide snapshots of what is stuck in proposed
```

Notes:
- **Minimal config.** Team is a CLI argument **to the `team` subcommand only**; the excuses
  URL is a constant baked into the fetch script. `DEVEL_SERIES` is **hardcoded** in
  `config.py` (`"stonking"` today) — update manually at cycle start (~every 6 months). This
  was originally queried from Launchpad but the 3s round-trip was removed as an optimisation.
- The devel series name is still substituted from `facts.yaml` in playbook/scripts (never
  hardcoded in templates) — only the source query was removed.
- **Durable/committed knowledge = `playbook/` + `scripts/` + `AGENTS.md`.**
  `data/` and `reports/` are gitignored and disposable — once a package migrates we drop
  it. There is still **no database**, but there *is* long-term record-keeping: an
  append-only run history in `~/.cache/pmtriage/metrics/` (`runs.jsonl`,
  `population.jsonl`). It is deliberately outside both VCS and `reports/`, because it must
  survive a run being overwritten and must not bloat the repo. Only counts, enums and
  identifiers are stored — never log excerpts or agent prose, so a hostile autopkgtest log
  cannot write into the trail. Unlike everything else in this list it is **not
  regenerable**; `pmtriage metrics --export` is the mitigation. See design journal #5.

---

## CLI / entry point

A thin **wrapper / Workshop action** (`pmtriage`) abstracts the underlying `opencode`
invocation. Subcommands:

- `pmtriage package <name>` — triage a single package (found anywhere in the report; no team).
- `pmtriage team <name>` — expand the team section to its package list and triage each.
- `pmtriage execute <name>` — replay the recorded `action.yaml` for a package.
- `pmtriage corpus …` — manage the curated fixture corpus and human reference verdicts.
- `pmtriage metrics …` — report the run history; `--snapshot` records the archive
  population, `--export DIR` lifts the history out of a disposable sandbox VM.

The wrapper does deterministic prep (fetch yaml if stale → run base-facts script → write
`facts.yaml`), then calls **`opencode run`** with the orchestrator role from `AGENTS.md`,
pointing at `reports/<pkg>/facts.yaml` + `playbook/`.

**Excuses caching:** two files are cached in `data/`:
- Full excuses (`update_excuses_full.yaml`, TTL 6 h): `fetch.ensure_fresh_full()` downloads
  the xz from the canonical URL, decompresses via `lzma` stdlib, writes atomically.
- Team mapping (`package-team-mapping.json`, TTL 24 h): `fetch.ensure_fresh_team_mapping()`.
Force re-download with `--refresh`. Reusing one snapshot per run keeps data consistent.

**Skip-if-fresh (analysis caching):** re-running `package`/`team` on an already-triaged
package **skips** when `report.md` *and* `action.yaml` exist and are newer than every input
(the excuses cache **and** the `playbook/*.md` files — classification depends on both).
`prep.outputs_up_to_date()` is checked in the CLI before prep/opencode; `-f`/`--force`
overrides. Editing a playbook rule therefore invalidates cached results automatically.

---

## Fact gathering (two tiers)

### Base facts (always, cheap) — `reports/<pkg>/facts.yaml`
Produced deterministically for every package:
- source package name
- **current (release) version** and **candidate (proposed) version**
- **`is-candidate`** flag
- **raw excuses reasons** (blockage info: missing-builds, autopkgtest, dependencies, age,
  …) extracted from the yaml entry
- **per-arch build status**
- **bug(s) already linked on the excuse** (tagged `update-excuse`)
- **autopkgtest results summary** (pass/fail per arch/trigger)

Format is **YAML** (human-pokeable; no reason to prefer JSON yet).

### Deep facts (lazy, per-case)
Fetched only when a case calls for them, cached under `reports/<pkg>/`:
- release→proposed **debdiff**
- full **build logs**, full **autopkgtest logs**
- **Launchpad bug searches** (e.g. `ftbfs`-tagged) — case-directed and potentially long,## Agent Skills (the extendable knowledge)

- **One directory per case** (e.g., `skills/investigate-autopkgtest/`), each with a consistent `SKILL.md`:
  - **Signature** — handled by the Python Dispatcher (`orchestrator.py`) which selects the skill.
  - **Facts to gather** — which scripts / `lpcli` calls to run.
  - **Decision logic** — when to skip / file / escalate.
  - **Action template** — bug title/body, tags, subscriptions.
- **`AGENTS.md`** contains cross-cutting generic rules, e.g.:
  - Before filing a bug, **check Launchpad for existing reports first**.
  - Tag relevant reports with the **devel series name** (from LP) + **`update-excuse`**.
- The Python Dispatcher is responsible for delegating to these skills based on the `facts.yaml` state.

### Candidate Skills (initial brainstorm — will grow as we iterate)
- **investigate-bug-already-linked** → skip by default (already being worked on).
- **investigate-dependencies-only** (no problems, just waiting on deps) → nothing to do.
- **investigate-ftbfs**: confirm the new version actually fails to build; check LP for
  an existing `ftbfs`-tagged report; if none, file a bug tagged `<series> update-excuse
  ftbfs`. Later: build env + delegate an AI to attempt a fix.
- **investigate-arch-restriction-nbs** (builds fine elsewhere, an arch no longer built): check the
  release→proposed debdiff to see if the arch was disabled on purpose; file a bug and
  **subscribe `ubuntu-archive`**.
- **investigate-autopkgtest**: analyse the test situation/logs (classifier ladder).
- **report-mir**: either change deps or pursue a **MIR** (<https://ubuntu.com/project/docs/MIR/main-inclusion-review>).

---

## Phasing

### Phase 1 — Foundation (COMPLETE)

Scaffold, fetch, base-facts builder, `pmtriage` wrapper (`package`/`team`/`execute`),
seeded playbook (`rules.md` + `bug-already-linked` + `dependencies-only`), `AGENTS.md`,
and the test suite are **built and green**. End-to-end proven on `acl` with a real LLM.

### Phase 2 — FTBFS deep dive (COMPLETE)

`missingbuild` is ambiguous — disambiguated via the candidate's real Launchpad
`buildstate`. Only a **regressing** `Failed to build` is a reportable FTBFS.

Key pieces built:
- `scripts/pmtriage_lib/builds.py` — per-arch build records + regression detection.
- `scripts/pmtriage_lib/buildlog.py` — deterministic error-signature matcher;
  wired into `prep.write_builds` → `classification.diagnosis` in `builds.yaml`.
- **Reportability gate:** `unmet-build-dependency` → `reportable-ftbfs: false` +
  `blocked-build-deps` → nothing-to-do (not file-bug).
- **Recheck enrichment:** `targets-devel-series` (linked bug's LP series task)
  outranks text flags → model-independent skip signal.
- `playbook/ftbfs.md`, `AGENTS.md` scope update, full test coverage.

Validated on 3 real packages: acl→skip, bubblewrap→file-bug, libchewing→nothing-to-do.

### Phase 3 — autopkgtest regressions (COMPLETE)

Facts already in `facts.yaml` (`autopkgtest.counts` + `autopkgtest.regressions` with
log URLs) — no new deep-fact gatherer needed.

Key pieces built:
- `playbook/autopkgtest.md` — full decision tree: no REGRESSION → nothing-to-do;
  each REGRESSION → fetch log → real behavioral change or infra fluke?
- `AGENTS.md` updated with autopkgtest case.
- 7 unit tests for `_autopkgtest_summary`.

Validated on `libpsl`: 1 REGRESSION (curl/armhf) identified as a transient LXD infra
fluke (TLS cert mismatch, `copyup source failed`) → `op: nothing-to-do` with retry
hint. Not misfiled as a bug.

`make all` green: ruff + **84 tests**.

### Phase 4 — NBS (COMPLETE)

The FTBFS gatherer already detects `sub-verdict: nbs`. Phase 4 adds the full
NBS handling:

- `playbook/nbs.md` — signature, decision logic, action template (`op: file-bug`,
  `subscribers: [ubuntu-archive]`, tags `<devel-series> update-excuse nbs`).
- Binary names extracted from `facts.yaml` `excuses` lines
  (`"missing build on <arch>: <binary> (from <ver>)"`).
- `AGENTS.md` and `ftbfs.md` updated: `nbs` now routes to `playbook/nbs.md`
  rather than `unknown`.
- 5 new tests; `make all` green: ruff + **89 tests**.

Validated on cracklib2: NBS → `op: file-bug` (ubuntu-archive).

### Phase 5 — retry-build + autopkgtest history (COMPLETE)

- `op: retry-build` added to `actions.py` (requires `target`/`arches`/`reason`).
- **No-build-logs gate** in `prep.py`: regressions with null `buildlog_url` →
  `reportable-ftbfs: False` + `no-build-logs: True` → `op: retry-build`.
- `playbook/ftbfs.md`: `no-build-logs` case → `retry-build` action template.
- **autopkgtest history URL**: captured as `regressions[].history` from payload
  index 2 in `facts.py`; playbook Step 2b: check history before fetching logs.
- `facts.py` `_component_mismatches()`: parses `"<binary> in main cannot depend
  on <dep> in universe"` excuses lines → structured `component-mismatches` list.
- 3 new tests (retry-build, no-build-logs, history URL); 92→99 tests.

Validated on pcsc-lite: no-build-logs → `op: retry-build`; autopkgtest regressions
(openjdk-27 flaky, wpa self-regression) correctly dismissed.

### Phase 6 — MIR / component-mismatches (COMPLETE)

- `playbook/mir.md` — signature (`component-mismatches` present), decision tree:
  1. Check for existing MIR bug on LP.
  2. If binary is new + `reverse-depends` returns nothing → move to universe
     (`op: file-bug` against source, `subscribers: [ubuntu-archive]`).
  3. Otherwise: investigate changelog → MIR filing
     (`op: file-bug` against universe dep, `subscribers: [ubuntu-mir]`).
- `AGENTS.md` updated with MIR case.

Validated on:
- manpages: new binary `manpages-utils` → move-to-universe (not full MIR).
- fonts-font-awesome: pre-existing binary, many rdeps → MIR against `fonts-font-awesome-legacy`.

### Phase 7 — dependency-wait-deps improvement (COMPLETE)

- `BuildRecord.dependencies` captures LP's `dependencies` field directly.
- `classify_builds` deduplicates into `dependency-wait-deps` in `builds.yaml`.
- `playbook/ftbfs.md` case 7: use `dependency-wait-deps`, do not parse build logs
  (apt output shows cascade failures, not just the root cause).
- 2 new tests; `make all` green: ruff + **100 tests**.

Validated on libportal: `dependency-wait-deps: ["debhelper-compat (= 14)"]`.

### Phase 8 — Authenticated LP writer + debug-build skill + debdiff attachment (COMPLETE)

Three capabilities delivered this session:

#### 8a — Authenticated Launchpad writer

- `_auth_client()` in `launchpad.py`: `Launchpad.login_with(application_name,
  service_root, credentials_file, launchpadlib_dir, version="devel")` — interactive
  OAuth browser flow on first use; creds cached at `~/.cache/pmtriage/credentials`.
- `file_bug(action, client)`: creates bug, sets tags, subscribes people.
- `retry_builds(action, client)`: looks up the `Published` Proposed source publication
  (filtered by `status="Published"`, `exact_match=True`, optional `series`/`version`);
  calls `build.retry()` per arch. **Note:** `getPublishedSources` does not support a
  `version=` filter reliably — version is filtered locally on `source_package_version`.
- `attach_patch(bug, debdiff_path, action)`: attaches a debdiff as a patch attachment
  (`is_patch=True`), replacing every `TODO` in the file with the real LP bug number
  before attaching (and writing back to disk for consistency).
- `make_lp_writer(client)` factory in `actions.py` dispatches `file-bug` →
  `file_bug()` and `retry-build` → `retry_builds()`.
- `cmd_execute` in CLI: human gate (show action summary, ask y/N); `--yes`/`-y` flag.
  Summary shows bug body preview (first 12 lines, truncated) and debdiff path if present.
- Validated: `./pmtriage execute pcsc-lite` → `retried: i386, ppc64el`.

#### 8b — debug-build SKILL.md

A reusable standalone skill (`skills/debug-build/SKILL.md`) for FTBFS investigation:

1. **Diagnose** — read the build log; use `builds.yaml` `diagnosis.label` as the
   starting point.
2. **Search LP** — `lpcli bug search --target ubuntu --package <pkg> --tag ftbfs`.
3. **Check Debian BTS** — `querybts -b <pkg>` (requires `reportbug`); check Debian
   unstable version.
4. **Check upstream VCS** — fetch `debian/copyright` and `debian/watch` from the LP git
   mirror to find the upstream URL; search GitHub/GitLab for matching issues/commits.
   Always record the **full URL** (not just a short hash) for any upstream commit/PR.
5. **Attempt patch (DISABLED)** — Local patch generation is disabled until a sandboxed container is available.

Triggers for **all** reportable FTBFS (not just `unknown`) — even known failures may
already be fixed in Debian/upstream.

#### 8c — debdiff workflow (DISABLED)

The debdiff-as-attachment pipeline (pulling source, applying patches via quilt, building with debuild, and generating a debdiff) is currently disabled. Building packages locally can be extremely slow and requires a securely sandboxed container environment. This is targeted for a future phase.

- Validated: `./pmtriage execute bubblewrap` → bug filed.
- Validated: `./pmtriage execute pcsc-lite` → builds retried on i386/ppc64el.

**121 tests green.**

### Phase 9 — Full excuses + team-mapping (COMPLETE)

- **Full excuses file** replaces by-team YAML as source of truth for all package data.
  `pmtriage package <name>` now works for **any** package in proposed (not just team packages).
- **Team-mapping JSON** (`package-team-mapping.json`) replaces by-team YAML for team
  package enumeration. Much lighter (~100 KB vs ~40 MB).
- `excuses.py` rewritten: `load_full_excuses`, `find_package_in_full`, `decompress_xz_excuses`,
  `load_team_mapping`, `packages_for_team`; `entry_dictitems` simplified (identity).
- `fetch.py`: `ensure_fresh_full` (xz download + decompress), `ensure_fresh_team_mapping`.
- `prep.py`: defaults to `FULL_EXCUSES_PATH`.
- CLI: `cmd_package` fetches full only; `cmd_team` fetches both and intersects.
- 121 tests green.

### Phase 10 — UX, correctness & autopkgtest fix (COMPLETE 2026-06-24)

Three categories of work in two sessions.

#### 10a — UX + caching (session 1)
- `_print_conclusion()` always prints action summary (no more silent runs).
- `config.DEVEL_SERIES = "stonking"` — hardcoded to remove 3s LP round-trip. Update each cycle.
- Two-stage caching: `facts_up_to_date` (facts vs excuses) + `outputs_up_to_date` (report vs
  facts+playbook). Write-if-different in `write_facts` skips rewrite when only volatile keys
  (`generated-at`, `age`) changed, preserving mtime.
- Ctrl-C handled cleanly (no chained exception dump).

#### 10b — Correctness fixes (session 1)
- `_autopkgtest_summary`: only `REGRESSION` entries go into `regressions` list (was emitting
  ALWAYSFAIL etc., bloating pillow's facts.yaml to 134 KB / 461 fake "regressions").
- `_linked_bugs`: `isdigit()` guard skips non-numeric keys like `"verdict"` in
  `policy_info["update-excuse"]` dict.
- `update-excuses` tag typo → `update-excuse` fixed everywhere (AGENTS.md, all playbooks, tests).
- `playbook/unsatisfiable-dep.md` — new case for temporarily-uninstallable release-pocket deps.
- `rules.md`: multi-reason packages rule; tagging-existing-bugs rule.
- `mir.md`: explicit multi-reason callout.

#### 10c — Autopkgtest pre-fetch + human gate (session 2)
- **`atp_fetch.py`** — parallel pre-fetch (8 workers) of autopkgtest history + log excerpts for
  each REGRESSION entry. Adds `latest_result` and `failure_excerpt` to facts.yaml. Called from
  `prep.write_facts()` when regressions present. Eliminates the background-task exit bug in
  agy `--print` mode (agy was spawning curl as background tasks and exiting before they completed).
- **`playbook/autopkgtest.md`** Steps 2b and 4 rewritten: "use pre-fetched data — do not
  make network calls."
- **`notes:` field** in action.yaml: orchestrator now lists lightweight follow-up tasks
  (tag bug, request rebuild, etc.) for all op types including `skip`/`nothing-to-do`.
  Displayed in terminal without `-v`.
- **Gate prompt** for `file-bug`/`retry-build` ops: `Approve this action? [y/N]` in interactive
  TTYs (skipped when stdin is not a TTY). Report path prints before the prompt.
- **`rules.md` + `AGENTS.md`** updated: `notes:` field added to action schema; rule requiring
  its population.
- 11 new tests for `atp_fetch.py` → **134 tests** total.

#### 10d — Orchestrator error handling & playbook target format (session 3)
- **Exception un-nesting**: Moved the `_triage_one` call out of the `except KeyError` block in `cmd_triage`. This prevents confusing chained exceptions when `packages_for_team` correctly fails to find a team and the package fallback later encounters an orchestrator error.
- **Graceful Orchestrator Error**: Updated `_triage_one` to catch `OrchestratorError` explicitly, allowing it to print the message gracefully to `sys.stderr` and return `exit 1` instead of dumping a stack trace when the model hits a quota limit or crashes.
- **Playbook target format fix**: Corrected `playbook/autopkgtest.md` so that the generated Launchpad target string follows the required `ubuntu/+source/<package>` format rather than `<package> (Ubuntu)`.
- **Test maintenance**: Fixed an outdated test (`test_file_bug_attachment_failure_still_returns_url`) to correctly expect `AttachmentPending` to be raised instead of expecting a URL. **163 tests** total.

### Phase 11 — Architecture Refactor & Python Dispatcher (COMPLETE)
- **Playbooks to Skills**: Migrated all playbook files into formal Agent Skills.
- **Python Dispatcher**: Rewrote `orchestrator.py` to deterministically parse `facts.yaml` and delegate independent work items (e.g., each autopkgtest regression) to distinct skill runs, preventing the LLM from juggling multiple issues simultaneously.
- **Batch Generate, Sequential Review**: The orchestrator now outputs an array of actions (`actions: []` in `action.yaml`). The CLI human gate sequentially prompts for each one.

### Phase 12 — Observation layer: verdict capture + run history (COMPLETE)
- **Structured log extraction** (`atp_fetch.extract_log_excerpt`): parse the autopkgtest
  summary and each failing test's own section rather than tailing the log. A blind 100-line
  tail had produced a *confident and wrong* verdict — the failure detail sat ~540 lines
  above the window. Extraction quality outranks prompt quality; see journal #3.
- **Human reference verdicts** (`pmtriage corpus --verdict`, `corpus.compare_verdict`):
  `verdict.yaml` per fixture, comparing `op`/`target`/`tags` only. Prose is excluded by
  design, and `--bless` must never touch it. The seed for a model-eval harness (journal #4).
- **Run history** (`metrics.py`, `pmtriage metrics`): append-only JSONL in the XDG cache
  recording what the bot ran on, what it concluded, what it cost, and what a human decided
  at the gate — plus an archive-wide population snapshot computed from the excuses cache
  with no agent at all. The gap between the two is what the bot is missing. Immediately
  useful: **438 of 1278** sources in proposed carry more than one blocking reason, which no
  reducer handles; and of 120 sources with `no-binaries`, **none** carry it alone.
- **`classify_parse`** separates a model emitting bad YAML from an `opencode` backend
  outage (which exits 0 and prints a JSON error payload that YAML accepts as a verdict).
  Deliberately an *observation* alongside the fail-open rather than a fix to it — measuring
  first tells us which fix that seam actually needs.
- **`parse_agent_output`** is dual-mode (NDJSON / plain text) with a permanent fallback.
  Token accounting remains blocked on a live backend for the probe. **395 tests.**

### Phase 13+ — Next cases (one per session)

#### Remaining order (may be reordered as we learn):
1. **`failed-to-upload`** — upload-log bug; `sub-verdict: failed-to-upload` in
   builds.yaml. Rare — no live example yet; implement when one appears.
2. **Dropped architecture** — debdiff check + `ubuntu-archive` subscription.
3. New cases as encountered in the wild.
4. **Virtual Environment Migration** — replace the brittle `subprocess.run(agy)` hack with a proper `--system-site-packages` virtual environment to natively import `google-antigravity` alongside `launchpadlib`.

---

## Open / deferred topics (to revisit)
- `team` run batching/parallelism.
- Error handling when a gather script can't fetch.
- Exact mechanics of the agent proposing new playbook signatures back into scripts.
- Report content/templates for dropped-architecture and other bug filings.
- Sandboxed build-environment system + AI-driven FTBFS fix delegation (later FTBFS work).
- The full excuses YAML (~100 MB decompressed) loads in ~5 s with `yaml.CSafeLoader`;
  the xz download is ~3 MB. Team-mapping JSON is ~100 KB and parses instantly.

**Implemented (was deferred):**
- **`-v` / `--verbose` status mode — DONE.** All three subcommands take `-v`/`--verbose`
  and print timestamped progress to stderr (`[pmtriage +N.Ns] …`): cache hit/miss +
  download size, excuses load, package found, devel-series query, facts written, opencode
  dispatch/finish, per-package start/done. Default stays quiet. Implemented via
  `scripts/pmtriage_lib/status.py` (a `Status` callable; disabled = no-op, `None` accepted
  everywhere), threaded through `fetch`/`prep`/`orchestrator` + the CLI.
- **Skip-if-fresh analysis caching — DONE.** `prep.outputs_up_to_date()` skips re-running a
  package whose `report.md` + `action.yaml` are newer than the excuses cache and the
  playbook files; `-f`/`--force` overrides. Excuses YAML parsing moved to libyaml
  `yaml.CSafeLoader` (~20 s → ~3 s).

---

*This plan is a living document — we iterate on it as we build and learn.*

---

## Backlog / later optimisations

- **Reduce cache_read token cost** — each tool call during an opencode run re-sends the
  full accumulated context (AGENTS.md + playbook + conversation history). With ~20–40
  tool calls per run this drives `cache_read` to 300–400k tokens at ~$0.30/MTok (observed:
  libpsl = 390k cache_read, $0.37 total). Levers: (1) front-load more context in the
  initial prompt so the model reads fewer files mid-run; (2) slim AGENTS.md + playbook;
  (3) investigate opencode system-context scoping.

- **`pmtriage team` batching/parallelism.**

- **LLM build-log sub-agent** — fallback when `diagnosis.label == unknown`.

- **`failed-to-upload`** — `sub-verdict: failed-to-upload` in builds.yaml; rare, no
  live example yet; implement when one appears.

- **Dropped architecture** — debdiff check + `ubuntu-archive` subscription.

- **`pmtriage execute` gate for `notes:`** — the gate prompt currently shows `notes:` in
  the action summary but doesn't offer to carry them out. A future enhancement could
  offer to tag existing bugs (add `update-excuse` tag) as part of the execute step.

- ~~**Authenticated `launchpadlib` writer** — `file-bug` (and future `retry-build`).~~ **DONE (Phase 8).**
