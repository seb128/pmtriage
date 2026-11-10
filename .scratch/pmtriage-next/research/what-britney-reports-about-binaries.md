# What britney reports about binaries

Research for [ticket 09](../issues/09-what-britney-reports-about-binaries.md).
Done 2026-11-10 against britney2-ubuntu `master` at `c38d399` (2026-10-01),
the excuses file generated 2026-11-10 13:07 UTC (devel series `tenacious`,
5548 entries), and about 105 anonymous read-only Launchpad API requests.

Each claim is marked **[source]** (read in britney or archive-tools code),
**[data]** (seen in the excuses file or in Launchpad), **[docs]** (Ubuntu
project documentation) or **[inferred]** (follows from the code, not observed).

## Conclusions

1. **Britney only ever complains about old binaries it can still see.** Both
   "missing build on ARCH" and "old binaries left on ARCH" are generated from
   one list: binaries of this source on ARCH whose source version is not the
   new one. With none, there is no line, whatever the build state. The only
   difference between the two lines is whether the new version also has an
   up-to-date binary on that architecture: none gives `missingbuild`, at least
   one gives `cruft`. **[source]**

2. **A binary dropped or renamed while the source still builds on that
   architecture produces no excuse at all and does not block.** Ubuntu's
   britney hides release-pocket binaries of a source as soon as the new
   version has one architecture-specific binary published on that
   architecture. The dropped binary stays in the release pocket after
   migration (the promotion script cannot remove anything) and lands on the
   NBS report, which archive admins clear without a bug. **[source] [docs]**
   So NBS as the glossary defines it is not a proposed-migration blockage and
   pmtriage has nothing to file for it.

3. **The existing `nbs` sub-verdict matches no real NBS.** "Everything that
   has a build record built, yet an architecture is reported missing" is, in
   practice, a build that succeeded and is not published yet (publisher lag,
   or the binary upload sitting in the NEW queue), a dropped architecture
   with no build record, or a publication copied forward from the previous
   series. `cracklib2` and `libheif` in the corpus are the first kind; both
   versions have since migrated without any removal. **[data]**

4. **Dropped architecture is real, blocks, and needs an archive admin before
   migration.** It shows as `missingbuild` on the dropped architecture, with
   the release version's binaries listed. The old binaries must be removed
   from the release pocket first. **[source] [docs]** It cannot be told from
   a failed or pending build using the excuse alone; Launchpad build records
   are required.

5. **`cruft` ("old binaries left on") is a third case, not covered by the
   catalogue: NBS inside -proposed.** In both live examples the leftover
   binary comes from an earlier upload to -proposed that the newest upload
   no longer builds. It blocks permanently (`IGNORE_CRUFT = 0`), needs an
   archive admin to delete that binary from -proposed, and per the
   archive-admin docs "these are unfortunately not reported in their own
   report". It is identifiable from the excuse alone. 2 of 5548 entries
   today, 1 of 629 in September. **[source] [data] [docs]**

6. **`no-binaries` only happens to sources that are new to the release
   pocket** (321 of 321 have old version `-`). A source already in release
   with nothing built gets `missingbuild` on every architecture instead.
   **[source] [data]**

7. **All three reasons block in Ubuntu.** `OUTOFSYNC_ARCHES` is empty and
   `IGNORE_CRUFT` is 0, so no architecture is exempt and none of the
   "nevermind" variants occur (0 lines in both snapshots). **[source] [data]**

8. **Almost all `missingbuild` entries are ordinary build problems.** Of 27
   sampled, 16 were failed builds, 5 waited on a real build-dependency, 4 were
   queued or cancelled, 1 was both building and waiting, 1 was built and held
   in NEW, and 0 were a dropped architecture.

## Why britney behaves this way

Ubuntu runs britney with `PARTIAL_UNSTABLE = yes`: the source suite is the
-proposed pocket only, and britney merges the release pocket into it. The
merge (`_merge_binaries`) is where the cases separate. For each release
binary not present by name in -proposed, on each architecture:

