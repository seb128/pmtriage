---
id: bug-already-linked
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
- When `--recheck-bugs` is set, each linked bug also carries `recheck` evidence (title,
  description excerpt, `mentions-candidate-version` / `mentions-devel-series`). Use it per the
  *Outdated linked bugs* rule in `rules.md`.

## Decision logic
1. **Default (no recheck):** classify as **skip** — already being worked on.
2. **With `--recheck-bugs`:** look at each bug's `recheck` evidence:
   - Evidence matches the current candidate version / devel series / failure → **skip**.
   - Evidence looks outdated (older version, different series, different failure, neither
     mention flag set) → classify as **needs-human-review**; explain in `report.md` that the
     linked bug may not cover the current blockers, so there may be real work to do.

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
