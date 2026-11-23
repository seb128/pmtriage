# New dependency not built on a full architecture

Type: grilling
Stage: 1
Status: open

## Question

A package gains a new runtime or build dependency that Ubuntu builds on
some architectures but not on one the package itself builds on, and that
architecture is a full one (not on an allowlist, unlike i386 in
[New dependency not built on i386](13-new-dependency-not-built-on-i386.md)).
The package cannot migrate. Today pmtriage reports it and files nothing.
Is it a case pmtriage should file for, which one (a new case, or a
variant of dropped architecture), and what does it file?

## Context

- **Where it comes from.** Ticket 13 narrowed missing from Ubuntu to a
  dependency in no index on any architecture; one present elsewhere is
  report-only, reason "dependency not built on `<arch>`". Ticket 13's
  amendment, point 8, keeps that report-only outcome for full
  architectures once allowlist needed is built (slice 13a).
- **Live cases** (run 43, design journal #27): 12 of the 18 "not built
  on the architecture" sources are on full architectures. Checked on
  Launchpad, one by one:
  - **deliberately not built there** (7 blocked packages): `sagemath`
    needs `giac`'s `libgiac-dev` and `xcas` (no ppc64el or s390x build
    record); `coq-corn` needs `coq-bignums` and `coq-math-classes` (no
    armhf record); `r-cran-diffobj` needs `dh-r`'s
    `r-pkg-team-core-architecture` (no armhf record); `ceccomp` needs
    `linux`'s `linux-bpf-dev` (no riscv64 record); `kylin-ai-subsystem`
    needs `kylin-ai-subsystem-plugin` (no armhf record); `frescobaldi`
    needs `python3-pyqt6.qtpdf` (`pyqt6` builds on ppc64el without that
    binary); `aqemu` needs `qemu-system-common` (`qemu` builds on armhf
    without it);
  - **failed to build** (2): `cadquery` needs `python-ocp`, `vg` needs
    `libgbwtgraph`; both are in the release pocket, built on riscv64
    only and "Failed to build" on amd64, arm64, ppc64el and s390x;
  - **in dependency wait** (1): `osmo-ggsn` needs `libosmo-netif` on
    armhf;
  - **virtual packages, not followed** (2): `rust-age`, `nala` (Rust
    feature packages, provided through Provides).
- **The likely remedy** for the first group is the blocked package
  dropping the architecture, then the removal of its old binaries there,
  which is close to dropped architecture (ticket 01): there the package
  narrowed its own `Architecture` field; here it has not yet.
  `r-pkg-team-core-architecture` is already noted (design journal #25) as
  an architecture-restriction virtual that probably belongs with dropped
  architecture.
- **Nothing files today** for the failed builds either: the FTBFS case
  reads sources in -proposed, and these dependencies are in the release
  pocket.

## Open points

- Whether this is a case at all, or report-only by design; and if a
  case, a new one or a variant of dropped architecture.
- Detection: telling "deliberately not built" (no build record, the
  `Architecture` field or `Package-List` excludes the architecture) from a
  failed build or a dependency wait, from the same build-record read as
  slice 13a.
- The bug: target (the blocked package only, or the dependency too),
  remedies (drop the architecture, or have the dependency built there),
  tags, subscribers, assignment.
- The failed-build and dependency-wait shapes: report-only with their
  reason, or a bug on the dependency's own failure (the FTBFS case does
  not see the release pocket).
- Policy row: scope, wait, starting mode.

## Comments
