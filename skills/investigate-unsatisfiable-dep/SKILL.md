---
name: investigate-unsatisfiable-dep
description: Triage playbook for unsatisfiable-dep
signature: [depends, unsatisfiable, uninstallable, broken-dep]
verdict: nothing-to-do
---

# Case: unsatisfiable dependency (broken installability)

## Signature
- `reasons` contains `depends` and no other actionable reasons.
- `facts.yaml` has `unsatisfiable-binaries` (extracted from excuse lines like
  `"<binary>/<arch> has unsatisfiable dependency"`).
- `dependencies.blocked-by` is absent or empty — the blocker is **not** a
  package waiting in proposed, but a dependency in the release pocket that is
  currently **uninstallable** (broken by a recent migration or transition).
- The excuses also list `"uninstallable on arch <arch>"` for the affected arches.

This is distinct from `dependencies-only` (where a dep hasn't migrated yet).
Here the dep exists in the archive but is temporarily broken — a situation
typically caused by a forced migration or an in-progress library transition.

## Facts to gather
- Base facts only. The `unsatisfiable-binaries` list tells you which binaries
  are affected; no deep LP query is needed.

## Decision logic
1. Confirm: `reasons == [depends]`, `unsatisfiable-binaries` is non-empty,
   `dependencies.blocked-by` is absent/empty, no build failures or real
   autopkgtest regressions.
2. If confirmed → **nothing-to-do**: the candidate itself is fine; the archive
   will become installable again once the broken dependency is fixed or the
   transition completes.
3. If there are *also* other reasons (a missing build, a real autopkgtest
   `REGRESSION`), this case does **not** apply — defer to the relevant case.

## Action template
```yaml
op: nothing-to-do
reason: >
  <binary> (and possibly others) has unsatisfiable dependencies because
  a dependency in the release pocket is currently uninstallable (broken
  by a recent migration/transition). No action required; will unblock
  once installability is restored.
unsatisfiable-binaries: [<binary>, ...]
```
(No Launchpad write.)
