# Map: pmtriage-next

Label: wayfinder:map

## Destination

A blank-paper design for the whole pmtriage system, charted end to end at low
resolution. The parts the report-only alpha needs are settled first and in
detail, and building starts when they are. The AI-layer details (restriction,
validation, tracing, evals) are settled after, informed by alpha runs. The
first alpha makes no model calls, but every judgement point is designed as a
typed step that a model can fill later.

## Notes

- **Domain**: Ubuntu proposed-migration triage. The pipeline runs unattended
  over everything in proposed and files `update-excuse` bugs for cases that
  rules can identify.
- **Blank paper**: `PRD.md`, `plan.md`, `CONTEXT.md`, `AGENTS.md` and the
  existing code are context material, not constraints.
  `doc/design_journal.md` records what real runs got wrong; weigh it most.
- **Handover material** (outside the repo):
  `~/hacking/handover/pmtriage/startriage-pinot-noir-findings.md` (TL;DR and
  §7–10 first) and
  `~/hacking/ai-hackathon/handover/proposed-migration-triage-design-input.md`
  (only as interpreted by §10 of the findings). The handover's "decisions so
  far" are inputs to re-check, not decisions of this map.
- **Plan only**: this map produces decisions. Building the alpha starts once
  the stage-1 tickets are closed, outside the map.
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
- **Environment**: design happens here (Ubuntu 24.04, Pydantic v1 in apt).
  Implementation targets a resolute base with Pydantic v2.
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
- **Typed steps**: every judgement point has Pydantic input and output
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

## Not yet specified

- **How model calls are run and restricted** (stage 2): harness or direct
  API, tool-less versus tools, call budgets, what "inconclusive" does. Waits
  on [Model access in production](issues/07-model-access-in-production.md)
  and [Judgement points](issues/02-judgement-points.md).
- **Capture record details** (stage 2): what is frozen per model decision,
  size and retention, when the model is not re-asked. The stage-1 part is in
  [Decision record and state store](issues/03-decision-record-and-state-store.md).
- **Evaluation set** (stage 2): who labels, how replay works. Waits on
  [Tracing and evaluation options](issues/08-tracing-and-evaluation-options.md).
- **Hand-off to an investigation layer**: what the filed bug must carry for
  startriage or our own investigator to pick it up; how a team opts in.
- **Follow-up comments on filed bugs** (for example "still failing with the
  next upload"), beyond closing.
- **Autopkgtest regressions**: reported in the round after the alpha
  (Sebastien). Needs its own case rules; `findings.py` and `atp_fetch.py`
  carry over.
- **Notifications**: a Mattermost channel message for builder faults (no
  build log, chroot problem), as frontdesk does.
- **Clients**: run summary format, Mattermost, pinot-noir page.
- **Deployment**: charm, timer cadence, staging environment.
- **Migration of the docs**: what replaces `PRD.md` / `plan.md` /
  `AGENTS.md` once the design is settled.

## Out of scope

- Frontdesk changes (covered by
  `~/hacking/handover/frontdesk/frontdesk-llm-hardening-handover.md`).
- Decision models and fine-tuning (parked in findings §10).
- `retry-build` under a bot account (needs upload rights; a governance
  question, findings §8).
