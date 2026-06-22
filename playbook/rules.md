# Playbook rules (cross-cutting)

These rules apply to **every** case. Read them before classifying any package.

## Source of truth
- **Launchpad is authoritative** for bug existence and status. The base facts in
  `facts.yaml` are a snapshot; when a decision hinges on current Launchpad state, trust
  Launchpad over the snapshot.

## Before filing any bug
- **Check Launchpad for an existing report first** (dedupe). Someone else may already have
  filed. Only file when no suitable report exists.
- Check in the **Ubuntu source-package bug space** for the package, i.e.
  `https://launchpad.net/ubuntu/+source/<pkg>/+bugs` (equivalently the Launchpad API source
  package `ubuntu/+source/<pkg>` — `lpcli bug search --target ubuntu --package <pkg> …`).
  What matters is that the search is scoped to the **Ubuntu** distribution against the
  **corresponding source package**, not upstream/Debian or an unrelated target.
- A bug **linked on the excuse** (see `linked-bugs` in `facts.yaml`) usually means the
  package is already being worked on — but see *Outdated linked bugs* below.

## Tagging
- Tag reports with the **development series name** (from `facts.yaml` `devel-series`, queried
  live from Launchpad — never hardcode it) **plus** `update-excuses`.
- Case-specific extra tags are listed in each case doc (e.g. `ftbfs`).

## Outdated linked bugs
- A linked bug does **not** guarantee the current blockage is covered. Old bugs sometimes
  remain linked while the situation has moved on (new version, different series, a different
  failure).
- By default, a linked bug means **skip** (avoid re-doing triage).
- When run with `--recheck-bugs`, `facts.yaml` carries per-bug **evidence** under
  `linked-bugs[].recheck`: the bug `title`, a `description-excerpt`, the text flags
  `mentions-candidate-version` / `mentions-devel-series`, and — most importantly — the
  **authoritative coverage signal** `targets-devel-series` (with `devel-series-task` /
  `series-tasks` detail). **Judge** whether the bug actually covers the *current* blockers:
  - **`targets-devel-series: true`** — the bug has a Launchpad *task* explicitly targeting
    the devel series (e.g. `acl (Ubuntu Stonking)`, with its own status/assignee). Launchpad
    is authoritative, so this means the bug **already tracks the current blockage** → keep
    **skip**, *even when the text flags are false* (descriptions are often older than the
    series task). Cite the task (series/status/assignee) in `report.md`.
  - Else, fall back to the text flags. If they clearly match the current version/series and
    failure → keep **skip**.
  - If it looks outdated (no devel-series task, older version / different series, neither
    mention flag set, failure type differs) → **do not silently skip**. Flag it for human
    review (note "linked bug may be outdated") **and proceed** to classify the underlying
    blockage from its case playbook, proposing that case's real action. The human-review
    note rides along with the proposed action (e.g. an FTBFS `file-bug` carrying a
    `superseded-bug`/review note); it does **not** replace it with `nothing-to-do`.

## Human gate (never write without approval)
- Always record a human-readable `report.md` and a structured, replayable `action.yaml`.
- `action.yaml` is **op-based**. Phase-1 ops:
  - `op: skip` — already covered; include a `reason`.
  - `op: nothing-to-do` — no action warranted; include a `reason`.
  - `op: file-bug` — propose a fully-specified, replayable bug (e.g. a genuine FTBFS);
    propose-only, validated and recorded, never filed by the agent (see the FTBFS case).
  - `op: retry-build` — propose a build retry (e.g. builder infra problem, no log);
    propose-only, validated and recorded; requires `target`, `arches`, `reason`.
- Never perform a Launchpad write directly; the deterministic executor performs approved
  writes via `launchpadlib`.

## When unsure
- If the package does not clearly match a documented case, classify as **unknown** and
  explain why in `report.md` rather than guessing an action. Propose a new playbook
  signature when you've understood a novel case.