- if its source has a different version in -proposed, and that new version
  already has a binary on this architecture that is architecture-specific
  (or the release binary itself is `Architecture: all`), the release binary
  is **not merged**: britney treats it as replaced;
- otherwise it **is merged**, as an out-of-date binary of the new source,
  and so are all the source's remaining release binaries on that
  architecture.

The excuse code then walks the new source's binaries per architecture.
Out-of-date ones go to `old-binaries` (always, for both line types). On
architectures other than amd64, `Architecture: all` binaries are skipped;
on amd64 (`ALL_BUILDARCH`) they count as up to date.

Consequences:

- Old release binaries can only surface as "missing build": once the new
  version has an architecture-specific binary there, they are hidden.
- "Old binaries left" therefore needs an out-of-date binary that was *not*
  merged from release, which means it is published in -proposed itself:
  the leftover of a superseded -proposed upload. Launchpad supersedes a
  binary only when a newer one of the same name is published, so a renamed
  or dropped binary stays in -proposed indefinitely. **[data]** for the two
  live cases; that Launchpad never cleans these up is **[inferred]**.
- One other route to `cruft`, **[inferred]** and not observed: a source that
  becomes entirely `Architecture: all` with renamed binaries gets "old
  binaries left on amd64" and "missing build" on every other architecture.

Verdicts: `missingbuild` sets `REJECTED_CANNOT_DETERMINE_IF_PERMANENT`,
`cruft` and `no-binaries` set `REJECTED_PERMANENTLY`. Any rejection makes
`is-candidate` false.

## Situations

"Missing arch" means an architecture in `missing-builds.on-architectures`.
Build records are those of the -proposed publication of the new version.

| # | Situation | Excuse | Launchpad | Blocks? | Who acts | Identifying rule |
|---|---|---|---|---|---|---|
| 1 | Build failed | `missingbuild`; "missing build on A: pkgs (from OLD)"; `missing-builds`, `old-binaries` | `Failed to build` on A (also `Chroot problem`, `Failed to upload`, `Cancelled build`) | Yes | Uploader (FTBFS case) | Build state on a missing arch |
| 2 | Build queued or running | same | `Needs building`, `Currently building`, `Uploading build` | Yes, temporarily | Nobody | Build state |
| 3 | Waiting on a real build-dependency | same | `Dependency wait`, `dependencies` names ordinary packages | Yes | Depends; common on i386, where the dependency is not built at all | Build state and `dependencies` |
| 4 | Built, binaries not published: publisher lag | same | `Successfully built` on A, `datebuilt` close to the excuses' `generated-date`; no published binary on A yet | Yes, for an hour or so | Nobody | Successful build on a missing arch, recent |
| 5 | Built, binaries held in the NEW queue | same; or `no-binaries` for a new source | `Successfully built` everywhere, zero published binaries, entries in `getPackageUploads(status=New)` | Yes | Archive admin NEW review; no bug | Successful build on a missing arch, plus a queue entry |
| 6 | Dropped architecture, by `architecture-is-*` | same as 1, on the dropped arch only | `Dependency wait` on A, `dependencies` only `architecture-is-*` | Yes, permanently | Archive admin removes the release binaries on A; bug needed | Existing rule (`_is_arch_restriction_dep`) |
| 7 | Dropped architecture, by narrowed Architecture field | same as 1 | **No build record** on A for any publication of this version; other arches have records | Yes, permanently | Same as 6 | No record on a missing arch, confirmed by the Architecture field of the two `.dsc` files |
| 8 | Only binary on A stopped building there, others continue elsewhere | same as 7 | same as 7 | Yes | Same as 6 | Same as 7; it is a dropped architecture |
| 9 | One binary dropped or renamed, source still builds on A (soname bump) | **Nothing.** No line, reason or key | Builds succeed | Not by this check; it can still fail installability if reverse dependencies need the old binary and it is not smooth-updatable (`libs`, `oldlibs`) | After migration: NBS report, archive admin, no bug. Transition work if reverse dependencies remain | Not visible in excuses |
| 10 | One binary stopped building on some arches, source still builds others there | **Nothing** | Builds succeed | No | Archive admin, found through the uninstallable and out-of-date reports, not the NBS list | Not visible in excuses |
| 11 | NBS in -proposed: leftover of an earlier -proposed upload | `cruft`; "old binaries left on A: pkg (from V)"; `old-binaries` keyed by V, where V is neither old nor new version; no `missing-builds` unless another arch is also missing | New version built and published on A; binary `pkg` version V still `Published` in -proposed | Yes, permanently | Archive admin deletes `pkg` from -proposed; bug needed, no report lists it | Reason `cruft` |
| 12 | New source, nothing published | `no-binaries`; "SRC has no binaries on any arch"; neither key | Any of 1, 2, 3, 5 | Yes | As for 1, 2, 3, 5 | Reason `no-binaries`, then build states |
| 13 | Failed build on an arch with no old binaries | **Nothing** for that arch | `Failed to build` on an arch absent from `missing-builds` | No | Nobody | Not a blocker |

