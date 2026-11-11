---
name: investigate-debian-removal
description: Triage playbook for packages Debian has removed (from unstable, or from testing)
signature: facts.yaml debian-status.status is removed-from-debian or removed-from-testing
verdict: file-bug
---

# Case: Debian removed the package

## Signature
`facts.yaml` `debian-status.status` is one of:

- `removed-from-debian` — gone from unstable and testing. Strongest signal: the
  Debian maintainer or ftp-masters decided the package should not exist
  (`unstable-removal.reason`, e.g. `ROM; Obsolete`, `RoQA; unmaintained`).
- `removed-from-testing` — still in unstable, but britney removed it from
  testing (`testing-removal.hint`, `testing-removal.bugs`, usually RC bugs).
  Weaker: Debian may fix it and bring it back.

This case runs **before** the package's other blockers are weighed. If the
package should leave Ubuntu (or its release pocket), a bug about its FTBFS or
its autopkgtest regression is wasted work — the reducer will set those aside
when you propose a removal.

## Facts to use
- `debian-status` — status, `suites`, `unstable-removal` (date, url, reason),
  `testing-removal` (date, url, hint, bugs), `tracker`.
- `reverse-depends` — the result of `reverse-depends src:<pkg>` and
  `reverse-depends -b src:<pkg>` against the devel series:
  - `runtime.command` / `runtime.raw`, `build.command` / `build.raw` — quote
    these **verbatim** in the bug.
  - `runtime.depends`, `build.build-depends` — hard reverse-dependencies.
  - `runtime.recommends` / `.suggests` — soft; removal does not break them,
    but they must be **mentioned** (metapackages often carry these).
  - `clean` — true only when the lookup answered and there are no hard
    reverse-dependencies.
  - `lookup-ok: false` — the lookup failed. **Never** call removal safe then.
  - `not-in-release: true` — the package is only in `-proposed` (never
    migrated, or already removed from the release pocket). Nothing in the
    release can depend on it.
- `current-version` / `candidate-version`, `reasons`, `linked-bugs`.

## Decision logic
1. **Linked-bug check** — apply the standard rules (`skills/orchestrator.md`). A linked bug
   that already requests removal → `skip`.
2. **Dedupe** — `lpcli bug search --target ubuntu --package <pkg> --keyword removal`
   and `--keyword remove`. An existing removal request → `skip` with its id.
3. **`removed-from-debian`:**
   - `clean` or `not-in-release` → **`file-bug`: remove from Ubuntu** (template A).
     With `not-in-release`, ask for removal from `-proposed`; otherwise from
     the devel series (release pocket and `-proposed`).
   - hard reverse-dependencies → still `file-bug` (template A), but list them
     prominently: they must be removed or fixed first, and the archive admin
     decides. If some are themselves unlikely to be removable, say so.
   - `lookup-ok: false` and not `not-in-release` → `file-bug` (template A)
     stating that the reverse-dependency check failed and must be run by hand.
4. **`removed-from-testing`:** the package is still maintained in unstable.
   - Read `testing-removal.hint` and `.bugs`. If the bugs are about something
     Ubuntu does not share, or they are closed and the package is likely to
     return, prefer the case playbook for the actual blocker (report
     `nothing-to-do` here and say why).
   - Otherwise → **`file-bug`: delete the candidate from the release pocket**
     (template B) — the Ubuntu analogue of Debian's testing removal: the
     package stays in `-proposed`, and can migrate again once Debian fixes
     it. With `not-in-release` it is already out of the release pocket:
     report `nothing-to-do` with a note instead.
5. When the evidence is contradictory or incomplete → `unknown` and explain.

## Action templates

### A — removal from Ubuntu (package removed from Debian)

```yaml
op: file-bug
target: ubuntu/+source/<pkg>
title: "RM: <pkg> -- removed from Debian (<unstable-removal.reason>)"
body: |
  Please remove <pkg> from <devel-series><" -proposed" if not-in-release>.

  Debian removed it from unstable on <unstable-removal.date>:
    Reason: <unstable-removal.reason>
    <unstable-removal.url>
  <testing-removal line, if any: date, hint, bugs>

  It is stuck in <devel-series>-proposed at <candidate-version>
  (blocked by: <reasons>), and fixing that is not worthwhile for a package
  Debian no longer ships.

  Reverse dependencies in <devel-series>:

    $ <reverse-depends.runtime.command>
    <reverse-depends.runtime.raw verbatim>

    $ <reverse-depends.build.command>
    <reverse-depends.build.raw verbatim>

  <IF recommends/suggests only: "Only Recommends/Suggests (<names>): removing
  <pkg> does not break them, but the metapackages should drop the entries.">
  <IF hard reverse-dependencies: "These must be removed or fixed first: <names>.">
  <IF lookup-ok false: "The reverse-dependency lookup failed; please run the
  commands above before removing.">
tags: [<devel-series>, update-excuse, remove]
subscribers: [ubuntu-archive]
```

### B — delete the candidate from the release pocket (removed from testing)

```yaml
op: file-bug
target: ubuntu/+source/<pkg>
title: "RM: <pkg> from <devel-series> release pocket -- removed from Debian testing"
body: |
  Debian removed <pkg> from testing on <testing-removal.date>
  (<testing-removal.hint>; bugs: <testing-removal.bugs as #N links>).
  It is still in Debian unstable, so this may be temporary.

  Please delete <pkg> from the <devel-series> release pocket (the candidate
  <candidate-version> stays in -proposed and can migrate again once Debian
  fixes it), mirroring the testing removal.

  Reverse dependencies in <devel-series>:

    $ <reverse-depends.runtime.command>
    <reverse-depends.runtime.raw verbatim>

    $ <reverse-depends.build.command>
    <reverse-depends.build.raw verbatim>
tags: [<devel-series>, update-excuse, remove]
subscribers: [ubuntu-archive]
```

Notes:
- **Always quote both `reverse-depends` outputs verbatim** — the archive admin
  reviews exactly that before removing.
- Tags use the devel series from `facts.yaml` (never hardcode it).
- Propose-only: recorded for the human gate, never filed by the agent.
