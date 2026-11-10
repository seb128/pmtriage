# Dedupe and bug lifecycle

Type: grilling
Stage: 1
Status: open
Blocked by: 01 (resolved)

## Question

How does pmtriage decide a problem is already reported (excuse-linked bugs, Launchpad search by tags, its own record of filed bugs), and what does it do when unsure? Under which exact conditions does it close a bug it filed (package migrated, new upload builds), and what if a human has edited the bug since?

## Comments

- 2026-11-10, session ended before any decision. First question put to
  Sebastien, not yet answered: when a package already has an open
  `update-excuse` bug that pmtriage did not file, (a) a bug carrying the
  case's tag (`ftbfs`, `nbs`) counts as that case reported; (b) a bug with
  no case tag means pmtriage files nothing for any case on that package and
  lists it in the run summary. Sebastien's reaction to (b): "So we would
  never report a bug because we are unsure?" The rule applies only to
  packages that already carry a human-filed bug, but (b) may be too
  cautious. Alternative to weigh: file anyway and reference the existing bug
  in the body.
- Data (excuses snapshot of 2026-09-30): 71 of 629 sources carry a linked
  `update-excuse` bug; 54 of those have a build-type reason (`missingbuild`,
  `no-binaries`), 69 have `autopkgtest`.
- pmtriage's own bugs are recognised exactly, from its record of case and
  filing condition.
