# What britney reports about binaries

Type: research
Stage: 1
Status: resolved

## Question

For Ubuntu's britney (proposed-migration), which situations produce each
binaries-related excuse line and reason, and which of them block migration?
In particular: "missing build on <arch>" (`missingbuild`), "old binaries left
on <arch>" (`cruft`), `no-binaries`, and the `old-binaries` /
`missing-builds` keys. For each of these real situations, what does the
excuse look like, and can it be told apart from the others using the excuses
plus Launchpad build records:

- a build failed, or is pending;
- a build succeeded but its binaries are not published yet;
- the source dropped an architecture (Architecture field narrowed, or a
  build-dependency on `architecture-is-*`);
- one binary package was dropped or renamed (for example a soname bump)
  while the source still builds on that architecture;
- one binary package stopped building on some architectures only.

Which of these need an archive-admin removal before the package can migrate,
and which are cleaned up after migration without a bug (the NBS report)?
How many sources in a current excuses file fall into each?

Context: the [Reuse audit](06-reuse-audit.md) found the existing `nbs`
sub-verdict ("everything built, binaries still reported missing") matching
what looks like publication lag. A September snapshot had one `cruft` source
out of 629 (`eclib`: "old binaries left on riscv64: libec14").

## Answer

Resolved 2026-11-10 by a research agent, from britney2-ubuntu's source
(commit `c38d399`), a current excuses file (5548 entries, taken during the
sync burst after `tenacious` opened) and about 105 read-only Launchpad
requests. Full findings with a 13-row situation table and references: branch
`research/what-britney-reports-about-binaries`, commit `803cac5`, file
`.scratch/pmtriage-next/research/what-britney-reports-about-binaries.md`
(read with
`git show research/what-britney-reports-about-binaries:.scratch/pmtriage-next/research/what-britney-reports-about-binaries.md`).
The branch is never merged.

- **One mechanism, two lines.** Both lines list binaries of the source on an
  architecture that are not from the new version. No up-to-date binary there:
  "missing build on" (`missingbuild`). At least one: "old binaries left on"
  (`cruft`). No old binaries on an architecture: no line, even if the build
  failed there.
- **A binary dropped or renamed in release never blocks.** When the source
  still builds on the architecture, the old release binary produces no
  excuse; it lands on the NBS report, which archive admins clear after
  migration without a bug.
- **The existing `nbs` sub-verdict matches no real NBS.** It fires on builds
  that succeeded but are unpublished (publisher lag, or held in the NEW
  queue), on dropped architectures without a build record, and on
  publications copied into a new series. `cracklib2` and `libheif` migrated
  with no removal.
- **Dropped architecture is real and blocks** until an archive admin removes
  the release binaries. A dependency wait on `architecture-is-*` only is a
  reliable signal. "No build record" alone is not: `getBuilds` on a
  publication returns only builds made in that series, so the rule must look
  across all publications of the version and compare the `.dsc` Architecture
  fields. No live narrowed-Architecture example was found; that rule is
  inferred.
- **`cruft` is a case of its own: a leftover binary in -proposed.** An
  earlier -proposed upload built a binary that the newest upload no longer
  builds (`brial`: `python3-brial`; `eclib`: `libec14`, unchanged since
  September). It blocks permanently and needs an archive admin to delete the
  binary from -proposed; no report lists these. The architecture list must
  come from Launchpad, not the excuse.
- **`no-binaries`** occurs only for sources new to the release pocket (321 of
  321). A source already in release with nothing built gets `missingbuild`
  on every architecture.
- **All three reasons block in Ubuntu** (`IGNORE_CRUFT` is 0,
  `OUTOFSYNC_ARCHES` is empty).
- **Look-alike to exclude:** a "Successfully built" record on a missing
  architecture is never NBS and never a dropped architecture. When it
  persists, the upload is in the NEW queue (`shadow`, `binutils-djgpp`).
- **Counts** (current file / September): `missingbuild` 1924 / 278,
  `no-binaries` 321 / 92, `cruft` 2 / 1. A hand-picked sample of 27
  `missingbuild` sources: 16 failed to build, 5 waiting on a real
  build-dependency, 3 queued, 1 cancelled, 1 mixed, 1 held in NEW, 0 dropped
  architecture.
- **Not established:** a live narrowed-Architecture example, a live
  publisher-lag example, why some failing architectures carry no old
  binaries. Ubuntu's britney was not diffed against Debian's.

## Comments

- 2026-11-20, verified at slice 9: the live narrowed-Architecture
  example this ticket could not find exists. `qrtr`, `mx-bootrepair`,
  `ubuntucinnamon-meta` and `unrardll` each have a missing architecture
  with no build record of the candidate in any series, and a `.dsc`
  Architecture field narrowed between the release and the candidate
  version. Details in [Case catalogue](01-case-catalogue.md), comment
  of the same date.
