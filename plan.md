# pmtriage — Proposed-Migration Triage System

## Goal

An agentic system to help an Ubuntu team work through their
**proposed-migration blocked packages** — the packages the team uploaded that are
stuck "in proposed" (i.e. *blocked*, not the ones *blocking* others). For each such
package the system analyses **why it is blocked** and **proposes a solution**,
documenting the triage knowledge so it grows and becomes increasingly autonomous over
time.

Source of the package list: `update_excuses_by_team.yaml`
(copy of <https://ubuntu-archive-team.ubuntu.com/proposed-migration/update_excuses_by_team.yaml>),
filtered to entries with `kind: package-in-proposed` for a given team (today via
`list_team_packages.py`).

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
- **Excuses URL (constant):**
  <https://ubuntu-archive-team.ubuntu.com/proposed-migration/update_excuses_by_team.yaml>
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
gather facts → classify (playbook) → propose action (+report) → [human gate] → execute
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
  playbook/             # *.md decision docs (flat to start), + rules.md
  data/                 # fetched excuses yaml cache (GITIGNORED, ~41 MB)
  reports/              # per-package working state (GITIGNORED, ephemeral)
    <package>/
      facts.yaml        # base facts bundle
      report.md         # human-readable triage + proposal
      action.yaml       # machine-readable, replayable action
  config: NONE
```

Notes:
- **No config file.** Devel series is **queried from Launchpad** (via `launchpadlib`); team is a
  CLI argument **to the `team` subcommand only**; the excuses URL is a constant baked into the
  fetch script.
- The devel series name (e.g. `stonking` today) is **never hardcoded** in playbook/scripts
  — it is substituted from the LP query so tags become `<series> update-excuses`.
- **Durable/committed knowledge = `playbook/` + `scripts/` + `AGENTS.md`.**
  `data/` and `reports/` are gitignored. No database; we don't keep records long-term —
  once a package migrates we drop it.

---

## CLI / entry point

A thin **wrapper / Workshop action** (`pmtriage`) abstracts the underlying `opencode`
invocation. Subcommands:

- `pmtriage package <name>` — triage a single package (found anywhere in the report; no team).
- `pmtriage team <name>` — expand the team section to its package list and triage each.
- `pmtriage execute <name>` — replay the recorded `action.yaml` for a package.

The wrapper does deterministic prep (fetch yaml if stale → run base-facts script → write
`facts.yaml`), then calls **`opencode run`** with the orchestrator role from `AGENTS.md`,
pointing at `reports/<pkg>/facts.yaml` + `playbook/`.

**Excuses YAML caching:** the ~40 MB excuses file is **cached in `data/`, not re-downloaded
every run.** `fetch.ensure_fresh()` reuses the local copy when it exists, is non-empty, and
is **younger than 6 h** (`--max-age-hours`, default `6.0`); otherwise it re-downloads
(atomic `.tmp` → `os.replace`). Force a pull with `--refresh`. Reusing one snapshot per run
also keeps cross-team data consistent.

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
- **bug(s) already linked on the excuse** (tagged `update-excuses`)
- **autopkgtest results summary** (pass/fail per arch/trigger)

Format is **YAML** (human-pokeable; no reason to prefer JSON yet).

### Deep facts (lazy, per-case)
Fetched only when a case calls for them, cached under `reports/<pkg>/`:
- release→proposed **debdiff**
- full **build logs**, full **autopkgtest logs**
- **Launchpad bug searches** (e.g. `ftbfs`-tagged) — case-directed and potentially long,
  kept out of base to avoid bloating the facts cache.

---

## Playbook (the extendable knowledge)

- **One markdown file per case** (flat `playbook/*.md`), each with a consistent structure:
  - **Signature** — recognise it from the excuses entry + gathered facts
    (light frontmatter `id` + signature keywords so the agent can shortlist).
  - **Facts to gather** — which scripts / `lpcli` calls to run.
  - **Decision logic** — when to skip / file / escalate.
  - **Action template** — bug title/body, tags, subscriptions.
- **`playbook/rules.md`** for cross-cutting generic rules, e.g.:
  - Before filing a bug, **check Launchpad for existing reports first** (LP is the source
    of truth for dedupe — someone else may have filed).
  - Tag relevant reports with the **devel series name** (from LP) + **`update-excuses`**.
- Playbook cases are **decision docs the orchestrator reads** — *not* skills. Reusable
  *capabilities* (`lpcli`, debdiff, log fetch) are the skills/scripts the cases invoke.
- A case may be **promoted to its own subdirectory** (`playbook/<case>/`) only when it
  accumulates bespoke non-script artifacts (templates, samples). **Scripts always stay in
  `scripts/`**, even case-specific ones, because they overlap across cases.

### Candidate cases (initial brainstorm — will grow as we iterate)
- **bug-already-linked** → skip by default (already being worked on). Signal: the excuse
  carries a linked bug (`policy_info.update-excuse`). **Opt-in `--recheck-bugs`** flips this
  from auto-skip to *verify* (layered, per the escalation ladder): the script deterministically
  gathers per-bug **evidence** via `launchpadlib` — title, description excerpt, and cheap
  `mentions-candidate-version` / `mentions-devel-series` flags — and the **agent judges**
  whether the bug still covers the current blockers (an old bug for a prior version/series may
  hide real work). Bug *status* is not fetched: the excuses report only links open bugs.
  *(trivial, Phase 1)*
- **dependencies-only** (no problems, just waiting on deps) → nothing to do. *(trivial, Phase 1)*
- **FTBFS / missing builds**: confirm the new version actually fails to build; check LP for
  an existing `ftbfs`-tagged report; if none, file a bug tagged `<series> update-excuses
  ftbfs`. Later: build env + delegate an AI to attempt a fix.
- **Dropped architecture** (builds fine elsewhere, an arch no longer built): check the
  release→proposed debdiff to see if the arch was disabled on purpose; file a bug and
  **subscribe `ubuntu-archive`**. (Report content TBD.)
- **autopkgtest regressions**: analyse the test situation/logs (classifier ladder).
- **`main` cannot depend on `… universe`**: either change deps or pursue a
  **MIR** (<https://ubuntu.com/project/docs/MIR/main-inclusion-review>).

---

## Phasing

### Phase 1 — Foundation (next build target)

**Implementation status (COMPLETE — Phase 1 done):** scaffold, fetch, base-facts builder,
`pmtriage` wrapper (`package`/`team`/`execute`), seeded playbook (`rules.md` +
`bug-already-linked` + `dependencies-only`), `AGENTS.md`, and the test suite
(21 tests) are **built and green** (`make all`). The full thin slice has been proven
**end-to-end on the real `acl` package with a real LLM** (opencode): prep → `facts.yaml`
(live `devel-series` = `stonking`) → opencode classified it `bug-already-linked`, correctly
applied the *outdated linked bug* rule (bug 2138215, 122 days old, no mention flags) and
emitted `op: nothing-to-do` **with a human-review flag** rather than silently skipping →
`report.md` + `action.yaml` written → `pmtriage execute acl` replayed the action cleanly.
`package <name>` is **not team-scoped** (finds the first matching entry anywhere; team is
not a base fact). See `CONTEXT.md` for the full session handoff.

**Dive-session kickoff (do first):**
0. Run `list_team_packages.py` against fresh data and **pick one guinea-pig package
   together** (ideally one that lands in a trivial case).
   *Prereq:* `lpcli` built/installed and authenticated in the container (`lpcli status`).
1. **Scaffold:** create `scripts/`, `playbook/`, `.gitignore` (ignore `data/` + `reports/`);
   move `list_team_packages.py` in; add `AGENTS.md` (orchestrator role).
2. **Fetch + base-facts script:** fetch excuses yaml into `data/` (skip if fresh); emit
   `reports/<pkg>/facts.yaml` for the chosen package (`launchpadlib` for the live devel series).
3. **`pmtriage` wrapper:** `package` / `team` / `execute` dispatch → deterministic prep →
   `opencode run`.
4. **Seed playbook:** `rules.md` + `bug-already-linked` + `dependencies-only`.
5. **Prove the loop:** classify → `report.md` + `action.yaml` → human gate.
6. **Tests:** the two confirmed seams (fixture base-facts builder with `launchpadlib` reads
   stubbed; CLI dispatch/replay with the executor stubbed — no real Launchpad calls).

End-to-end **thin slice** on one real package:
- Project scaffold (`scripts/`, `playbook/`, `reports/`, `AGENTS.md`, `pmtriage`
  `package|team` wrapper).
- Fetch excuses yaml + **base-facts script** producing `facts.yaml`.
- Orchestrator that classifies against a near-empty playbook, writes `report.md` +
  `action.yaml`, and stops at the human gate.
- Handle only the **trivial, no-deep-gathering cases**: `bug-already-linked` → skip,
  `dependencies-only` → nothing to do.
- Prove the full loop: `gather → classify → propose → gate → (interactive/execute)`.

### Phase 2+ — One deep-dive session per hard case (design then implement)
Order (first thinking; cases may be added/reordered as we learn):
1. **FTBFS** (most scriptable, clear bug-filing payoff).
2. **autopkgtest regressions** (classifier ladder).
3. Dropped-architecture, `main`-depends-`universe` / MIR, and new cases as encountered.

---

## Open / deferred topics (to revisit)
- `team` run batching/parallelism.
- Error handling when a gather script can't fetch.
- Exact mechanics of the agent proposing new playbook signatures back into scripts.
- Report content/templates for dropped-architecture and other bug filings.
- Build-env system + AI-driven FTBFS fix delegation (later FTBFS work).
- Loading the 40 MB excuses YAML now takes ~3 s (was ~20 s) after switching to libyaml's
  `yaml.CSafeLoader`; further caching of the parsed structure is possible but unnecessary
  for now.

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
