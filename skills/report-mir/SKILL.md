---
name: report-mir
description: Triage playbook for mir
signature: [mir, main-depends-universe, component-mismatch, universe-dependency, cannot-depend]
verdict: file-bug
---

# Case: main cannot depend on universe (MIR needed)

## Signature

- `facts.yaml` `reasons` contains `depends`, **and**
- `facts.yaml` `component-mismatches` is present with one or more entries whose
  `dep-component` is `universe`.
- Each entry names the **binary package** in `main` that gained the new dependency
  (`binary`) and the **universe package** it now depends on (`dep`).

## What this means

A binary package that lives in the `main` component now depends (directly or
transitively) on a package that is only in `universe`. Ubuntu's component policy
forbids `main` packages from depending on `universe` ones. Proposed-migration blocks
the source until one of these is true:

1. The universe dependency is promoted to `main` (via a **Main Inclusion Review**).
2. The dependency is removed or made optional.

## Precedence (read `rules.md` first)

A covering **linked bug** short-circuits everything → `op: skip`.

**Multi-reason packages**: if `reasons` also contains `autopkgtest`, the MIR
question only settles the `depends`/component-mismatch part. After resolving the
MIR step (existing bug → note it; no bug → propose file-bug), continue to
`skills/investigate-autopkgtest/SKILL.md` for the autopkgtest part. Do **not** produce `op: skip`
for the whole package when autopkgtest regressions remain unaddressed.

## Facts to gather — in order of cost

### Step 1 — Check for an existing MIR bug (cheap, do this first)

For each universe `dep` in `component-mismatches`, search Launchpad:

```
lpcli bug search --target ubuntu --package <dep> --tag mir
```

- **MIR bug found** → `op: skip` (MIR already in progress; note the bug id).
- **No MIR bug** → continue to Step 2.

### Step 2 — Is the offending binary new? Can it go to universe instead?

Check whether the binary that carries the universe dependency (`binary` in
`component-mismatches`) existed in the **current (release) version**:

- If the release version (`current-version`) also ships `<binary>`, it was
  already in main → moving it to universe is a larger change; jump to Step 3
  (MIR or dep removal).
- If `<binary>` is **new** (not present in `current-version`) → check whether
  anything already in `main` reverse-depends on it:

  ```
  reverse-depends -r stonking <binary>
  ```

  (`reverse-depends` is from `ubuntu-dev-tools`; `-r` scopes to the release
  pocket.) If the binary is only in proposed and not yet published, this will
  return a "not published" error or empty result — that itself confirms nothing
  in the released archive depends on it. The simplest fix is to **move
  `<binary>` to universe** via an archive-admin component override — far easier
  than a MIR. Propose this path first.

  Only if `reverse-depends` shows main packages depending on `<binary>` does a
  MIR become necessary.

### Step 3 — Understand where the dependency came from

(Reached only when the binary was already in main, or when it is new but
required by something in main.)

The goal is to understand whether the new dependency is intentional (came from
an upstream/Debian change) and therefore warrants a MIR, or accidental (could
be removed without loss of functionality).

**2a. Debian changelog** (cheapest — try first):

The `dep` was added somewhere between `current-version` and `candidate-version`.
Fetch the changelog for the **source** package (the main package, not the dep):

```sh
# Ubuntu changelogs service (works for packages already published):
curl -sL "https://changelogs.ubuntu.com/changelogs/pool/main/<prefix>/<pkg>/<pkg>_<candidate-version>/changelog" | head -80

# Debian changelogs (reliable for Debian syncs):
curl -sL "https://packages.debian.org/changelogs/pool/main/<prefix>/<pkg>/<pkg>_<candidate-version>/changelog" | head -80
```

Where `<prefix>` follows Debian convention: first letter for most packages,
`lib<c>` for `lib*` packages (e.g. `libfoo` → `libf`). This is already embedded
in the log URLs in `facts.yaml` if autopkgtest entries are present.

Look for the changelog entry (between `current-version` and `candidate-version`)
that introduced the new `Depends` on `<dep>`. Most of the time the reason is
clearly stated (e.g. "Add support for X", "New optional feature using Y").

