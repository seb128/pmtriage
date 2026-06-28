---
name: investigate-dependencies-only
description: Triage playbook for dependencies-only
signature: [depends, blocked-by, waiting-on-dependencies, no-problems]
verdict: nothing-to-do
---

# Case: dependencies only

## Signature
- The package is blocked **solely** because it is waiting on other packages to migrate —
  there is nothing wrong with the package itself.
- In `facts.yaml`:
  - `reasons` is a subset of `{depends}` (no `missingbuild`, no `autopkgtest` regressions).
  - `dependencies.blocked-by` is non-empty (the packages it waits on).
  - No `missing-builds`, and `autopkgtest.regressions` is empty/absent.

## Facts to gather
- Base facts only. No deep gathering: this is a "just wait" situation.

## Decision logic
1. Confirm the signature: the only reason is `depends`, there are `blocked-by` entries, and
   there are no build failures or autopkgtest regressions.
2. If confirmed → **nothing-to-do**: the package will migrate once its dependencies do.
3. If there are *also* other reasons (a missing build or an autopkgtest regression alongside
   the dependency), this case does **not** apply — defer to the relevant case (or `unknown`).

## Action template
```yaml
op: nothing-to-do
reason: "blocked only on dependencies: <blocked-by list>; will migrate once they do"
blocked-by: [<pkg>, ...]
```
(No Launchpad write.)
