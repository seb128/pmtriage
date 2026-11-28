# Dedupe and bug lifecycle

Type: grilling
Stage: 1
Status: resolved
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
- 2026-11-11, from [Interpretation points](02-judgement-points.md): the
  "is it already reported" rule fills the **bug coverage** interface: one
  problem and one candidate bug in, `covers` / `does-not-cover` / `unsure`
  out. This ticket decides how candidates are found, the alpha rule, and
  what unsure leads to. Nothing can check the answer, so the rule should be
  conservative.
- 2026-11-11, decided: a bug-coverage answer of **unsure** makes that one
  case report-only: nothing filed, and the run summary lists the package,
  the case and the candidate bug's link. Other cases on the same package
  are judged on their own. Reason: a duplicate on a bug a human already
  linked costs more than a delayed filing that the run summary shows.
  Commenting on the candidate bug was rejected (a write to a bug pmtriage
  does not own, made on a guess).
- 2026-11-11, Sebastien, backlog: as in startriage, a review mode listing
  unsure items with a recommendation for a human to act on. Reviewed: kept
  for stage 2 or later (the alpha heuristic has no recommendation to give),
  limited to unsure answers, each human answer recorded as an evaluation
  label. Added to the map's fog.
- 2026-11-11, decided: **candidate bugs** for the coverage point are (1)
  bugs linked on the excuse, (2) open bugs on `ubuntu/+source/<pkg>`
  tagged with the case's tag, (3) open bugs there tagged `update-excuse`.
  pmtriage's own bugs are matched exactly from its record, outside the
  coverage point. "Open" excludes Fix Released, Won't Fix, Invalid,
  Expired. All open bugs of the package were rejected (noise on large
  packages; unsure would silence filings). MIR dedupe on the dependency is
  in the [Case catalogue](01-case-catalogue.md).
