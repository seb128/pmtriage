# Case catalogue

Type: grilling
Stage: 1
Status: resolved

## Question

Which blockage cases does the alpha handle? For each: the facts that identify it without judgement, the bug it files (target, title, body, tags, subscribers), and its default row in the policy table (scope, automatic / dry-run / report-only).

Starting candidates: NBS, arch-restriction NBS, new MIR requirement, regressing FTBFS, bug already linked, dependencies only, Debian removal, autopkgtest regressions. The existing dispatcher (`scripts/pmtriage_lib/orchestrator.py`), `builds.py` sub-verdicts and `skills/*/SKILL.md` are context.

## Comments

- 2026-11-09, from the [Reuse audit](06-reuse-audit.md): the current `nbs`
  sub-verdict misfires on what looks like riscv64 publication lag
  (`cracklib2`, `libheif`); the excuses' `old-binaries` key and the `cruft`
  reason are unused and may be the right signal. "Dependencies only" fires on
  any `depends` without a mismatch. MIR has no facts separating a MIR from
  move-to-universe.
- 2026-11-09, Sebastien agreed the first cut, each case still to be
  discussed on its own:
  - **Files a bug**: arch-restriction NBS, regressing FTBFS.
  - **Dry-run until the rule is proven**: plain NBS, new MIR requirement.
  - **Recognised, nothing to file**: bug already linked; waiting only on
    dependencies; build in progress or waiting on a build-dependency.
  - **Report-only**: Debian removal, autopkgtest regressions, anything
    unrecognised.
  - Sebastien: waiting on a dependency may be worth reporting, for example
    when the needed package is not in Ubuntu at all. So "waiting on
    dependencies" needs sub-cases.
- 2026-11-09, decided: **Dropped architecture** is one case (replaces
  "arch-restriction NBS"). Recognised either by a dependency wait on
  `architecture-is-*` only (files automatically), or by a narrowed
  Architecture field with no build record (starts in dry-run; the `.dsc` is
  a likely source for the comparison, an implementation detail). It applies
  whatever the state of the other architectures, which the bug body reports.
  Bug: existing template, against the source package, tags
  `<series> update-excuse nbs`, `ubuntu-archive` subscribed. Hard reverse
  dependencies add a note; a failed reverse-dependency lookup means nothing
  is filed and the package goes to the run summary.
- 2026-11-09, principle: a package can match several cases at once; each is
  judged independently and gets its own bug.
- 2026-11-10, decided: **Regressing FTBFS**. Rule: a build of the new
  version is "Failed to build" on an architecture where the release version
  built. Not this case: already failing in release; failure caused by an
  uninstallable build-dependency; no build log or chroot problem (builder
  fault, run summary only); build pending or running. Bug: one per source
  package and version covering all regressing architectures, against the
  source package, tags `<series> update-excuse ftbfs`, no subscribers; body
  has the regressing architectures with log links, already-failing
  architectures as context, and the matcher's label and log line when it
  found one. Scope: opted-in teams.
- 2026-11-10, decided: **waiting before filing**. A minimum time a problem
  must have stood, set per case in the policy table. 24 hours for FTBFS;
  none for dropped architecture.
- 2026-11-10, decided: **assigning FTBFS bugs**. Direct upload: assign to the
  uploader. Sponsored upload: assign to the author of the change, subscribe
  the sponsor. Automatic sync from Debian: unassigned. If the bot lacks the
  right to assign, it subscribes the same people instead. Assignment is part
  of what a team opts into. To verify: whether assigning an Ubuntu bug to
  someone else requires `ubuntu-bugcontrol` membership.
- 2026-11-10, from [What britney reports about binaries](09-what-britney-reports-about-binaries.md):
  "plain NBS" as charted does not exist as a blocker. To decide: drop it from
  the catalogue; add a case for the `cruft` reason (leftover binary in
  -proposed); recognise "built, held in NEW" and "built, not yet published"
  as nothing-to-file. The dropped-architecture second variant must look
  across all publications of the version, not one publication's builds.
