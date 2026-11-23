# Map: pmtriage-next

Label: wayfinder:map

## Destination

A blank-paper design for the whole pmtriage system, charted end to end at low
resolution. The parts the report-only alpha needs are settled first and in
detail, and building starts when they are. The AI-layer details (restriction,
validation, tracing, evals) are settled after, informed by alpha runs. The
first alpha makes no model calls, but every interpretation point has a fixed
input and output so that a model can answer it later.

## Notes

- **Domain**: Ubuntu proposed-migration triage. The pipeline runs unattended
  over everything in proposed and files `update-excuse` bugs for cases that
  rules can identify.
- **Blank paper**: the old pipeline's code and docs (the docs deleted by
  [Replace the docs](issues/12-replace-the-docs-for-the-new-system.md),
  still in git history) are context material, not constraints.
  `doc/design_journal.md` records what real runs got wrong; weigh it most.
- **Handover material** (outside the repo):
  `~/hacking/handover/pmtriage/startriage-pinot-noir-findings.md` (TL;DR and
  §7–10 first) and
  `~/hacking/ai-hackathon/handover/proposed-migration-triage-design-input.md`
  (only as interpreted by §10 of the findings). The handover's "decisions so
  far" are inputs to re-check, not decisions of this map.
- **Plan only**: this map produces decisions. Building the alpha happens
  outside the map, slice by slice, in the
  [alpha build plan](build-plan.md).
- **Interview style**: one question per turn, with a recommendation. Do not
  batch. Push back when an answer doesn't hold up; Sebastien is new to LLM
  pipeline design and wants to be challenged.
- **One ticket per session.** When a ticket closes, tell Sebastien plainly
  that it is closed and that the next ticket starts in a new session. Do not
  start the next ticket in the same session. Research tickets run in the
  background and are the exception.
- **Grilling tickets are Sebastien's to answer.** Never answer them yourself.
- **Skills**: `grilling` and `domain-modeling` for every grilling ticket;
  `research` for research tickets. Keep `GLOSSARY.md` current.
- **Environment**: the host is Ubuntu 24.04 (Pydantic v1 in apt).
  Implementation targets a resolute base with Pydantic v2: the Workshop
  container in `.workshop/dev.yaml` (see `AGENTS.md`).
- **Stage 1** tickets are the ones the alpha needs; **stage 2** is the AI
  layer. Each ticket says which.

## Decisions so far

Settled while charting (no ticket):

- **Write control**: no per-action human approval. A policy table decides per
  case whether to file automatically, for which scope (all of proposed, or
  opted-in teams), with a dry-run mode per case. Anything without a row is
  report-only.
- **Account**: the Launchpad identity is configuration (Sebastien's token in
  dev, a bot account in staging). It does not shape the design.
- **Interpretation points**: every interpretation point has Pydantic input and output
  classes. Who fills it (rule, human, model) can change without touching the
  pipeline.
- **No model calls in the first alpha.**
- **Closing its own bugs is in the design**, built right after the first
  round: each filed bug records the condition it was filed for, and pmtriage
  only closes bugs it filed.
- **Investigation and fixes are a downstream layer**, optional per team,
  possibly startriage's pipeline. The filed bug is the hand-off.

<!-- one line per closed ticket below -->

- [Reuse audit](issues/06-reuse-audit.md): the fact-gathering half carries
  over with Pydantic models added; the agent harness, CLI and writer gate do
  not. Plain NBS is not reliably detected today, MIR is detection only, and
  nothing prevents filing a bug twice.
- [Tracing and evaluation options](issues/08-tracing-and-evaluation-options.md):
  recommends our own capture in SQLite with OpenTelemetry field names, and a
  home-made gold set plus differential replay; no framework fits an apt-only
  install.
- [Model access in production](issues/07-model-access-in-production.md):
  OpenRouter with a dedicated, budget-limited API key per system; no opencode
  in the service.
- [What britney reports about binaries](issues/09-what-britney-reports-about-binaries.md):
  a binary dropped in release never blocks; the existing `nbs` rule matches
  no real NBS; `cruft` is a separate blocking case (a leftover binary in
  -proposed); dropped architecture blocks and needs build records to detect.
- [Case catalogue](issues/01-case-catalogue.md): six filing cases (dropped
  architecture in two variants, leftover binary, FTBFS, missing from Ubuntu,
  MIR requirement), each with scope, wait and starting mode; a package can
  match several; autopkgtest and Debian removal are report-only.
- [Interpretation points](issues/02-judgement-points.md): "judgement" is
  now *interpretation*; the alpha has two points, failure extraction (with
  builder failure merged in, excerpt checked verbatim) and bug coverage (one
  bug per call); unsure also comes from failed checks; model tools may only
  read the point's own input.
- [Dedupe and bug lifecycle](issues/04-dedupe-and-bug-lifecycle.md):
  candidates are excuse-linked plus case-tag and `update-excuse` bugs;
  a three-rule coverage heuristic, unsure is report-only; one bug per
  (source, case, blockage start), closed on fix evidence (Invalid if
  deleted from -proposed), human closes and reopens respected.

- [Decision record and state store](issues/03-decision-record-and-state-store.md):
  one SQLite store (logs as hash-named files); intent rows around every
  Launchpad write; four record levels every run; typed snapshots;
  versioned, never-rewritten payloads; own-bug record with sticky human
  flags; append-only annotations from the alpha; one run at a time.

- [Write safeguards and policy configuration](issues/05-write-safeguards-and-policy-configuration.md):
  a TOML policy row per case with mode and cap per write kind (`file`,
  `close`, `update-own`, `update-other`); `--dry-run` default,
  `--interactive` for bring-up with answers as annotations; running caps
  (at least 10); one writer holds the token; a stop file; promotion by
  judgement backed by figures.