**2b. debdiff** (if changelog is not informative):

A diff between the two versions' source packages shows exactly what changed in
`debian/control`. Not yet automated — note "debdiff needed" in `report.md`.

**2c. Debian VCS** (if debdiff is insufficient):

The `Vcs-Browser` field in `debian/control` of the candidate source points to the
upstream Debian packaging repository. The git log or blame for `debian/control`
between the two version tags will show who added the dependency and why.
Use `lpcli source show <pkg>` or fetch from `https://tracker.debian.org/pkg/<pkg>`
to find the VCS URL.

### Step 3 — Assess the dependency

Based on what you found:

- **Clearly intentional and needed** (new feature, upstream requirement) → MIR is
  the right path; proceed to propose `file-bug`.
- **Could be made optional** (optional feature flag, weak dependency, `Suggests`
  instead of `Depends`) → note in `report.md` as an alternative to MIR; propose
  `file-bug` and flag the alternative.
- **Accidental / wrong** (shouldn't be there, upstream packaging mistake) → classify
  as `op: unknown` and explain; human decision needed before filing anything.

## Decision logic

1. **Linked-bug check** (see `rules.md`).
2. **MIR dedupe** (Step 1 above). Existing MIR → `op: skip`.
3. **New binary check** (Step 2 above).
   - Binary is new AND nothing in main requires it → `op: file-bug` to move
     binary to universe (archive-admin override). **Stop here — do not file a
     MIR.**
   - Binary is new but required by main, or binary already existed in main →
     continue.
4. **Changelog / debdiff investigation** (Steps 3a–3c). Understand origin.
5. **Assess** (Step 4). Determine if MIR is warranted.
6. **Propose action** (see templates below).

## Action templates

### Move binary to universe (new binary, no main rdeps — preferred path)

Filed against the **source package** (not the universe dep), requesting an
archive-admin component override for the offending binary.

```yaml
op: file-bug
target: ubuntu/+source/<pkg>
title: "<pkg>: please move <binary> to universe"
body: |
  <pkg> <candidate-version> in <devel-series> introduces a new binary package
  <binary> that depends on <dep>, which is in universe. This blocks <pkg> from
  migrating.

  <binary> is a new binary (not present in <current-version>). Nothing in main
  currently depends on it, so the appropriate fix is to move <binary> to
  universe via a component override rather than filing a MIR for <dep>.

  proposed-migration excuse:
    <excuse line(s) from facts.yaml>
tags:
  - <devel-series>
  - update-excuse
subscribers:
  - ubuntu-archive
```

### MIR bug (binary already in main, or required by main — no existing MIR)

The MIR bug is filed **against the universe package** that needs to be promoted,
not against the main package that depends on it.

```yaml
op: file-bug
target: ubuntu/+source/<dep>
title: "<dep>: MIR for <pkg>"
body: |
  <pkg> <candidate-version> in <devel-series> now depends on <dep>, which is
  currently in universe. This blocks <pkg> from migrating to <devel-series>.

  Dependency origin: <one-line summary from changelog, e.g.
    "Added in <pkg> <candidate-version> changelog: <reason>">

  The binary <binary> in main requires <dep>:
    <excuse line(s) from facts.yaml>

  Please review <dep> for main inclusion so that <pkg> can migrate.

  MIR process: https://documentation.ubuntu.com/project/MIR/main-inclusion-review/
tags:
  - <devel-series>
  - update-excuse
  - mir
subscribers:
  - ubuntu-mir
```

Notes:
- `target` is the **universe package** (`ubuntu/+source/<dep>`), not the main pkg.
- `subscribers: [ubuntu-mir]` routes the bug to the MIR team.
- Tags: `<devel-series> update-excuse mir`.
- **Propose-only** — the authenticated `launchpadlib` writer is a gated follow-up.

### Skip (existing MIR already open)

```yaml
op: skip
reason: "MIR already tracked in bug <id> for <dep>"
linked-bugs: [<id>]
```
