# PRD — pmtriage: Proposed-Migration Triage System

## Problem Statement

As a member of an Ubuntu packaging team, I am responsible for the packages we upload
that get **stuck "in proposed"** during proposed-migration — they are *blocked* and not
migrating to the development release. Today I find these by reading
`update_excuses.yaml` (full proposed-migration excuses) and then, package by package, manually investigating *why*
each one is blocked (failed/missing builds, autopkgtest regressions, unsatisfied
dependencies, `main`→`universe` dependency problems, etc.). For each I have to gather
evidence from Launchpad and the proposed-migration data, decide whether anything needs
doing, check whether a bug already exists, and if not file a correctly-tagged bug. This
is slow, repetitive, easy to get inconsistent, and the knowledge of "how to handle case
X" lives only in my head.

## Solution

A command-line system — `pmtriage` — that, for a given package or whole team section,
**deterministically gathers the relevant facts** and then lets an **opencode-driven agent classify the blockage and propose a concrete action** (skip, file a bug, escalate),
guided by **specific Agent Skills**. Nothing is written to Launchpad
without a human gate: the agent records a fully-specified, replayable action and
interactively offers to run it. The system runs in the team's Canonical Workshop
container, starts as a propose-only assistant for one package at a time, and is built so
that triage knowledge accumulates in the playbook and scripts — growing toward autonomous
operation as cases are added and refined.

## User Stories

1. As a packaging-team member, I want to list my team's packages that are blocked in
   proposed, so that I have a concrete worklist.
2. As a packaging-team member, I want to triage a single named package, so that I can
   work a specific example end-to-end.
3. As a packaging-team member, I want to triage an entire team section, so that I can
   process the whole backlog in one run.
4. As a packaging-team member, I want the system to disambiguate package vs. team
   explicitly via `pmtriage package <name>` / `pmtriage team <name>`, so that I never get
   silent misclassification. `package <name>` takes no team argument — a package's blockage
   data is identical across teams, so the system finds the first matching entry anywhere in
   the report; team is only the worklist selector for `pmtriage team <name>`.
5. As a packaging-team member, I want the latest proposed-migration data fetched
   automatically, so that I always triage against fresh information.
6. As a packaging-team member, I want a deterministic base-facts bundle written per
   package, so that I can read and poke the evidence directly in YAML.
7. As a packaging-team member, I want the base facts to include current and candidate
   versions, `is-candidate`, the raw excuses reasons, per-arch build status, bugs already
   linked on the excuse, and an autopkgtest summary, so that the common decisions can be
   made without further fetching.
8. As a packaging-team member, I want expensive data (debdiffs, full build/test logs,
   Launchpad bug searches) fetched only when a case needs it, so that runs stay cheap and
   the facts cache stays small.
9. As a packaging-team member, I want the agent to classify the blockage using a
   documented playbook, so that decisions are consistent and reviewable.
10. As a packaging-team member, I want each case documented as its own markdown file with
    a signature, facts-to-gather, decision logic, and action template, so that I can
    understand and extend the knowledge easily.
11. As a packaging-team member, I want cross-cutting rules captured once (check Launchpad
    for existing reports before filing; tag with the devel series + `update-excuse`), so
    that every case applies them uniformly.
12. As a packaging-team member, I want the devel series name queried from Launchpad rather
    than hardcoded, so that the system keeps working across release cycles without edits.
13. As a packaging-team member, I want a `bug-already-linked` package to be classified as
    "skip — already being worked on" by default, so that I don't waste effort; **and** I
    want an opt-in `--recheck-bugs` mode that gathers the linked bug's title/description and
    version/series-mention flags and has the agent judge whether the bug still covers the
    current blockers, so that a stale link (old version/series) doesn't hide real work.
14. As a packaging-team member, I want a `dependencies-only` blockage classified as
    "nothing to do," so that I can move on quickly.
15. As a packaging-team member, I want a fully-specified proposed action recorded for each
    package (exact bug title/body/tags/subscriptions or an explicit skip reason), so that
    I can review exactly what would happen.
16. As a packaging-team member, I want a human-readable report and a machine-readable
    action recorded per package, so that I can both read the rationale and replay the
    action.
17. As a packaging-team member, I want the agent to interactively offer to execute the
    proposed action now, so that I can approve and act in one flow.
18. As a packaging-team member, I want to replay a previously recorded action later via
    `pmtriage execute <name>`, so that I can defer execution without losing the proposal.
19. As a packaging-team member, I want nothing written to Launchpad without my approval,
    so that I stay in control of all public actions.
