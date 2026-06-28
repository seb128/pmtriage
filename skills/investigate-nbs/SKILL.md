---
name: investigate-nbs
description: Triage playbook for nbs
signature: [nbs, not-built-from-source, missing-builds, binary-dropped, archive-admin]
verdict: file-bug
---

# Case: NBS (not built from source — binary dropped)

## Signature
- `builds.yaml` `classification.sub-verdict` is `nbs`.
- All architectures in `classification.built` show `Successfully built` for the
  candidate version, yet `classification.missing-arches` still lists arches with
  missing binaries, and `facts.yaml` `reasons` contains `missingbuild`.
- This means the new source version no longer produces one or more binary packages
  that existed in the prior version. The archive still holds those stale binaries
  from the previous upload, so proposed-migration sees "missing builds" even though
  the source itself compiled cleanly.

## Why this blocks migration
proposed-migration requires every binary that existed in the release pocket to be
present in proposed as well. When a source drops a binary, the system cannot find it
and blocks migration until the stale binary is removed by an **archive-admin**.

## Precedence (read `rules.md` first)
- A **covering linked bug wins**: if `facts.yaml` has `linked-bugs`, apply the
  standard `bug-already-linked` check (including `--recheck-bugs` if requested).
  Only proceed to the NBS action when there is no covering linked bug.

## Facts to gather
- **`builds.yaml`** (already written by prep for any `missingbuild` reason):
  - `classification.sub-verdict` — must be `nbs` to apply this case.
  - `classification.built` — arches that compiled OK.
  - `classification.missing-arches` — arches the excuse reports as missing.
- **NBS binary names** — the raw excuse lines in `facts.yaml` `excuses` contain
  the binary package names. Each NBS line looks like:
  `"missing build on <arch>: <binary-pkg> (from <old-version>)"`.
  Extract the unique binary package name(s) from these lines; they are the stale
  binaries that need to be removed.
- **Dedupe before filing** (see `rules.md`): search the Ubuntu source-package bug
  space via `lpcli bug search --target ubuntu --package <pkg>` for an existing NBS
  report. Look for titles or descriptions mentioning NBS, "not built from source",
  or the specific binary name(s).

## Decision logic
1. **Confirm `sub-verdict: nbs`** — if it is anything else, stop and apply the
   correct case.
2. **Linked-bug check** — if `linked-bugs` is non-empty, apply the standard check.
   With a covering linked bug → **skip**. With an outdated linked bug (per
   `--recheck-bugs`) → flag for human review and proceed.
3. **Dedupe** — search Launchpad. If a suitable NBS report already exists → **skip**
   (record its bug id).
4. Otherwise → **`file-bug`** against the source package, subscribed to
   `ubuntu-archive` (the team that performs archive removals), tagged
   `<devel-series> update-excuse nbs`.

## Action template

For a new NBS that has no covering report:

```yaml
op: file-bug
target: ubuntu/+source/<pkg>
title: "<pkg> <candidate-version>: NBS — remove stale binary package(s) from the archive"
body: |
  <pkg> was uploaded to <devel-series> as version <candidate-version>.  The new
  source no longer builds the following binary package(s) that were present in
  <current-version>:

    <NBS binary package name(s), one per line, extracted from the excuse lines>

  All source architectures built successfully (<built-arches>).  The stale
  binary/binaries need to be removed from the <devel-series> proposed pocket (and
  the release pocket if present) so that proposed-migration can advance the package.

  proposed-migration excuse lines:
    <relevant "missing build on …" excuse lines verbatim>
tags: [<devel-series>, update-excuse, nbs]
subscribers: [ubuntu-archive]
```

Notes:
- **`target`** is the Ubuntu source package (`ubuntu/+source/<pkg>`).
- **Binary names** come from the excuse lines, not from `classification.missing-arches`
  (which lists arches, not binaries). Extract the `<binary-pkg>` token from each
  `"missing build on <arch>: <binary-pkg> (from …)"` line; de-duplicate them.
- **Tags** include the devel-series name from `facts.yaml` (never hardcode it) plus
  `update-excuse` and `nbs`.
- **`subscribers: [ubuntu-archive]`** — this is what routes the bug to the archive
  admin team for the removal action.
- **Propose-only:** the authenticated `launchpadlib` writer is a gated follow-up;
  this action is recorded and validated, never filed by the agent.

If a suitable report already exists:

```yaml
op: skip
reason: "NBS already tracked in bug <id>"
linked-bugs: [<id>]
```