Row 13 matters for bug text: `cfengine3` 3.27.3-1 failed on six
architectures but the excuse names only armhf, and `diet-ng` failed on
ppc64el and s390x but the excuse names only riscv64. The regressing-FTBFS
rule should start from `missing-builds`, not from the failed builds.

### Rules for the two cases, and the look-alike

**Dropped architecture.** For each architecture in `missing-builds`:

- `Dependency wait` whose `dependencies` are all `architecture-is-*`: dropped
  (verified on the `verilator` fixture; `verilator` 5.048-1 has since
  migrated).
- No build record on that architecture: dropped only if confirmed. Launchpad's
  `getBuilds` on a publication returns the builds made in that series only.
  After `tenacious` opened, sources copied forward from `stonking` show just
  the builds retried in `tenacious` (`aqemu` 0.9.2-10: one armhf record,
  binaries published on six other architectures). So "no record" must be
  checked across every publication of the version, and the Architecture
  comparison between the two `.dsc` files is the dependable confirmation.
  No live example was found, so this rule is **[inferred]** from britney's
  code and the archive-admin docs; keeping it in dry-run is right.
- Any other state: not this case.

**NBS.** Nothing to detect in excuses. If the catalogue keeps an NBS case, it
should be redefined as row 11 (reason `cruft`). Its bug would name the binary,
the version it came from and the architectures. `eclib` shows why the
architectures should come from Launchpad rather than the excuse: `libec14`
from 20250627-1 is published in -proposed on six architectures, but the
excuse says `cruft` only for riscv64, where the new version built; on the
five where the new build failed, the same leftover is listed under "missing
build" and will turn into `cruft` once the build is fixed.

**Built but not published.** A `Successfully built` record on a missing
architecture is never NBS and never a dropped architecture. Treat it as
"recognised, nothing to file". If it persists, the upload is in NEW
(`binutils-djgpp` 3 and `shadow` 1:4.20.3-1ubuntu1 today: every build
successful, zero binaries published, queue entries present), which is
report-only at most.

## What pmtriage does today

- `classify_builds` (`scripts/pmtriage_lib/builds.py`, line 208) returns
  `nbs` when `missing and built and not building`. It never checks that the
  *missing* architectures built, or have a record at all. So it fires on
  rows 4, 5 and 7, and on copied-forward publications, and never on a real
  NBS.
- `skills/investigate-nbs/SKILL.md` states that proposed-migration "requires
  every binary that existed in the release pocket to be present in
  proposed". That is wrong for Ubuntu (row 9).
- `facts.py` copies `missing-builds` but not `old-binaries`; reason `cruft`
  is listed as unaddressed in `reduce.py`. `config.py` treats `no-binaries`
  as "the all-architectures form of `missingbuild`", which holds only for
  new sources.
- Corpus: `cracklib2` 2.9.6-5.3 (riscv64 built 08:00 UTC, facts generated
  18:58 UTC the same day, excuse "0 days old") and `libheif` 1.23.3-1
  (riscv64 built 2026-09-04 03:43) are both row 4 or a stale excuses
  snapshot. `stonking` release now has `cracklib2` 2.9.6-5.3 and a later
  `libheif`, so nothing needed removing.