20. As a packaging-team member, I want the deterministic scripts (including `pmtriage execute`)
    to read from and write to Launchpad via the native `launchpadlib` API, while the LLM agent
    uses the `lpcli` CLI for its own Launchpad interaction — so each actor uses the interface
    that fits it and behavior stays consistent.
21. As a packaging-team member, I want existing Launchpad reports checked before filing,
    so that I never create duplicate bugs.
22. As a packaging-team member, for an FTBFS/missing-build case, I want the system to help
    confirm whether the new version actually fails to build and to look for an existing
    `ftbfs`-tagged report, so that I only file when warranted. **Because `missingbuild` is
    ambiguous, this is confirmed via the candidate version's Launchpad build state, and a
    failure that already existed in the release pocket is treated as a non-regression (not
    filed); look-alikes (still-building, chroot flake, NBS, failed-to-upload, superseded,
    dependency-wait) are routed apart, not misfiled as FTBFS.**
23. As a packaging-team member, for a genuine FTBFS, I want a bug proposed and tagged
    `<series> update-excuse ftbfs`, so that the failure is tracked correctly.
24. As a packaging-team member, for a dropped-architecture case, I want the
    release→proposed debdiff inspected to see whether the architecture was disabled on
    purpose, so that I understand the cause before acting.
25. As a packaging-team member, for a dropped-architecture case, I want a bug proposed
    with `ubuntu-archive` subscribed, so that the right team is looped in.
26. As a packaging-team member, for autopkgtest regressions, I want the test situation and
    logs analysed, so that I can understand the failure.
27. As a packaging-team member, for a `main`-cannot-depend-on-`universe` case, I want the
    options surfaced (change the dependency or pursue a MIR), so that I can choose the
    right path.
28. As a packaging-team member, I want log/error classification to try cheap deterministic
    matchers first and only fall back to the LLM when uncertain, so that runs are fast and
    inexpensive.
29. As a packaging-team member, when the LLM diagnoses a novel case, I want it to propose a
    new matcher signature or playbook note, so that the system handles that case
    deterministically next time.
30. As a packaging-team member, I want context-heavy sub-tasks (e.g. analysing a large
    build log) delegated to a scoped sub-agent, so that the orchestrator's context stays
    clean.
31. As a packaging-team member, I want the model to be swappable via opencode config, so
    that I can use Copilot Enterprise now and a local model later without code changes.
32. As a packaging-team member, I want the whole system to run inside the Workshop
    container, so that my environment is reproducible.
33. As a packaging-team member, I want per-package working state treated as ephemeral, so
    that once a package migrates I can simply drop it without long-term bookkeeping.
34. As a packaging-team member, I want the durable knowledge (playbook, scripts,
    orchestrator instructions) version-controlled, so that the team's triage expertise is
    shared and reviewable.
35. As a packaging-team member, for a build that fails only because a **build-dependency is
    uninstallable** (`Depends: <x> but it is not going to be installed`), I do NOT want a
    spurious FTBFS bug filed; instead the system records the blocking dep(s) and proposes
    `nothing-to-do`, because the build is waiting on another package, not broken code.
36. As a packaging-team member, for such a build-dependency-wait, I (eventually) want the
    system to watch whether the blocking dep becomes installable (it migrated or got
    rebuilt) and then propose a gated `op: retry-build` (Launchpad give-back), so that the
    package re-enters the queue automatically once unblocked — still propose-only, with a
    human approving the give-back. *(Backlog.)*
37. As a packaging-team member, I want the proposed action to include lightweight follow-up
    notes (tag an existing bug, request a package rebuild) even for `skip`/`nothing-to-do`
    cases, so that I see everything actionable in the terminal without reading the full report.
38. As a packaging-team member, for actionable ops (`file-bug`, `retry-build`), I want an
    interactive gate that shows me the full proposal and asks for approval before recording
    it, so that I stay in control and can cancel without side effects.

## Implementation Decisions

- **Control loop (Python Dispatcher):** a deterministic Python script natively parses the gathered facts, decides which specific **Agent Skills** are needed, and loops over them, calling the LLM individually per issue. Per-package contract:
  `gather facts → determine skills (dispatcher) → propose actions (+report) → batch human gate → execute`.

- **Agent topology:** orchestrator-first; **lazy specialized sub-agents** are introduced
  only for context-heavy tasks (large logs) or clearly distinct skills (build-log
  diagnosis, autopkgtest-log diagnosis, MIR assessment). Sub-agents are scoped invocations
  with their own clean context window returning a short verdict.

