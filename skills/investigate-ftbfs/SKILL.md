---
name: investigate-ftbfs
description: Triage playbook for ftbfs
signature: [missingbuild, missing-builds, fails-to-build, ftbfs, failed-to-build]
verdict: file-bug
---

# Case: FTBFS (fails to build from source)

## Signature
- `facts.yaml` `reasons` contains `missingbuild`, and/or `missing-builds` lists
  `on-architectures`.
- **This alone is NOT enough.** `missingbuild` is ambiguous: the *same* excuse
  line — `missing build on <arch>: <bin> (from <oldver>)` — appears for a genuine
  FTBFS, an **NBS** (a binary the new source no longer builds), and a package
  that is simply **still building**. They are indistinguishable from the excuses
  text. You **must** confirm the candidate version's real build state from
  Launchpad before classifying (see *Facts to gather*).

## Precedence (read `rules.md` first)
- A **covering linked bug wins**: if `facts.yaml` has `linked-bugs` and they are
  not judged outdated, this is `bug-already-linked` → **skip**. Apply FTBFS only
  when there is **no** linked bug, or `--recheck-bugs` judges the linked bug
  **outdated** (per the *Outdated linked bugs* rule).

## Facts to gather (deep facts)
- **Build records for BOTH the candidate and the release version** — the
  deterministic prep writes `reports/<pkg>/builds.yaml` (via `launchpadlib`):
  per-arch `state` (the verbatim Launchpad `buildstate`) + `buildlog_url`, plus a
  `classification` block with a `sub-verdict`. The release-pocket records drive
  the **regression check** (below). This is the linchpin that disambiguates the
  states.
- **For a reportable FTBFS, the deterministic prep already runs the matcher.**
  `builds.yaml`'s `classification.diagnosis` carries the failure `label`,
  `confidence`, an `evidence` line, and a `per-arch` breakdown — produced by the
  deterministic error-signature matcher (`scripts/pmtriage_lib/buildlog.py`) over
  the regressing arches' build logs (e.g. `testsuite-failure`,
  `unmet-build-dependency`, `dpkg-gensymbols-mismatch`, …). **Use this label and
  evidence verbatim in the bug body — do not invent a diagnosis or re-read logs.**
  - For **every** reportable FTBFS invoke the **`skills/debug-build` sub-skill**
    (clean context window). It deepens the diagnosis, searches Ubuntu LP / Debian
    BTS / upstream for existing reports and fixes, and optionally proposes a patch.
    Its structured verdict drives the action:
    - `existing-ubuntu-bug` → `op: skip` (linked bug)
    - `fix-in-debian` → `op: file-bug` enriched with merge/sync suggestion
    - `fix-upstream` → `op: file-bug` enriched with cherry-pick info
    - `patch-proposed` → `op: file-bug` with the patch attached
    - `unable-to-patch` → `op: file-bug` with root-cause diagnosis only
- **Dedupe before filing** (see `rules.md`): search the Ubuntu source-package bug
  space via `lpcli bug search --target ubuntu --package <pkg>` for an existing
  `ftbfs` report. (The `debug-build` sub-skill already does this.)

## Regression check (release pocket)
- A build failure is only worth a bug if the **candidate introduced it**. Compare
  against the release pocket: if an arch **already failed to build with the
  current/release version** and still fails, it is **not a regression** — mention
  it but **do not file a bug**.
- `builds.yaml`'s `classification` splits failing arches into `regressions`
  (newly failing — reportable) and `pre-existing-failures` (failing before too —
  mention only).

## Build states — only one is a reportable FTBFS
Read `builds.yaml`'s `sub-verdict`. The candidate's build state decides:

1. **`ftbfs`** — at least one arch **newly** fails (`Failed to build` that did not
   fail in the release pocket). This is the **only** build state that can be a
   reportable FTBFS — **but** first check `classification.reportable-ftbfs`: a
   `Failed to build` whose log shows an **unmet build-dependency** is not a code
   regression and routes to **nothing-to-do** (see *Decision logic* step 0).
2. **`ftbfs-not-regression`** — arches fail to build, but they were **already
   failing** with the release version → **nothing-to-do**; mention the
   pre-existing failure in `report.md`, do not file a bug.
3. **`failed-to-upload`** — `Failed to upload` is a **packaging** problem, not a
   build one, so the build log is irrelevant; it deserves a bug carrying the
   **upload log/error**. Different case → out of scope here: classify as
   **unknown** and say so (so it is not misfiled as FTBFS).
4. **`chroot-problem`** — `Chroot problem` is an **infrastructure flake**; the
   build should simply be **retried**, not reported → **nothing-to-do** (needs a
   build retry); do not file a bug.
5. **`transient`** — `Needs building` / `Currently building` / `Uploading build`:
   it just hasn't finished yet → **nothing-to-do** (it will resolve).
