# New dependency not built on i386

Type: grilling
Stage: 1
Status: resolved

## Question

A package that builds on i386 gains a new runtime or build dependency
that exists in Ubuntu but is not built for i386, so it cannot migrate.
Sebastien (2026-11-22): this is one of the cases not well handled today
and one pmtriage should report. The outcome he wants is a bug asking
either to enable the dependency on i386, or to make the package stop
needing it there. Which case is it (its rule, the bug it files, its
policy row), and how does it sit beside missing from Ubuntu?

## Context

- **Not in the design.** Ticket 01's missing from Ubuntu reads "exists in
  neither the release pocket nor -proposed" per architecture, so slice 12
  matches these sources as missing from Ubuntu, with the wrong bug ("not
  in Ubuntu", "needs uploading or syncing", assigned to the uploader).
  Every policy row is in dry-run, so nothing has been filed.
- **Live cases** (design journal #25, #26): in runs 39 and 40 the only
  missing-from-ubuntu would-files in `debcrafters-packages` were three
  i386-only build-dependencies, each in the release pocket on amd64 and
  in no i386 index: `jpeg-xl` 0.13.0-1ubuntu1 needs
  `libgoogle-perftools-dev`, `sqlite3` 3.54.1-2 `tcl9.1-dev`, `harfbuzz`
  14.4.0+ds-1 `libglew-dev` and `libglfw3-dev`. Out of scope, the same
  shape: `expect` (`tcl9.1-dev`), `libplacebo` (`libdovi-dev`).
- **A human-filed example**: [LP: #2164659](https://bugs.launchpad.net/ubuntu/+source/dbus-broker/+bug/2164659),
  "Please enable i386 builds for dbus-broker", tag `update-excuse`, tasks
  on dbus-broker (Fix Released) and systemd (Invalid), `ubuntu-archive`
  subscribed. A runtime dependency: systemd's switch from dbus to
  dbus-broker blocked its migration ("Impossible Depends: systemd ->
  dbus/1.16.2-5ubuntu2/i386"; "since dbus had i386 builds, dbus-broker
  should too").
- **What the facts already give** (slice 12): every architecture's
  `Packages` indexes of both pockets, so "met on amd64, not on i386" is
  known without a new read; the unmet relation and what shows it (the
  binary's Depends with the excuse line, or the dependency-wait text).

## Open points

- Scope: i386 only, or any partial architecture; and whether "present on
  another architecture" ever stays missing from Ubuntu.
- The bug: target (the dependency's source, the blocked package, or
  both, as LP: #2164659), title, body, the two remedies, tags (a case
  tag), subscribers (`ubuntu-archive`?), assignment.
- Dedupe: the own-bug key, for example per dependency, so that two
  packages waiting on one dependency give one bug, as for MIR; an
  existing "enable i386" bug found and updated, as an `update-other`.
- Detection: runtime and build dependencies alike; the test for "built
  elsewhere" (amd64 only, any architecture); the old version's i386
  build as a precondition ("builds on i386" today).
- Policy row: scope, wait, starting mode.
- Until it is built, what slice 12's case does with these sources
  (keep them, or report-only with their own reason).

## Comments

- 2026-11-22, grilling session. Facts gathered by a research agent
  (anonymous reads): i386 has an "Include" source filter pointing at the
  Launchpad packageset `i386-whitelist` (~ubuntu-archive); a source not in
  it gets no i386 build record at all; archive admins change it through
  `update-i386-allowlist` in ubuntu-archive-tools and then copy the package
  with its binaries to trigger the build
  ([AA documentation](https://documentation.ubuntu.com/project/maintainers/AA/aa-i386/#i386-allowlist-updates)),
  so "added but not built" lasts minutes unless the copy was forgotten, and
  a bug is then a fair reminder. Britney never names a missing
  build-dependency (only "missing build on i386"); the build record's
  dependency-wait text does. i386 is the only partial architecture today;
  making armhf partial is under discussion (Sebastien).
- Sebastien: a package with no i386 build record is how a human checks
  "not on the allowlist". An `Architecture:` list in `debian/control` that
  excludes i386 gives no build record either, so the field is checked too.
- Sebastien: the title must not pick a remedy, since which one is right is
  a human call (does the feature make sense on a partial architecture; is
  enabling realistic, for example 25 more sources). The second question is
  answered with figures: the closure list.
- Sebastien: report-only is a last resort; the system is meant to be
  autonomous, so alternatives and virtual packages are filed with a choice
  made by rule.

## Answer

A new case, **allowlist needed** (id and case tag `allowlist-needed`,
working name until its first interactive run).

**Scope.** Partial architectures only, a config list that holds `i386`
today, so armhf becoming partial is a config entry. The rule, bug text and
key take the architecture *P* as a parameter. **Missing from Ubuntu** is
narrowed to a dependency in no index on any architecture. A dependency
present elsewhere but missing on a full architecture is report-only with
its own reason (upstream restriction or a build failure: a packaging
change, not an allowlist one).

**Rule.** On partial architecture *P*, all of:

1. the blocked package needs a relation unmet on *P*: a binary's Depends
   in the excuse, or a build-dependency in the dependency-wait text of its
   *P* build record;
2. the relation is met on another architecture, in the release pocket or
   -proposed (Provides resolved as for missing from Ubuntu);
3. the dependency's source has no *P* build record;
4. that source's `Architecture:` field allows *P* (`any`, `linux-any`,
   `any-<P>`, or a list naming *P*);
5. the blocked package's current release version has *P* binaries.

Report-only, each with its own reason: the dependency has a failed *P*
build; its `Architecture:` field excludes *P*; test 5 fails; no candidate
source can be enabled.

**Several candidate sources** (alternatives, or a virtual package with
several providers): the one whose closure needs the fewest other sources,
the first listed on a tie. The body names the others with their closure
counts. The own bug records the whole candidate set; a later match whose
candidates overlap an open own bug joins it, so a changed count never
files a second bug.

**The bug.**

- Tasks on the dependency's source and on the blocked package.
- Title `<dep-source> is not built on <arch>, needed by <blocked>`: names
  the first blocked package, never retitled.
- Body: per blocked package, which binary or build needs which package on
  *P*, quoting the excuse line or dependency-wait text; then the two
  remedies as equal options, without how-to: add `<dep-source>` to the
  `<arch>` allowlist, or make `<blocked>` stop needing it on `<arch>`.
- The closure: the other sources enabling would also need (runtime
  Depends of its binaries, read from another architecture, and
  build-dependencies, recursively), resolved against *P*'s indexes, sorted;
  above 50, the count and the first 50 names with a note that the list is
  cut.
- Tags `<series> update-excuse allowlist-needed`.
- Subscribed: ~ubuntu-archive and the uploader (sponsored upload: the
  change's author and the sponsor; automatic sync: nobody). Nothing is
  assigned: most requests are settled by an archive admin, and the Cc lets
  the uploader weigh in.

**Dedupe.**

- One own bug per (dependency source, architecture). A later blocked
  package joins it with its own task and a one-line comment naming it
  (`update-own`).
- The dependency source's open bugs are candidates too, through the bug
  coverage point; when one covers the case, the blocked package's task is
  added to it (`update-other`); unsure is report-only.
- **After a decline** (the dependency task is Won't Fix, on an own bug or
  a human's): a new bug, title `<blocked> should stop using <dep-source>
  on <arch>`, task on the blocked package only, uploader subscribed,
  ~ubuntu-archive not, same tags; the body quotes the excuse line, says
  enabling was declined in LP: #N and gives the closure count. Nothing is
  posted on the old bug. Keyed per (blocked package, dependency source,
  architecture). A declined own bug stops absorbing blocked packages.

**Closing.**

- A blocked package's task: Fix Released when its blockage clears,
  whichever remedy was taken; Invalid if the package is deleted from
  -proposed.
- The dependency's task: Fix Released once its source has a successful *P*
  build; Invalid with a "no longer needed" comment once every blocked task
  is closed and it was never built.
- A human's Won't Fix on the dependency task is respected; the blocked
  tasks stay open.

**Policy row.** All of proposed (the request is addressed to
~ubuntu-archive, not to a team), no wait (no build record does not resolve
by itself), dry-run.

**New reads.** The release pocket's `Sources` indexes; build records of
the dependency's source.

**Until it is built.** Slice 12's missing from Ubuntu is narrowed now: a
dependency present on some other architecture is report-only, reason
"dependency not built on `<arch>`", whatever the architecture. The new
slice sorts those into allowlist needed, restricted architecture or failed
build.

**Stage 2.** A model hint on whether the feature makes sense on *P*, for
the human choosing the remedy.

## Amendment 2026-11-23: review findings

Two review agents (Gemini, Kimi) read the Answer; their code-level claims
were checked against the tree. Corrections, agreed by Sebastien:

1. **Joining a shared bug**: a later match joins an open own bug only when
   that bug's target source is in the match's candidate set (not on mere
   overlap of candidate sets, which could attach a package to a source
   that does not satisfy it).
2. **Version binding**: tests 3 and 4 look at the dependency source's
   newest version that meets the relation on another architecture.
   Closing the dependency task needs a successful *P* build of a version
   that meets the relation.
3. **Test 4 per binary**: the needed binary's `Package-List` entry,
   falling back to the source's `Architecture:` field when it has none.
4. **Test 5**: architecture-specific binaries only; `Architecture: all`
   binaries are in every architecture's index.
5. **The closure, exactly**: `Build-Depends` and `Build-Depends-Arch`
   (never `-Indep`: Launchpad builds arch-only on *P*); clauses whose
   `[arch]` restriction excludes *P* dropped; default build profile (no
   profile active: `<!nocheck>` kept, `<nocheck>`, `<cross>`, `<stage1>`
   dropped); runtime Pre-Depends and Depends of the needed binaries,
   read from amd64.
6. **Unbuilt -proposed sources on *P***: on a partial architecture, a
   source in -proposed counts as about to build there (waiting in
   -proposed) only if it has a *P* build record; `archive.py` today
   assumes it from `Architecture: any`, which hides every dependency that
   is itself in -proposed. Applies to slice 12's narrowing too.
7. **"Another architecture"** is every architecture of the series, loaded
   for the check, not whichever indexes happen to be loaded.
8. **Hand-off between cases**: once allowlist needed is built, missing
   from Ubuntu returns not-matched for a dependency present elsewhere and
   missing on a partial architecture; the report-only outcome for a full
   architecture stays with missing from Ubuntu.
9. **Shared bugs need their own model** (amends ticket 04's own-bug
   record): one package evaluation can give several proposals (harfbuzz:
   glew and glfw3); the own bug has the (dependency source, architecture)
   key and records the candidate set; tasks, observations, human closes
   and close targets are per task. A store migration in slice 13a.
10. **`update-own`'s base writer** (intent rows, recovery) is built in
    slice 13a, not 18; slice 18 keeps the material-change comment.

Decided with Sebastien, one question at a time:

11. **After a decline.** Candidate discovery on the dependency's source
    also returns Won't Fix bugs. A bug whose dependency task for *P* is
    Won't Fix is **declined**, never covering. Blocked packages already
    holding a task on it get nothing new (their task stays open there, as
    in Closing); others get the "`<blocked>` should stop using
    `<dep-source>` on `<arch>`" bug linking it.
12. **The dependency's other *P* build-record states.** Needs building or
    currently building: recognised, nothing to file, reason "dependency
    building on `<arch>`". Built but not yet published: recognised,
    nothing to file, reason "dependency built, not yet published on
    `<arch>`". Dependency wait on *P*: follow the chain with the same tests
    to the first source with no *P* build record and file allowlist needed
    on it, tasks on that source and the blocked package, the body showing
    the chain ("`harfbuzz` needs `libglew-dev`, whose build waits on
    `libfoo-dev`"); a chain ending without such a source (failed build,
    restricted architecture, no candidate) is report-only with that
    reason.
13. **Test 5 becomes "the blocked package is on *P*"**: its release version
    has architecture-specific *P* binaries, or its candidate has a *P*
    build record (a new package on the allowlist, or one just added).
    Without a *P* build record britney reports nothing on *P*.
14. **Coverage of bugs on the dependency's source** has its own heuristic
    rule, replacing the three general ones: covers when the title or
    description names `<arch>` and one of `allowlist`, `whitelist`,
    `seed`, `enable` or "build on"; otherwise does not cover (never
    unsure, or any source with unrelated open bugs would turn the case
    report-only); no age rule. The cost is an occasional duplicate for an
    unusually worded request.

## Comments after the amendment

- 2026-11-25, start of slice 13b (Sebastien): "declined" (decision 11)
  needs the bug to pass decision 14's coverage rule too. A bug on the
  dependency's source whose *P* dependency task is Won't Fix is declined
  only when its title or description names `<arch>` and one of
  `allowlist`, `whitelist`, `seed`, `enable` or "build on"; an unrelated
  Won't Fix bug is neither declined nor covering.