- **Script vs. LLM boundary (escalation ladder):** deterministic matchers
  (keyword/regex signature tables) classify common cases and return a classification or
  `unknown`; `unknown`/low-confidence escalates to the LLM; novel LLM diagnoses feed a
  proposed new signature back into the scripts/playbook.

- **CLI / entry point:** a thin wrapper / Workshop action `pmtriage` with subcommands
  `package <name>`, `team <name>`, `execute <name>`. The wrapper performs deterministic
  prep (fetch excuses yaml if stale → build base facts → write `facts.yaml`) then invokes
  `AGENTS.md`, pointed at the package's facts and told which specific Agent Skill to execute.

- **Launchpad interface (split by actor, not by read/write):** the **deterministic scripts**
  — including `pmtriage execute`, which performs approved writes — use the native
  **`launchpadlib`** API for *both* reads and writes (bug filing/subscribing are simple API
  calls, the same primitives `lpcli` wraps, so nothing is reimplemented). **`lpcli`** is
  reserved for the **LLM agent's** own Launchpad interaction during deeper cases: a CLI is the
  right interface for an LLM, and the agent (via opencode) calls it directly rather than
  writing Python. (`lpcli` is on PATH in the run environment — dev system or Workshop.) The
  devel series is queried from Launchpad (never hardcoded; tags are produced by substitution).

- **Configuration:** **none.** Team is a CLI argument to the `team` subcommand only
  (`package <name>` takes none and is not team-scoped); the excuses URL is a constant in
  the fetch script; the devel series comes from Launchpad.

- **Fact gathering — two tiers.**
  - *Base (always, cheap), written to `facts.yaml` in YAML:* source name, current
    (release) version, candidate (proposed) version, `is-candidate`, raw excuses reasons,
    per-arch build status, bugs already linked on the excuse, autopkgtest results summary.
  - *Deep (lazy, per-case), cached per package:* release→proposed debdiff, full build
    logs, full autopkgtest logs, and **Launchpad bug searches** (e.g. `ftbfs`-tagged),
    which are case-directed and kept out of the base to avoid bloating the cache.