## Counts

Current file, 5548 entries (4 are binary-only items):

| Reason | Sources | Line | Keys |
|---|---|---|---|
| `missingbuild` | 1924 | "missing build on" in all 1924 | `missing-builds` and `old-binaries` in all |
| `no-binaries` | 321 | "has no binaries on any arch" in all | neither |
| `cruft` | 2 | "old binaries left on" in both | `old-binaries` |

Combinations: `missingbuild` alone among these three 1923; `no-binaries`
alone 321; `cruft` alone 1 (`brial`); `cruft` with `missingbuild` 1
(`eclib`). With other reasons: `autopkgtest` accompanies 2245 of the 2246
(a not-yet-built architecture delays its tests); `depends` accompanies 7.
"Not yet built on", "Old cruft", "From wrong source" and "nevermind" lines:
0. `on-unimportant-architectures` is always empty.

`missingbuild` by architecture set: amd64 only 792 (mostly
`Architecture: all` sources, which build on amd64); all seven release
architectures 530; riscv64 only 348; then a long tail. Per architecture:
amd64 1482, riscv64 993, arm64 695, amd64v3 692, armhf 664, s390x 635,
ppc64el 633, i386 16.

Age: 423 of the 1924 are under a day old and 1645 under three days (the
file was taken during the post-opening sync burst); 53 are older than 30
days. In 68 entries `old-binaries` names a version other than the release
one, meaning an earlier -proposed upload is involved.

September snapshot (629 entries) for comparison: `missingbuild` 278,
`no-binaries` 92, `cruft` 1 (`eclib`, the same leftover `libec14`, six
weeks on).

The excuses cannot say how the 1924 split between rows 1 to 8; that needs
build records. The sample of 27 `missingbuild` sources (chosen across ages
and architecture sets, not at random) gave: failed 16, real dependency wait
5, queued 3, cancelled 1, building plus dependency wait 1, built and in
NEW 1, dropped architecture 0, publisher lag 0.

## Examples

Row 1, failed: `openjfx` 21.0.12+3-3 (riscv64), `llvm-toolchain-21`
1:21.1.8-13ubuntu1 (riscv64), `munge` 0.5.18-1 (all eight, 171 days),
`altos` 1.9.22-3 (amd64v3 only), `kooha` 2.3.2-1 (riscv64, s390x).

Row 2, queued: `calf` 0.90.9-3, `libpgplot-perl` 1:2.37-1build1 (riscv64
`Needs building`), `mypy` 2.4.1-1 (riscv64 `Currently building`),
`gir-to-d` 0.23.4-3build1 (riscv64 `Cancelled build`).

Row 3, dependency wait: `aqemu` 0.9.2-10 (armhf: `qemu-system-common,
qemu-system-any`), `osmo-ggsn` 1.15.0-1 (armhf), and on i386 `expect`
5.45.4-10 and `sqlite3` 3.54.1-2 (`tcl9.1-dev`), `harfbuzz` 14.4.0+ds-1
(`libglew-dev, libglfw3-dev`).

Row 5, NEW: `shadow` 1:4.20.3-1ubuntu1 (`missingbuild` on all eight),
`binutils-djgpp` 3 (`no-binaries`).

Row 6: `corpus/verilator_5.048-1` (armhf, `architecture-is-64-bit`).

Row 11, `cruft`:
- `brial` `-` to 1.2.15-1: "old binaries left on amd64, amd64v3, arm64,
  riscv64: python3-brial (from 1.2.12-2)". All seven builds of 1.2.15-1
  succeeded and are published; `python3-brial` 1.2.12-2 is still
  `Published` in `tenacious-proposed` on exactly those four architectures.
- `eclib` 20250122-2 to 20260707-4: "old binaries left on riscv64: libec14
  (from 20250627-1)" plus "missing build" on five architectures where the
  new version failed.

Row 12, `no-binaries`: `systemd-boot-installer` 0.11 (amd64 failed, 478
days), `libpulp` 0.3.16-1 (failed), `node-co-mocha` 1.2.2+ds-1 (failed),
`binutils-djgpp` 3 (NEW).

