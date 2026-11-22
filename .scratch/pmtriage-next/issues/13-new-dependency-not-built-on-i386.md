# New dependency not built on i386

Type: grilling
Stage: 1
Status: open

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