- 2026-11-11, decided (Sebastien's suggestions, reviewed): two
  **measure-only sources** run alongside and never block a filing; their
  hits are listed in the run summary next to the filing: a free-text search
  with a fixed phrase list per case (for FTBFS: `FTBFS`, `fails to build`,
  `build failure`), and open bugs filed since the candidate version's
  upload, capped at the 5 most recent. Promoted to full sources only if the
  data shows real duplicates. To verify: Launchpad's `search_text` and
  creation-date filters on bug-task search.
- 2026-11-11, decided: **alpha bug-coverage heuristic**, in order:
  (1) bug created before the blockage start, with no devel-series task and
  no mention of the candidate version: `does-not-cover`; (2) bug carries
  the case's tag: `covers`; (3) anything else: `unsure`. **Blockage
  start**: upload date of the first version in -proposed newer than the
  release-pocket version (first upload ever for a new package); a bug filed
  on an earlier -proposed version of the same blockage still covers. The
  coverage input gains two facts: the bug's creation date and the blockage
  start. The measure-only "recent bugs" window is amended to start at the
  blockage start. Known weak spots, measured via the unsure count: linked
  bugs with no case tag (often about autopkgtest) are always unsure.
- 2026-11-11, decided (from Sebastien's suggestion, reviewed): **one
  distinct case tag per filing case**; coverage rule 2 matches only that
  tag. Missing from Ubuntu gets a new tag; dropped architecture and
  leftover binary each get a distinguishing tag next to `nbs` (which
  archive admins rely on), since a shared `nbs` would let one case "cover"
  the other. Names chosen at implementation against Ubuntu's official tag
  list, requested from bug control if missing. Until then, `nbs` alone is
  `unsure` for those two cases.
- 2026-11-11, decided: **closing its own bugs** only on positive evidence
  of a fix, per case: FTBFS, a version >= the filed one built on every
  listed architecture; dropped architecture, stale binaries gone from the
  release pocket; leftover binary, gone from -proposed; missing from
  Ubuntu, the missing package or version now in the release pocket or
  -proposed; new MIR requirement, the excuse no longer lists the
  dependency. In every case, migration past the filed version also counts.
  Status Fix Released, with a comment naming the clearing fact and links.
  Condition gone without fix evidence (still building, deleted from
  -proposed, lookup failure): bug stays open, listed in the run summary.
  On a multi-task bug, only the task pmtriage filed for is changed.
- 2026-11-11, decided: **human action on a pmtriage bug**. (1) A human
  closes it (Invalid, Won't Fix, Fix Released): pmtriage leaves it alone
  and does not refile the same case on that package until the blockage
  start changes. (2) A human reopens a bug pmtriage closed: pmtriage never
  closes it again; the run summary notes fix evidence if any. (3) Other
  edits (comments, assignee, status, tags, description) do not stop closing
  on fix evidence, except removing the case tag, which ends pmtriage's
  management of the bug (listed in the run summary).
- 2026-11-11, decided: **own-bug key** is (source, case, blockage start):
  at most one open pmtriage bug per key; a newer version or a changed
  architecture set in the same blockage files nothing new. *Case* is an
  identifier from a fixed list (`ftbfs`, `dropped-architecture`,
  `leftover-binary`, `missing-from-ubuntu`, `mir-requirement`), stored
  against the bug number; each case defines its bug's tags (series,
  `update-excuse`, its case tag, `nbs` where it applies). Recognising its
  own bugs never depends on reading tags back. The FTBFS close check uses
  the architectures failing in the latest run.
- 2026-11-11, decided (Sebastien's suggestion, reviewed): **update
  comments** on pmtriage's bugs when the condition changes materially (new
  version in the same blockage, failing architecture set changed), once
  the change has stood for the case's wait, as allowed by the policy
  table (dry-run records the comment instead). Comments only, never
  description edits. Also on bugs a human closed, without ever changing
  their status ("human said fixed, still failing" is also flagged in the
  run summary). Not on bugs whose case tag a human removed. Built with
  closing, after the first round. This amends rule (3) of the human-action
  decision above.
- 2026-11-11, decided (amended on Sebastien's challenge): **lookup
  failure**, one rule. If any lookup a write depends on fails (full or
  measure-only candidate sources, closing or update re-checks), pmtriage
  makes no write for that case that run, lists it as "lookup failed" in
  the run summary and retries next run. The summary counts failures per
  lookup. Filing past a failed measure-only source was rejected: it leaves
  gaps in the measurement, clustered on bad Launchpad days.
- 2026-11-11, decided (amends the closing decision, on Sebastien's
  challenge): **deleted from -proposed** closes pmtriage's bug as
  **Invalid** (the package, and so the issue, is no longer there; Won't
  Fix was rejected because the FTBFS is still wanted fixed, for example by
  a re-upload), with a comment citing the deletion record (who, when,
  removal comment). Applies only when the filed version's publication in
  -proposed is Deleted and no newer version is in -proposed; being
  superseded by a newer upload is the same blockage. A later upload is a
  new blockage: if it fails, a new bug referencing the old one.
- 2026-11-11, decided: **closing has no wait**; it happens on the first
  run that sees the evidence. Migration and deletion are read from
  publication records, never inferred from the package leaving the
  excuses.
- 2026-11-13, decided while writing the [build plan](../build-plan.md)
  (amends the update-comments decision): **update comments have no
  wait**. The case's wait applies to filing only; once the bug exists, a
  material change is commented on the first run that sees it. Only
  finished builds count as a change (pending, queued or retrying builds
  do not). Accepted cost: a flaky architecture can produce a comment per
  flip, measured while `update-own` is in dry-run.
- 2026-11-12, decided while writing the [build plan](../build-plan.md)
  (settles a conflict with the [Case catalogue](01-case-catalogue.md),
  which gives the two dropped-architecture variants different modes):
  **two policy rows, one case**. The policy table has one row per variant
  (`dropped-architecture-virtual`, `dropped-architecture-narrowed`); both
  map to the case identifier `dropped-architecture` for the own-bug key
  and the case tag, so a bug filed under one variant stops the other from
  filing.
- 2026-11-18, verified at slice 3 (read-only probe, anonymous
  launchpadlib, `devel` API): `searchTasks` on
  `ubuntu.getSourcePackage(name=…)` honours `tags`, `search_text`
  (full-text; "FTBFS" on glibc returned 6 of 447 open bugs, all
  mentioning it), `created_since` (every task returned was created after
  the date) and `order_by="-datecreated"`, with `status` limited to the
  open statuses. Reading a bug (title, description, tags, `date_created`,
  tasks with `bug_target_name` and status) and the -proposed source
  publications (all statuses, with `date_created`) also work anonymously.
  A series task's target reads `<pkg> (Ubuntu <Series>)`; upstream and
  Debian tasks appear on the same bug and are not series tasks.
- 2026-11-18, decided with Sebastien after slice 3's reviews (refines
  the blockage start and the candidate rules):
  - **Blockage start across series.** When a series opens, Launchpad
    copies -proposed into it with the opening as creation date, so a
    stuck upload looked like a new blockage. Publications are read in
    every series, and each version's earliest creation counts.
  - **Deletions, as an unbroken stretch.** The blockage start is the
    beginning of the last unbroken stretch in which -proposed held a
    version newer than the release pocket, from each publication's
    creation and its removal or supersession date. Being superseded
    keeps the stretch going; a deletion with nothing newer present ends
    it. (The first rule, "after the last Deleted publication", misread
    both a deletion made while a newer upload was present and a deleted
    newer upload with an older one still published.)
  - **Closed linked bugs.** A bug linked on the excuse with no open task
    on this source is listed in the run summary as "linked, closed" and
    not asked: it neither covers nor makes the case unsure. Same "open"
    rule as the two searches. Rule 1's development-series task counts
    only an open task on this source.
  - Refined after slice 3's re-reviews (within the decisions above):
    an upload to a released series' -proposed is a stable update, not
    part of the blockage, so a publication counts only if it was created
    before its series' release date (`datereleased`, read anonymously from
    `ubuntu.series`); the last stretch must hold an active upload in the
    development series; and a missing end date, or an old series' upload
    left active after its release, carries the stretch to the next upload
    but never makes a gap or keeps a blockage open. Probe: stonking was
    released 2026-10-15 13:06, and tenacious copied -proposed over at
    14:40 the same day, so the copied uploads count as made in
    development.
- 2026-11-19, verified at slice 7's gate (case tag names against the
  official list): Ubuntu's 73 official bug tags, read anonymously,
  include `update-excuse` and `ftbfs`, not `nbs`, `leftover-binary`,
  `dropped-architecture`, `missing-from-ubuntu` or `mir-requirement`.
  Launchpad accepts unofficial tags and searches them the same way, so
  nothing here depends on it. Sebastien confirmed `leftover-binary` as
  its case tag and kept `nbs` beside it; the other cases' names are
  confirmed at each case's first interactive run.