- 2026-11-10, decided: **New MIR requirement**. Rule: the excuses say a
  binary of this package in main depends on a package in universe. Starts in
  dry-run. Sebastien's practice for the bug:
  - check for an existing report first;
  - one bug affecting both the package that added the dependency and the
    package that may need a MIR;
  - the task on the package-to-MIR is set to Incomplete (standard practice
    for a boilerplate MIR entry);
  - the task on the package that created the issue is assigned to its owning
    team, or the team is subscribed if the bot cannot assign;
  - `ubuntu-mir` is subscribed so it shows on their report;
  - tags `<series> update-excuse`; body states which binary depends on which
    universe package, quoting the excuse lines, and the ways out;
  - if a MIR bug already exists for the dependency, no new bug: make that
    bug also affect the blocked package.
- 2026-11-10, decided: **existing MIR bug**. When an open MIR bug exists for
  the dependency, pmtriage adds a task for the blocked package (assigned to
  its owning team), adds the `update-excuse` and series tags, and adds a
  one-line comment naming the blocked package. A closed MIR bug does not
  count; a new bug is filed. This is the first write to a bug pmtriage did
  not file.
- 2026-11-10, decided: **Leftover binary in -proposed** replaces "plain
  NBS". Rule: the excuse carries the `cruft` reason. Bug: against the source
  package, tags `<series> update-excuse nbs`, `ubuntu-archive` subscribed,
  asking to delete the leftover binary from -proposed; the architecture list
  comes from Launchpad's publication records. Files automatically, all of
  proposed, once Launchpad confirms the newest upload did not build that
  binary (the same lookup that gives the architecture list). Sebastien:
  there is no transient `cruft` state; while builds are running britney
  reports "missing build", which takes over.
- Dropped from the catalogue: a binary dropped or renamed in the release
  pocket (never blocks; the NBS report covers it).
- Recognised, nothing to file: a build that succeeded but whose binaries are
  unpublished or held in the NEW queue.
- Dry-run is for a rule not yet seen enough to trust, where a cheap check
  cannot settle it (narrowed-Architecture variant, MIR wording).
- 2026-11-10, decided: **waiting on dependencies** splits in two.
  - Nothing to file: the package waits on another package that is itself in
    -proposed (to migrate together, or a build-dependency still building or
    not yet installable).
  - **Missing from Ubuntu** (files a bug): the package needs something that
    exists in neither the release pocket nor -proposed, as a runtime or
    build dependency (never synced or uploaded, or a version nothing meets).
    Bug against the blocked package, tags `<series> update-excuse`, assigned
    as for FTBFS; body names the missing package or version and quotes the
    excuse line or dependency-wait text. Opted-in teams, 3-day wait, starts
    in dry-run. The "is it in Ubuntu" check must resolve virtual packages
    and Provides (Sebastien).
- 2026-11-10, decided: **new package that fails to build** (no version in
  the release pocket). Built on no architecture and one or more builds
  "Failed to build": same FTBFS bug, wait, scope and assignment. Built on
  some architectures and failed on others: nothing filed (does not block).
  Nothing failed (pending, or held in NEW): nothing filed.
- 2026-11-12, decided while writing the [build plan](../build-plan.md)
  (amends the "Starts as" column below): **every policy row starts in
  `dry-run`**. The committed `policy.toml` has every write kind in
  `dry-run`; a case becomes automatic only by the promotion commit of
  [Write safeguards and policy configuration](05-write-safeguards-and-policy-configuration.md).
  "Starts as automatic" now means "needs no proving period": those cases
  are promoted right after their first interactive pass.
- 2026-11-20, verified at slice 9 (read-only probe, anonymous
  launchpadlib and the librarian): **the narrowed-Architecture rule has
  live examples.** Slice 8's full run (excuses of 2026-11-19) had four
  sources with a missing architecture and no build record of the
  candidate in any series; all four narrowed their `.dsc` Architecture
  field between the release and the candidate version:
  - `qrtr` 1.1-2ubuntu2 → 1.2-1ubuntu1: `any` → `amd64 armhf arm64`
    (ppc64el, riscv64, s390x missing);
  - `mx-bootrepair` 26.06.1+ds-1 → 26.06.1+ds-3: `any` → `any-amd64
    any-arm any-arm64 any-i386 any-loong64 any-riscv64 …` (ppc64el,
    s390x);
  - `ubuntucinnamon-meta` 26.10.4 → 27.04.1: `amd64 arm64 ppc64el` →
    `amd64 arm64` (ppc64el);
  - `unrardll` 0.1.7+ds1-2 → 0.1.7+ds1-7: `any` → `amd64 arm64 armhf
    i386 ppc64el` (riscv64, s390x).

  Three of them already carry a linked "Please remove … from <arch>"
  bug filed by a human, which confirms the reading. The same run had
  three live examples of the virtual variant (`webkit2gtk`, `xiphos`,
  `liferea`, each waiting on `architecture-is-little-endian` on s390x).
  Nothing here contradicts the ticket. The variant stays in dry-run
  like every row (decision 2); its promotion is decided from figures.
  One detail for the rule: dpkg's architecture table does not know
  Launchpad's `amd64v3`, which Launchpad builds wherever it builds
  `amd64`, so the rule reads `amd64v3` as `amd64` in the field.