6. **`nbs`** — everything built OK, yet binaries are still reported missing: the
   new source no longer produces them. This is an **archive-admin** task to
   remove the stale NBS binary (`ubuntu-archive`), **not** an FTBFS. Stop here
   and apply **`skills/investigate-nbs/SKILL.md`** instead — do not misfile as FTBFS.
7. **`arch-restriction-nbs`** — `Dependency wait` on `architecture-is-*` virtual
   packages only (e.g. `architecture-is-64-bit`, `architecture-is-little-endian`).
   The maintainer intentionally stopped building on those architectures; the dep-wait
   is permanent by design. Stale binaries from the previous version still live in the
   archive and must be removed by an archive admin — this is functionally NBS, not
   FTBFS. Stop here and apply **`skills/investigate-arch-restriction-nbs/SKILL.md`** instead.
8. **`dependency-wait`** — `Dependency wait` on a real (non-arch-restriction) missing
   build-dep: treat as **nothing-to-do** (builds will proceed automatically once the
   missing build-deps land). The exact missing packages are in `builds.yaml` under
   `classification.dependency-wait-deps` (provided directly by Launchpad — do **not**
   parse build logs to find them; apt output lists cascade failures, not the root cause).
9. **`superseded`** — a newer source has superseded this one → **nothing-to-do**.
10. **`none`** / unclear → **unknown**; explain what the build states show.

## Decision logic (only for `sub-verdict: ftbfs`)
0. **Gate on `classification.reportable-ftbfs` first.** The deterministic prep
   may find the build failed for a reason that is **not** the candidate's own code:
   - **`reportable-ftbfs: false` with `no-build-logs: true`** — no build log is
     available for any regressing architecture. Main-archive build logs **do not
     expire**; a missing log means the builder crashed or the job was lost before
     producing output. This is a **Launchpad builder/infra problem**, not a code
     failure. The fix is to **retry the build** — propose `op: retry-build`; do
     **not** file a bug.
   - **`reportable-ftbfs: false` with `diagnosis.label: unmet-build-dependency`** —
     the build is waiting on **uninstallable build-dependencies** (the package's
     source is probably fine). Do **not** file a bug against this package →
     **nothing-to-do**; name the blocking dep(s) from
     `classification.blocked-build-deps` in `report.md` (they are usually stuck in
     proposed / NBS / FTBFS themselves, and the build will pass once they clear).
   Only continue below when `reportable-ftbfs` is true.
1. Dedupe-search Launchpad. If a suitable report already exists → **skip**
   (record its bug id).
2. Else use the recorded `classification.diagnosis` and propose **`file-bug`**,
   covering the `regressions` arches only.

## Action template

For a genuine, regressing, non-duplicate FTBFS:

```yaml
op: file-bug
target: ubuntu/+source/<pkg>
# Title: only add " on <arches>" when the failure is architecture-specific
# (a subset). If it fails on every architecture, omit the arch list entirely.
title: "<pkg> <candidate-version> FTBFS[ on <arches>]"
body: |
  <pkg> <candidate-version> fails to build from source in <devel-series>.

  Regressing architectures (built before, fail now): <regressions>.
  Build log(s):
    - <buildlog-url per regressing arch>
  Diagnosis (deterministic matcher): <label> — <evidence line>.
tags: [<devel-series>, update-excuse, ftbfs]
subscribers: []
```

Notes:
- **Title arches:** mention `on <arches>` only when the FTBFS is specific to some
  architectures. If it fails on **all** architectures, drop the arch list — it
  adds nothing.
- Report the `regressions` arches; if some arches are `pre-existing-failures`,
  note them as context but they do not justify the bug on their own.
- Tags come from `facts.yaml` `devel-series` (never hardcode the series name) plus
  `update-excuse` and `ftbfs`.
- `target` is the **Ubuntu source package** (`ubuntu/+source/<pkg>`).
- Plain FTBFS needs no special subscriber (NBS / dropped-architecture would add
  `ubuntu-archive`).
- **Propose-only:** the authenticated `launchpadlib` writer is a gated follow-up,
  so `file-bug` is recorded and validated but not executed yet.

If a suitable report already exists:

```yaml
op: skip
reason: "FTBFS already tracked in bug <id>"
linked-bugs: [<id>]
```

If the build failed on an **unmet build-dependency** (`reportable-ftbfs: false`):

```yaml
op: nothing-to-do
reason: >
  <pkg> <candidate-version> fails to build because build-dependencies are not
  installable (<blocked-build-deps>), not a regression in its own source. The
  build will pass once those dependencies become installable.
blocked-build-deps: [<dep>, ...]
```

If **no build log is available** (`reportable-ftbfs: false`, `no-build-logs: true`):

```yaml
op: retry-build
target: ubuntu/+source/<pkg>
series: <devel-series>
version: <candidate-version>
arches: [<regressing-arches>]
reason: >
  <pkg> <candidate-version> failed to build on <arches> with no build log.
  Main-archive logs do not expire; a missing log means the builder crashed or
  the job was lost before producing output. This is a Launchpad infra problem,
  not a code failure. Retrying the build should resolve it.
```