- 2026-11-21, at the FTBFS case's first interactive run (slice 11, run
  38): Sebastien filed LP: #2175474 with the tags `tenacious
  update-excuse ftbfs`, so `ftbfs` (an official Ubuntu tag) stands as
  the FTBFS case tag.

- 2026-11-23, from [New dependency not built on i386](13-new-dependency-not-built-on-i386.md)
  (amendment, point 9): the allowlist-needed case keys its own bug on
  (dependency source, architecture), with no blockage start, and records
  the candidate set; the bug has one task per blocked package plus the
  dependency's. Own-bug tasks, observations, human closes and close
  targets become per task. After a decline the key is (blocked package,
  dependency source, architecture).

- 2026-11-28, slice 17 (closing), choices the decisions above leave open,
  for review: (1) an own bug pmtriage closed on every task still holds
  its key (report-only, `own-bug-closed`), so the same blockage files
  nothing new; a person's reopen makes it the key's open own bug again.
  (2) "Architectures failing in the latest run" (FTBFS) is this run's
  matched condition, else the filed one: a run in which the case no
  longer matched has no set to read. (3) New MIR requirement's evidence
  is this run's read of the package's excuse: no result of the case
  names the dependency, and none failed. (4) Closing takes no scope (it
  only touches own bugs, filed in scope) and no wait. (5) A task is
  closed status first, then the comment, each an intent step. (6) An
  interactive close asks only for a reason on `n`, recorded on the
  close check, not as an annotation (it judges no interpretation
  answer). (7) Invalid on deletion reads the filed version's
  publication in the development series only: an older series' copy is
  often Deleted after a series opens.

## Answer

Resolved 2026-11-11 with Sebastien. Detail is in the Comments above.

**Is it already reported** (fills the bug-coverage interpretation point)

| Step | Rule |
|---|---|
| Candidate bugs | linked on the excuse; open bugs on `ubuntu/+source/<pkg>` with the case tag or `update-excuse`. Own bugs matched exactly from the record |
| Measure-only | keyword search per case; open bugs filed since the blockage start (top 5). Listed in the run summary, never block |
| Alpha heuristic | (1) created before blockage start, no devel-series task, no candidate-version mention: `does-not-cover`; (2) carries the case tag: `covers`; (3) else `unsure` |
| Unsure | that case is report-only; run summary shows the candidate bug |
| Lookup failure | no write for that case this run; retry next run |

- **Case tags**: one distinct tag per filing case (new tag for missing
  from Ubuntu; distinguishing tags next to `nbs`); names at implementation.
- **Blockage start**: upload of the first -proposed version newer than the
  release pocket (first upload for a new package); a coverage input fact.

**pmtriage's own bugs**

- **Key**: at most one open bug per (source, case, blockage start); *case*
  is an identifier stored against the bug number; both dropped-architecture
  policy rows map to `dropped-architecture` (amended 2026-11-12).
- **Closing** (no wait, from publication records): Fix Released on
  per-case fix evidence or migration, with an evidence comment; Invalid
  when the version is deleted from -proposed with nothing newer. A later
  failing upload gets a new bug referencing the old one. Ambiguous: stays
  open, run summary.
- **Update comments** on material change (new version, architecture set),
  with no wait (amended 2026-11-13; finished builds only),
  policy-governed, also on human-closed bugs; built
  with closing after the first round.
- **Human action**: a human close suppresses refiling until the blockage
  start changes; a human reopen means pmtriage never closes it again; a
  removed case tag ends pmtriage's management.

**Handed on**: per-bug record fields to
[Decision record and state store](03-decision-record-and-state-store.md);
dry-run versus the own-bug key to
[Write safeguards and policy configuration](05-write-safeguards-and-policy-configuration.md).
Fog added: human review queue (stage 2+), operator alert on systemic
lookup failure.
