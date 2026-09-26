---
name: investigate-arch-restriction-nbs
description: Triage playbook for arch-restriction-nbs
signature: [arch-restriction-nbs, architecture-is-64-bit, architecture-is-little-endian,
            intentional-arch-drop, archive-admin, nbs]
verdict: file-bug
---

# Case: Arch-restriction NBS (intentional architecture exclusion)

## Signature
- `builds.yaml` `classification.sub-verdict` is `arch-restriction-nbs`.
- One or more architectures show `Dependency wait` in the candidate-version builds, and
  **all** unsatisfied build-dependencies are `architecture-is-*` virtual packages (e.g.
  `architecture-is-64-bit`, `architecture-is-little-endian`).
- All other architectures built successfully.
- The `dependency-wait-deps` list in `builds.yaml` contains only `architecture-is-*`
  entries.

## What happened
The maintainer added a build-dependency on an `architecture-is-*` virtual package to
**intentionally stop building on one or more architectures** (e.g. dropping 32-bit
support).  Those virtual packages are unsatisfiable on the excluded architectures by
design — a dep-wait there is permanent, not transient.

Because the previous version built on those architectures, binary packages from it still
exist in the Ubuntu archive.  `proposed-migration` sees the candidate as "missing builds"
on those arches and blocks migration until the stale binaries are removed.  This is an
**archive-admin** removal task, not an FTBFS.

## Why this blocks migration
Britney requires every binary present in the release pocket to also be present in proposed.
When a source intentionally drops an architecture, the old binaries on that architecture
become "NBS" (no longer built from source) and must be removed by an archive admin before
the new source version can migrate.

## Precedence (read `rules.md` first)
- A **covering linked bug wins**: if `facts.yaml` has `linked-bugs`, apply the standard
  `bug-already-linked` check.  Only proceed to the arch-restriction-NBS action when there
  is no covering linked bug.

## Facts to gather
- **`builds.yaml`** (already written by prep for any `missingbuild` reason):
  - `classification.sub-verdict` — must be `arch-restriction-nbs` to apply this case.
  - `classification.dependency-wait` — the excluded architectures.
  - `classification.dependency-wait-deps` — the `architecture-is-*` package(s) that
    triggered the intentional exclusion.
  - `classification.built` — arches that compiled OK (for the bug body).
- **NBS binary names** — from the `facts.yaml` `excuses` lines. Each relevant line looks
  like: `"missing build on <arch>: <binary-pkg> (from <old-version>)"`. Extract the
  unique binary package name(s).
- **Dedupe before filing** (see `rules.md`): the LP bug list is already pre-fetched in
  `builds.yaml` under `classification.lp-bugs` — use it directly. Do **not** run
  `lpcli` yourself. Look for titles or descriptions mentioning NBS, "not built from
  source", "arch exclusion", `architecture-is-64-bit`, or the affected architecture(s).

## Decision logic
1. **Confirm `sub-verdict: arch-restriction-nbs`** — if it is anything else, stop and
   apply the correct case.
2. **Linked-bug check** — if `linked-bugs` is non-empty, apply the standard check.
   With a covering linked bug → **skip**. With an outdated linked bug (per
   `--recheck-bugs`) → flag for human review and proceed.
3. **Dedupe** — search Launchpad.  If a suitable report already exists → **skip**
   (record its bug id).
4. Otherwise → **`file-bug`** against the source package, subscribed to
   `ubuntu-archive` (the team that performs archive removals), tagged
   `<devel-series> update-excuse nbs`.

## Action template

For a new arch-restriction NBS with no covering report:

```yaml
op: file-bug
target: ubuntu/+source/<pkg>
title: "<use builds.yaml classification.bug-title verbatim>"
body: |
  <pkg> was uploaded to <devel-series> as version <candidate-version>.  The new source
  declares a build-dependency on <architecture-is-*-package(s)> to intentionally stop
  building on <excluded-arches>.

  The previous version (<current-version>) built successfully on those architectures,
  leaving the following NBS binaries in the archive that need to be removed:

    <binary package names space-separated, extracted from the "missing build on <arch>: <binary>"
     excuse lines — one space-separated list suitable as arguments to remove-package>

  All other architectures built successfully: <built-arches>.

  Please remove the NBS binaries from the following pocket(s):
  <builds.yaml classification.removal-pockets as a comma-separated list, e.g. "stonking" or "stonking, stonking-proposed">

  <IF classification.changelog-entry is present:>
  The arch restriction is described in the changelog:

  ```
  <builds.yaml classification.changelog-entry verbatim>
  ```

  Relevant proposed-migration excuse lines:
  <relevant "missing build on …" and "arch:… not built yet" lines verbatim, indented two spaces>

  ```
  $ <builds.yaml classification.reverse-depends.runtime.command>
  <builds.yaml classification.reverse-depends.runtime.raw verbatim>
  ```

  ```
  $ <builds.yaml classification.reverse-depends.build.command>
  <builds.yaml classification.reverse-depends.build.raw verbatim>
  ```

  <IF classification.reverse-depends.lookup-ok is false:>
  Do NOT claim the removal is safe: the reverse-dependency lookup failed or
  returned "Unknown package". Say so, and ask the archive admin to run
  `reverse-depends src:<pkg>` before removing.
  <ELSE IF classification.reverse-depends.has-strong-dependents is true:>
  Note: the reverse-dependency scan above lists packages with hard Depends or
  Build-Depends on the NBS binaries.  Those packages will need to be updated
  or removed before the NBS binaries can be safely dropped.
  <ELSE (only Recommends/Suggests or no deps):>
  The reverse-dependency scan shows only Recommends/Suggests (or no dependencies) on
  the NBS binaries, so no other packages need to be updated.
tags: [<devel-series>, update-excuse, nbs]
subscribers: [ubuntu-archive]
```

Notes:
- **`title`** — use `classification.bug-title` from `builds.yaml` **verbatim**. Do not rephrase or add the package name or version.
- **removal-pockets** — use `classification.removal-pockets` verbatim as the list of pockets. Do not guess or add pockets not listed there.
- **changelog-entry** — if `classification.changelog-entry` is present, include it verbatim in a fenced code block. This quotes the maintainer's stated reason for the arch restriction.
- **"NBS binaries"** — use this term throughout the body (Ubuntu archive slang for
  "No longer Built from Source" binaries). Do not say "stale binaries".
- **Binaries list** — space-separated on a single line, extracted from the
  `"missing build on <arch>: <binary-pkg> (from …)"` excuse lines; de-duplicate. This
  format lets the archive admin copy-paste directly as arguments to `remove-package`.
- **Reverse-depends blocks** — render each as a fenced code block with the command on
  the first line prefixed by `$ `, then the raw output verbatim.  Use
  `classification.reverse-depends.runtime.command` and `.build.command` for the command
  lines, and `.runtime.raw` / `.build.raw` for the output.  Do not paraphrase.
- **Strong-dependent warning** — include only when
  `classification.reverse-depends.has-strong-dependents` is `true` (hard `Depends` or
  `Build-Depends` found).  Omit the note entirely when only Recommends/Suggests exist.
- **`target`** is the Ubuntu source package (`ubuntu/+source/<pkg>`).
- **Tags** include the devel-series name from `facts.yaml` (never hardcode it) plus
  `update-excuse` and `nbs`.
- **`subscribers: [ubuntu-archive]`** — routes the bug to the archive admin team.
- **Propose-only:** the authenticated `launchpadlib` writer is a gated follow-up; this
  action is recorded and validated, never filed by the agent.

If a suitable report already exists:

```yaml
op: skip
reason: "Arch-restriction NBS already tracked in bug <id>"
linked-bugs: [<id>]
```
