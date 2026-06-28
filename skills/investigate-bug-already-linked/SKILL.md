---
name: investigate-bug-already-linked
description: Triage playbook for bug-already-linked
signature: [linked-bugs, update-excuse, already-being-worked-on]
verdict: skip
---

# Case: bug already linked

## Signature
- `facts.yaml` has a non-empty `linked-bugs` list (typically sourced from
  `policy_info.update-excuse`).
- This means a bug is already tracked against this package's migration excuse, so the
  blockage is presumably already being worked on.

## Facts to gather
- Base facts only, by default — the presence of `linked-bugs` is enough to classify.
- When `--recheck-bugs` is set, each linked bug also carries `recheck` evidence: title,
  description excerpt, the text flags `mentions-candidate-version` / `mentions-devel-series`,
  and the authoritative `targets-devel-series` signal (plus `devel-series-task` /
  `series-tasks`). Use it per the *Outdated linked bugs* rule in `rules.md`.

## Decision logic
1. **Default (no recheck):** classify as **skip** — already being worked on.
2. **With `--recheck-bugs`:** look at each bug's `recheck` evidence, strongest signal first:
   - **`targets-devel-series: true`** (the bug has a task on the devel series) → **skip**;
     the bug already tracks the current blockage. Cite the task in `report.md`. This holds
     even if the text flags are false (the description may predate the series task).
   - Else, text flags match the current candidate version / devel series / failure → **skip**.
   - Else (no devel-series task, outdated text: older version, different series, different
     failure, neither mention flag set) → **do not silently skip**. Flag for human review
     **and proceed** to classify the underlying blockage from its case playbook, proposing
     that case's real action (per *Outdated linked bugs* in `rules.md`).

## Action template
- Skip:
  ```yaml
  op: skip
  reason: "bug <id> already linked on the excuse (already being worked on)"
  linked-bugs: [<id>, ...]
  ```
- Needs human review (outdated link suspected):
  ```yaml
  op: nothing-to-do
  reason: "linked bug <id> may be outdated (<why>); flagged for human review"
  linked-bugs: [<id>, ...]
  ```
  (No Launchpad write in either case during Phase 1.)