- **Playbook:** one markdown file per case (flat to start), each with **Signature**
  (with light frontmatter id + keywords for shortlisting), **Facts to gather**,
  **Decision logic**, and **Action template**; plus a shared **`rules.md`** for
  cross-cutting rules (check LP before filing; tag `<series> update-excuse`). Playbook
  cases are *decision docs the orchestrator reads*, not skills; reusable capabilities
  (the deterministic scripts, `lpcli` for the agent's own LP queries, debdiff, log fetch)
  are what they invoke. A case may be promoted to its own subdirectory only when it
  accumulates bespoke non-script artifacts; scripts always live in the shared scripts
  directory.

- **Human gate:** propose-only before any Launchpad write. The agent records a
  human-readable report and a **machine-readable, replayable `action.yaml`** — a
  **structured, op-based** action (e.g. `op: file-bug` + params, or `op: skip` + reason),
  not a raw command string. On approval the action is performed by the deterministic
  executor via `launchpadlib`; the same `action.yaml` supports later replay via
  `pmtriage execute`. (Phase 1 exercises only `skip` / `nothing-to-do`, i.e. no writes yet.)

- **State / persistence:** **no database.** Fetched excuses yaml and per-package working
  state (`facts.yaml`, `report.md`, `action.yaml`) are **ephemeral and gitignored**;
  durable, committed knowledge is the playbook, scripts, and `AGENTS.md`. Launchpad is the
  source of truth for dedupe.

- **Runtime:** runs in the Canonical Workshop container (opencode + vscode SDKs). Model is
  swappable via opencode's own config (Copilot Enterprise now, local later).

- **Initial cases shipped in Phase 1:** `bug-already-linked` (→ skip) and
  `dependencies-only` (→ nothing to do) — the trivial cases needing no deep gathering.

## Testing Decisions

- **What makes a good test here:** assert on **external, observable behavior** of the
  deterministic parts — given fixture inputs, the produced `facts.yaml` and the routing/
  replay behavior — never on internal implementation details, and never on the
  nondeterministic LLM output.

- **Primary seam — the base-facts builder.** Drive it with a **fixture excuses-yaml
  entry** plus an **injected devel series** and **stubbed `launchpadlib` reads** (the
  `bug_show` lookup used by `--recheck-bugs`), and assert the resulting `facts.yaml` contains
  the expected normalized fields (versions, `is-candidate`, raw reasons, build status,
  excuse-linked bugs, autopkgtest summary, recheck evidence/flags). Build status and
  autopkgtest are derived from the excuses fixture itself. This is the highest-value, fully
  deterministic seam and covers the heart of Phase 1.

- **Secondary seam — `pmtriage` CLI dispatch / replay.** Assert that `package`, `team`,
  and `execute` route correctly and that `execute` replays a recorded structured
  `action.yaml`, with the orchestrator and the Launchpad executor stubbed so **no real
  Launchpad calls occur in tests**.

- **Explicitly untested by design — the opencode orchestrator/LLM step.** Its output is
  nondeterministic and is not pinned in tests; confidence comes from correct facts and
  playbook content, not from asserting on model output.

- **Prior art:** none yet (greenfield). Establish the fixture-driven script-test pattern
  and the stubbed-`launchpadlib` pattern as the reference for subsequent case scripts (e.g.
  error-signature matchers, which can later be unit-tested directly against log fixtures).

## Out of Scope

- Autonomous, unattended operation (no human gate) — a later goal, not this PRD.
- The sandboxed build-environment system and AI-driven FTBFS *fix* delegation.
- Full implementation/design of the hard cases — each is its own later deep-dive session.
  Implemented so far: `bug-already-linked`, `dependencies-only`, FTBFS, autopkgtest,
  NBS, retry-build (no-build-logs), MIR/component-mismatches, debug-build skill +
  debdiff attachment. Remaining: `failed-to-upload`, dropped-architecture.
- Any heavier orchestration framework (langchain/langgraph/temporal).
- A database. Long-term record-keeping *is* now in scope in one narrow form: an
  append-only run history and archive-population snapshot in the XDG cache
  (`pmtriage metrics`), recording counts, enums and identifiers only — never log
  excerpts or agent prose. It exists to answer "what does the bot catch, what does it
  miss, what does a verdict cost" by measurement instead of argument. Per-package triage
  state remains disposable: once a package migrates we still drop it.
- Asserting on / evaluating LLM output quality in automated tests. Human *reference*
  verdicts are now capturable per fixture (`pmtriage corpus --verdict`), but the eval
  runner that replays them against a model is still future work.
- Batching/parallelism strategy for whole-team runs (noted, deferred).

## Further Notes

- The system is designed to **accrete knowledge**: each deep-dive session adds documented
  cases and deterministic matchers, shifting work from the LLM tier to cheap scripts over
  time.
- Phasing: **Phase 1** delivers the end-to-end thin slice (scaffold + fetch + base-facts +
  orchestrator + human gate + the two trivial cases) on one real package; **Phase 2+**
  tackles one hard case per session. Completed: FTBFS (Phase 2), autopkgtest (Phase 3),
  NBS (Phase 4), retry-build + autopkgtest-history (Phase 5), MIR/component-mismatches
  (Phase 6), dependency-wait-deps improvement (Phase 7), LP writer + debug-build + debdiff
  (Phase 8), full excuses + team-mapping JSON (Phase 9). Next: `failed-to-upload`,
  dropped-architecture.
- Deferred topics to revisit: whole-team run batching/parallelism, error handling when a
  gather script can't fetch, the exact mechanics of proposing new signatures back into
  scripts, and report content/templates for dropped-architecture and other filings.
- A companion living design document exists at `plan.md`; this PRD is the
  user-story/decision view of that same plan. A session handoff lives in `CONTEXT.md`.

## Implementation Status (2026-06-24)

**Phases 1–9 are COMPLETE** (`make all`: ruff + 121 tests green).

**Phase 1 (foundation):** scaffold, fetch, base-facts builder, `pmtriage` wrapper, seeded
playbook, `AGENTS.md`, test suite — proven end-to-end on `acl`.

**Phase 2 (FTBFS):** deterministic build-state disambiguator (`builds.py`) + error-signature
matcher (`buildlog.py`) + reportability gate (unmet-build-dep → nothing-to-do, never
file-bug) + recheck enrichment (`targets-devel-series` from LP series tasks). Validated:
acl→skip, bubblewrap→file-bug, libchewing→nothing-to-do.

**Phase 3 (autopkgtest):** playbook/autopkgtest.md with full decision tree. No new deep-fact
gatherer needed — `facts.yaml` already carries `autopkgtest.counts` + `autopkgtest.regressions`
with log URLs. Validated on `libpsl`: 1 REGRESSION (curl/armhf) correctly identified as a
transient LXD infrastructure fluke → `op: nothing-to-do` with retry hint. Did not misfile.

**Phase 4 (NBS):** playbook/nbs.md — NBS (not built from source) case. Signature: `builds.yaml`
`classification.sub-verdict == nbs`. Action: `op: file-bug` with `subscribers: [ubuntu-archive]`
and tags `<devel-series> update-excuse nbs`. `make all`: ruff + **89 tests** green.

**Phase 5 (retry-build + autopkgtest history):** `op: retry-build` for no-build-logs
FTBFS; autopkgtest history URL captured in `regressions[].history`. Validated on pcsc-lite.

**Phase 6 (MIR):** playbook/mir.md — `component-mismatches` case. Validated on
manpages (move-to-universe) and fonts-font-awesome (full MIR).

**Phase 7 (dependency-wait-deps):** `BuildRecord.dependencies` captures LP's exact missing
dep string; `classify_builds` deduplicates into `dependency-wait-deps`. Validated on libportal.

**Phase 8 (LP writer + debug-build + debdiff):**
- Authenticated LP writer (`file_bug`, `retry_builds`, `attach_patch`) via
  `Launchpad.login_with(…, version="devel")`.
- `skills/debug-build/SKILL.md` — 4-step FTBFS investigation: diagnose → LP search →
  Debian BTS (`querybts`) → upstream VCS (via LP git mirror + `debian/copyright`/`watch`).
  (Note: Step 5, local patch/debdiff generation, is currently DISABLED pending a sandboxed container).
- Human gate shows bug body preview (12 lines).
- Validated: bubblewrap → bug filed; pcsc-lite → builds retried.
- `make all`: ruff + **116 tests** green.

**Phase 9 (full excuses + team-mapping):**
- `pmtriage package <name>` now works for **any** package in proposed (not just team packages)
  by using the full `update_excuses.yaml` (xz-compressed) as the authoritative data source.
- `pmtriage team <name>` uses `package-team-mapping.json` (lightweight JSON,
  `{team: [packages]}`) to enumerate team packages, then intersects with the full excuses.
- By-team YAML completely dropped. `excuses.py` rewritten; `fetch.py` updated.

**Phase 10 (UX, caching, autopkgtest pre-fetch & orchestrator error handling):**
- Unified two-stage caching (facts vs excuses mtime, report vs facts+playbook mtime).
- Parallel pre-fetch (8 workers) in `atp_fetch.py` adds `latest_result` and `failure_excerpt` to `facts.yaml` for each `REGRESSION` entry, eliminating the background-task exit issue in the orchestrator.
- Graceful `OrchestratorError` handling to print errors elegantly on backend failure instead of dumping stack traces.
- Autopkgtest playbook target bug fixed to generate `ubuntu/+source/<package>`.
- `make all`: ruff + **163 tests** green.

**Phase 11 (Architecture Refactor & Agent Skills):**
- Completely replaced monolithic LLM prompting with a strict Python Dispatcher (`orchestrator.py`) that loops through `facts.yaml` and delegates distinct issues to distinct invocations.
- Migrated all `playbook/*.md` files to standardized Agent Skills (`skills/`).
- Refactored human gate to handle a batch of actions sequentially ("Batch Generate, Sequential Review" design).
- `AGENTS.md` now absorbs global rules.

**Phase 12 (Observation layer):**
- Structural autopkgtest log extraction replacing a blind tail that had produced a
  confident, wrong verdict (journal #3). Extraction quality outranks prompt quality.
- Human reference verdicts per fixture (`pmtriage corpus --verdict`), comparing
  `op`/`target`/`tags` and deliberately never prose.
- Append-only run history and archive-population snapshot (`pmtriage metrics`) in the
  XDG cache, with `--export` because that cache is not regenerable inside a disposable
  sandbox VM.
- `classify_parse` separates bad model YAML from a backend outage *without* changing the
  known fail-open — measure before fixing.
- `make all`: ruff + **395 tests** green.

**Backlog (agreed, not yet built):**
- Token accounting: probe which `opencode --format json` event carries assistant text
  (needs a live backend), then enable the already-written NDJSON parser.
- Fail-closed agent output contract to replace the regex-scraped `_extract_yaml`.
- Model-eval runner replaying fixtures against a given model and diffing the reference
  verdicts — the point at which model swaps become measurable (journal #4).
- `pmtriage team` batching/parallelism.
- Reduce cache_read token cost.
- LLM build-log sub-agent (fallback on `diagnosis.label == unknown`).
- `failed-to-upload` case (no live example yet).
- Dropped-architecture case.
- Sandboxed build-environment system to re-enable AI-driven FTBFS patch generation.
- Virtual Environment Migration (replace `subprocess.run(agy)` hack with a `--system-site-packages` venv for native SDK usage).
