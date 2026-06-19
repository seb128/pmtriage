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
  `linked-bugs[].recheck` (the bug `title`, a `description-excerpt`, and the flags
  `mentions-candidate-version` / `mentions-devel-series`). **Judge** whether the bug actually
  describes the *current* blockers:
  - If the evidence clearly matches the current version/series and failure → keep **skip**.
  - If it looks outdated (e.g. describes an older version or a different series, neither
    mention flag set, failure type differs) → **do not silently skip**; report it as "linked
    bug may be outdated — needs human review" so real work isn't hidden.

## Human gate (never write without approval)
- Always record a human-readable `report.md` and a structured, replayable `action.yaml`.
- `action.yaml` is **op-based**. Phase-1 ops:
  - `op: skip` — already covered; include a `reason`.
  - `op: nothing-to-do` — no action warranted; include a `reason`.
  - (Write ops such as `op: file-bug` arrive in later phases.)
- Never perform a Launchpad write directly; the deterministic executor performs approved
  writes via `launchpadlib`.

## When unsure
- If the package does not clearly match a documented case, classify as **unknown** and
  explain why in `report.md` rather than guessing an action. Propose a new playbook
  signature when you've understood a novel case.
