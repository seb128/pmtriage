emoslib 2:4.5.9-12build1 — a package Debian removed, triaged as an FTBFS (2026-09-26).

Debian removed emoslib from unstable on 2026-01-30 (ROM; Obsolete). reverse-depends src:emoslib: only Recommends from metapackages (gis-devel, science-meteorology, science-meteorology-dev); reverse-depends -b: none. The right action was removal from Ubuntu. The model proposed a CMake-4 FTBFS bug instead: nothing in the facts said Debian had dropped the package.

Also exposes a build classification bug: the headline diagnosis took the highest-confidence per-arch label (unmet-build-dependency 0.9 on arm64/ppc64el) over the real configure error on amd64/amd64v3/s390x (CMake 0.8), so reportable-ftbfs was false and debug-build never ran.

The maintainer removed the candidate from -proposed on 2026-09-26, so this fixture is the only remaining copy of the live case.

Facts updated 2026-09-26 with debian-status and reverse-depends, rebuilt from the saved tracker/madison pages and reverse-depends output in tests/fixtures/debian/ (the live package is gone). The dispatcher now routes it to investigate-debian-removal first; replayed with Opus 5.5 it proposed the right removal bug (journal #11). builds.yaml is still the pre-fix snapshot (reportable-ftbfs false).