- [Alpha annotation and review tooling](issues/10-alpha-annotation-and-review-tooling.md):
  interactive `n` says which part was wrong and `y` marks every answer
  behind the proposal right; `pmtriage review` prompts over three sampled
  buckets interactive runs cannot show; accuracy per point and answerer
  version in raw counts; per-run promotion report; review never writes.

- [Point the docs at the map](issues/11-point-the-docs-at-the-map.md):
  `AGENTS.md` now points at this map; the old orchestrator rules live in
  `skills/orchestrator.md`; `PRD.md`, `plan.md` and `CONTEXT.md` carry a
  superseded banner.

- [Replace the docs for the new system](issues/12-replace-the-docs-for-the-new-system.md):
  no PRD or plan of its own (the map and the build plan are those);
  `PRD.md`, `plan.md`, `CONTEXT.md` and `doc/SANDBOX.md` deleted; short
  `README.md` and `AGENTS.md` that point here; the journal goes on with
  alpha lessons; four terms added to the glossary.

- [New dependency not built on i386](issues/13-new-dependency-not-built-on-i386.md):
  a new case, *allowlist needed*, for partial architectures (a config list,
  `i386` today): a dependency built elsewhere whose source has no build
  record there; one bug per dependency with a task per blocked package,
  neutral title, both remedies, the sources enabling would pull in;
  missing from Ubuntu narrowed to no index on any architecture. Amended
  2026-11-23 after review: version binding, exact closure, per-task own
  bugs, a `declined` outcome, dependency waits followed down the chain.

## Not yet specified

- **How model calls are run and restricted** (stage 2): harness or direct
  API, call budgets, pre-cut log versus grep for failure extraction.
  Tools may only read the point's own input
  ([Interpretation points](issues/02-judgement-points.md)). Answers come
  back as JSON parsed straight into the answer class, never YAML (YAML 1.1
  turns `yes` into `True`, which lax validation accepts as bug #1); the
  class forbids unknown keys, so an answer that copies input vocabulary
  fails its check and is unsure (the old LLM output did this on 13 of 26
  skip actions). Whether OpenRouter models honour a JSON-schema response
  format is to verify per model; validate regardless.
- **Capture record details** (stage 2): the model-call table's columns
  (OpenTelemetry GenAI names where one exists), size and retention, and
  when an answer is reused instead of re-asking the model (matching input
  hash and answerer version). The store it extends is settled in
  [Decision record and state store](issues/03-decision-record-and-state-store.md).
- **Evaluation set** (stage 2): who annotates, how replay works. Waits on
  [Tracing and evaluation options](issues/08-tracing-and-evaluation-options.md).
  Re-scoring stored annotations against a new answerer version belongs
  here. The stage-1 part is settled in
  [Alpha annotation and review tooling](issues/10-alpha-annotation-and-review-tooling.md).
- **Hand-off to an investigation layer**: what the filed bug must carry for
  startriage or our own investigator to pick it up; how a team opts in.
- **Follow-up comments on filed bugs** beyond closing and the
  condition-changed comment decided in
  [Dedupe and bug lifecycle](issues/04-dedupe-and-bug-lifecycle.md) (for
  example a nudge when a bug sits untouched for weeks).
- **Autopkgtest regressions**: reported in the round after the alpha
  (Sebastien). Needs its own case rules; `findings.py` and `atp_fetch.py`
  carry over.
- **New dependency not built on a full architecture** (stage 1,
  2026-11-23): a dependency Ubuntu deliberately does not build on one of
  the package's full architectures (7 in run 43, design journal #27),
  report-only since ticket 13. Ticket:
  [New dependency not built on a full architecture](issues/14-new-dependency-not-built-on-a-full-architecture.md).
- **Uninstallable build-dependency culprit**: when a build fails at
  `install-deps`, find the package that is uninstallable and file a bug
  against it, also affecting the blocked package (Sebastien, after the
  first round). Picking the culprit is an interpretation point.
- **Human review queue** (stage 2 or later, Sebastien, as in startriage):
  a human answers the interpretation points left unsure, with the model's
  answer as the recommendation; each answer is recorded as an annotation.
  Unsure answers only, never an approval step for filings. Needs a
  named reviewer. Likely a fourth bucket of `pmtriage review`
  ([Alpha annotation and review tooling](issues/10-alpha-annotation-and-review-tooling.md)).
- **Notifications**: a Mattermost channel message for builder faults (no
  build log, chroot problem), as frontdesk does. Also an operator alert
  when a lookup fails systemically (most packages in a run, or N runs in a
  row): a sign of an API change, expired token or outage. Its audience is
  whoever runs pmtriage; channel to choose with Deployment.
- **Clients**: run summary format, Mattermost, pinot-noir page.
- **Deployment**: charm, timer cadence, staging environment; backup of
  the state store (including the `-wal` file), the one-run lock,
  retention; whether a crashed run resumes instead of re-evaluating every
  package (a 5k-package run takes hours, and Launchpad can fail late in
  it).
- **Where the design lives**: this map, its tickets and the build plan
  stay in `.scratch/` while the map is open and the alpha is built; move
  them somewhere permanent (for example `doc/design/`) when the map
  closes or the alpha ships, fixing the links in `README.md` and
  `AGENTS.md`.

## Out of scope

- Frontdesk changes (covered by
  `~/hacking/handover/frontdesk/frontdesk-llm-hardening-handover.md`).
- Decision models and fine-tuning (parked in findings §10).
- `retry-build` under a bot account (needs upload rights; a governance
  question, findings §8).