## Sources

Britney, `https://git.launchpad.net/~ubuntu-release/britney/+git/britney2-ubuntu`, commit `c38d399`:

- `britney2/excusefinder.py` 316-418: the per-architecture loop. 355-360
  collect out-of-date binaries and fill `old-binaries`; 381-398 choose the
  line text by `uptodatebins`; 400-418 apply `outofsync_arches` and
  `ignore_cruft`, add the reasons and verdicts; 421-424 `no-binaries`.
  Lines 428-470 ("Not yet built on") apply only to additional source
  suites, which Ubuntu does not configure.
- `britney2/inputs/suiteloader.py` 122-136 and 238-293: `partial_unstable`
  and `_merge_binaries`; the replaced-binary test is at 262-273.
- `britney2/excuse.py` 361-371 and 510-514, 552-553: the two YAML keys.
- `britney2/policies/__init__.py` 42-51: verdicts.
- `britney.conf`: `PARTIAL_UNSTABLE = yes` (6), `ALL_BUILDARCH = amd64`
  (33), `HAS_ARCH_ALL_BUILDDS = no` (36), `OUTOFSYNC_ARCHES =` (39),
  `SMOOTH_UPDATES = libs oldlibs` (74), `IGNORE_CRUFT = 0` (76). The
  `ARCHITECTURES` line (27) is a template; the wrapper script rewrites it
  per series.
- Wrapper `britney` in `~ubuntu-release/britney/+git/britney1-ubuntu`:
  `make_b2_config` (486-494) rewrites `ARCHITECTURES`; line 587 calls
  `promote-to-release`. Its `britney.conf` was not found at the repository
  root, so the live values of the other settings are taken from the
  britney2-ubuntu copy and from the data (no "nevermind" lines).

Archive tools, `/home/ubuntu/hacking/ubuntu-archive-tools`:

- `promote-to-release`, `promote_all`: prints "Cannot handle removal" for
  every removal in britney's delta, so migration never removes a binary.
- `cron.NBS`: `archive-cruft-check` on the release suite, then
  `checkrdepends`, then `nbs-report`.

Ubuntu project docs:

- `https://ubuntu.com/project/docs/maintainers/AA/aa-package-removal/`,
  "Removals of binary packages": NBS binaries of a migrated source go to the
  NBS list; NBS in -proposed "will be reported on update_excuses as old
  binaries. These are unfortunately not reported in their own report"; a
  dropped architecture appears "as a missing build" and needs "additional
  discernment"; a binary dropped on one architecture only is absent from the
  NBS list.
- `https://ubuntu.com/project/docs/maintainers/AA/aa-i386/`: old i386
  binaries "need to be removed. Otherwise e.g. proposed migration will
  block the new package on 'missing build on i386'", normally done by
  archive admins in regular cleanup, or by a removal bug.
- `https://ubuntu.com/project/docs/contributors/advanced/aa-request-package-removal/`:
  removal bugs subscribe `ubuntu-archive` and say when the request is
  limited to an architecture.

Data:

- `https://people.canonical.com/~ubuntu-archive/proposed-migration/update_excuses.yaml`
  (redirects to `ubuntu-archive-team.ubuntu.com`), generated 2026-11-10
  13:07:49.
- `data/update_excuses_full.yaml` in the main checkout, 2026-09-30.
- Launchpad API, anonymous: `getPublishedSources`, `getBuilds`,
  `getPublishedBinaries` on the primary archive and
  `getPackageUploads(status=New, pocket=Proposed)` on `ubuntu/tenacious`.

## Not established

- No live narrowed-Architecture example (row 7), and no row 8 example.
- No live publisher-lag example (row 4); the corpus fixtures are the
  evidence, and their excuses snapshot may simply have been stale.
- Row 9's installability consequence is standard britney behaviour, not
  checked against Ubuntu data.
- Why `cfengine3` and `diet-ng` have no old binaries on the architectures
  where they fail (row 13) was not investigated.
- The Debian branch of britney was not diffed against Ubuntu's; the merge
  logic is specific to `PARTIAL_UNSTABLE`.