- 2026-11-20, decided at slice 10 (Sebastien), from a read-only probe of
  15 failing sources' earliest publications: besides direct uploads
  (signer = Changed-By, 4), sponsored uploads (signer ≠ Changed-By, 1:
  `util-linux`) and automatic syncs (copied by `~katie` for
  `~ubuntu-archive-robot`, 7), there are **manual syncs** (copied from
  Debian by a developer, no signer, 4: `~jbicha`,
  `~costamagnagianfranco`). A manual sync is the developer's, as a direct
  upload is: they are assigned. A copy that names a sponsored person
  assigns that person and subscribes the developer who copied it.

- 2026-11-21, learned from the first real FTBFS filing (slice 11's
  interactive run 38, LP: #2175474, `c2esp` 27-12): **assigning someone
  else needs bug-supervisor rights.** Launchpad refused the assignment
  to `~seb128` with HTTP 401, "Regular users can assign and unassign
  only themselves and their teams. Only project owners, bug
  supervisors, drivers and release managers can assign others."; the
  fallback subscribed them, as designed. For Ubuntu that means
  `ubuntu-bugcontrol` membership for the account that owns the write
  token; Sebastien will add it. Until then every FTBFS filing
  subscribes the uploader instead of assigning them.

- 2026-11-22, from slice 12's live runs 39 and 40 (design journal #25):
  **a dependency present in Ubuntu but not built for i386** falls under
  missing from Ubuntu as defined above (read per architecture), with the
  wrong bug: the three would-files of both runs were of this shape
  (`jpeg-xl`, `sqlite3`, `harfbuzz`). Sebastien wants it reported as its
  own case, asking to enable the dependency on i386 or drop the need
  (as LP: #2164659). To decide in
  [New dependency not built on i386](13-new-dependency-not-built-on-i386.md).

- 2026-11-23, from run 43 (design journal #27): once missing from Ubuntu
  is narrowed, **a dependency not built on a full architecture** is
  report-only. Most are deliberate restrictions (`sagemath` on `giac`,
  not built on ppc64el or s390x), whose remedy is close to dropped
  architecture. To decide in
  [New dependency not built on a full architecture](14-new-dependency-not-built-on-a-full-architecture.md).

- 2026-11-23, decided at slice 13 (Sebastien), from the live excuses
  (9 sources, 2 with an open `[MIR] <source>` bug, neither tagged):
  - **one proposal per dependency source**: the excuse names a universe
    binary; it is resolved to its source, which a MIR reviews with all
    its binaries (python3-defaults' six binaries are one `python3.15`
    proposal). The body lists the binaries to promote.
  - **an existing MIR bug** is an open bug on the dependency's source
    whose title starts with `[MIR]` (the MIR team's convention, case
    ignored); pmtriage titles its own MIR bugs the same way.
  - **a dependency whose source is already in main** (dotnet10 on its
    own `dotnet-host-10.0`) is not a MIR but a promotion by the archive
    admins: report-only, reason `source-in-main`, until a promotion
    request is designed (build plan backlog).
  - **until slice 13a**: a package needing MIRs for several sources is
    report-only `several-dependency-sources`; a `[MIR]` bug pmtriage
    filed, found for a second blocked package, is report-only
    `own-mir-bug` (joining it is `update-own`). The writer refuses
    `update-other` on a bug in pmtriage's record.
  - **the blocked package's task** is assigned to its one team in
    `package-team-mapping.json` (subscribed if Launchpad refuses);
    several teams are subscribed, none assigned; no team, nobody. A
    failed mapping read is `lookup-failed`. The dependency's task is
    Incomplete and unassigned.
  - **an existing MIR bug, read each run**: an open task on the blocked
    package is `covered`; a closed one is report-only `task-closed`
    (a human decided); no task gives `update-other` with only what is
    missing: the task, the `<series>` and `update-excuse` tags it lacks
    (never the case tag, which marks pmtriage's own bugs), a one-line
    comment. Recovery finishes a pending one from its recorded steps.
  - after a Kimi and Gemini review of the slice's test plan: **the bug
    is created on the blocked package** (its task is pmtriage's own,
    matching the own-bug key, read back and later closed), the
    dependency's task added as a follow-up (Incomplete, unassigned);
    title `[MIR] <dep-source>`. **Several open `[MIR]` bugs**: one with
    an open task on the blocked package is `covered`, else one with a
    closed task is `task-closed` (lowest bug number first), else a
    single match gets `update-other`, else report-only
    `several-mir-bugs`. Recovery and the writer re-check the bug's state
    before each step (ticket 03), the comment last.

- 2026-11-24, amended at slice 13 (Sebastien, run 44 and two reviews,
  design journal #28):
  - **the body lists the excuse lines**, one per (binary in main,
    universe binary) with its architectures, instead of quoting them:
    python3-defaults' body quoted 48 near-identical lines.
  - **`[MIR] <source>` is right for a new version of a source in main**
    (python3.15, dotnet11): the MIR re-review page ("Renamed or
    reorganized sources") ended the old fast-path promotion; such a MIR
    gets a fast approval (LP: #2166864). Fonts have a lighter route too.
    Both to grill: build plan backlog.
  - **main in either pocket** is `source-in-main`; a dependency with no
    component read, or any unconfirmed dependency beside a confirmed one,
    makes the package `not-confirmed`: partial evidence never writes.
  - **a closed MIR bug**, rechecked before writing: an `update-other`
    whose MIR task closed since the evaluation is report-only
    `bug-closed`. A pmtriage MIR bug whose first package's task a person
    closed still holds the next package, as `own-mir-bug-closed`, until
    slice 13a records the MIR task's own status.

## Answer

Resolved 2026-11-10 with Sebastien. The Comments above hold the detail of
each case (rule, bug, assignment); this is the catalogue.

A package can match several cases at once; each is judged independently and
gets its own bug.

**Cases that file a bug**

| Case | Scope | Wait | Starts as |
|---|---|---|---|
| Dropped architecture, `architecture-is-*` variant | all of proposed | none | automatic |
| Dropped architecture, narrowed Architecture field | all of proposed | none | dry-run |
| Leftover binary in -proposed (`cruft`) | all of proposed | none | automatic |
| FTBFS (regression, or new package building nowhere) | opted-in teams | 24 hours | automatic |
| Missing from Ubuntu | opted-in teams | 3 days | dry-run |
| New MIR requirement | all of proposed | none | dry-run |
| Allowlist needed (added 2026-11-22, ticket 13) | all of proposed | none | dry-run |

Amended 2026-11-12: every row is committed in `dry-run`; "automatic" above
means promoted right after the first interactive pass.

**Recognised, nothing to file**: waiting on another package in -proposed;
build pending, running, or waiting on a build-dependency that exists; built
but unpublished or held in NEW; a failure already present with the release
version; blocked by a release-team hint or freeze (`block`).

**Report-only** (run summary): Debian removed the package; autopkgtest
regressions; a build with no log or a chroot problem; anything unrecognised.

**Left to other tickets**: a bug already linked on the excuse
([Dedupe and bug lifecycle](04-dedupe-and-bug-lifecycle.md)).

**Backlog (Sebastien)**: report autopkgtest regressions in a next round;
notify a Mattermost channel about builds with no log or a chroot problem, as
frontdesk does.

**To verify at implementation**: whether the bot may assign Ubuntu bugs to
others (`ubuntu-bugcontrol`); the narrowed-Architecture rule on a live
example.

- 2026-11-11, from [Dedupe and bug lifecycle](04-dedupe-and-bug-lifecycle.md):
  each filing case gets its own case tag (new tag for missing from Ubuntu;
  distinguishing tags next to `nbs` for dropped architecture and leftover
  binary). The tags listed above are amended accordingly.
- 2026-11-22, from [New dependency not built on i386](13-new-dependency-not-built-on-i386.md):
  a new case, **allowlist needed** (a dependency built on another
  architecture but not on a partial one, because its source is not on
  that architecture's allowlist). Missing from Ubuntu now means a
  dependency in no index on any architecture; present elsewhere but
  missing on a full architecture is report-only.
