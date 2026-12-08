# pmtriage

Triage of packages stuck in Ubuntu proposed-migration: identify why each is blocked and report it.

## Language

**Case**:
A kind of blockage that pmtriage recognises, such as a leftover binary or a regressing FTBFS.
_Avoid_: Skill, playbook entry

**Dropped architecture**:
A case where the new source deliberately no longer builds on an architecture that still carries binaries from the previous version.
_Avoid_: Arch-restriction NBS

**Leftover binary**:
A case where -proposed still holds a binary from an earlier upload that the newest upload no longer builds, blocking migration until an archive admin deletes it.
_Avoid_: Cruft, plain NBS

**FTBFS**:
A case where the candidate fails to build in its own source: at sbuild's `build` stage on an architecture where the release version did not fail, or, for a new package, on every architecture it tried with none built or pending. An excuse with no old version whose "missing build on" lines name an older version's binaries still in the release is not a new package: those architectures regress.
_Avoid_: Build failure (which includes builder faults and uninstallable build-dependencies)

**Fail stage**:
The sbuild stage a build failed in, read from the log's `Fail-Stage:` line. A fact: `install-deps` means the build-dependencies could not be installed, not an FTBFS.

**Manual sync**:
A version copied from Debian by a developer rather than by the auto-sync; for assignment it counts as that developer's upload.

**NBS**:
A binary in the release pocket that its source no longer builds; cleared by archive admins after migration and never a pmtriage case.

**Missing from Ubuntu**:
A case where the candidate needs, at runtime or to build, something that neither the release pocket nor -proposed holds on any architecture, as a package or through Provides, at a version that meets the relation.
_Avoid_: Unsatisfiable dependency (britney's line, which also covers a dependency present but not installable)

**New MIR requirement**:
A case where binaries of the candidate in main now depend on binaries of a source in universe. One bug per dependency source, titled `[MIR] <source>`: filed on the blocked package with an Incomplete task on the dependency, or the package is added to an existing MIR bug.
_Avoid_: Component mismatch (britney's name for the line, which also covers multiverse)

**MIR bug**:
An open bug on a source whose title starts with `[MIR]` (the MIR team's convention, case ignored); a closed one does not count.

**Shared key**:
What one bug is filed for across packages of a case (new MIR requirement: the dependency source; allowlist needed: the dependency source and the architecture, as `<source>/<arch>`); a package gets one result per shared key, each with its own bug. Allowlist needed joins an own bug whose key is any of its candidate sources, not only the one with the smallest closure. A second package with the same key joins the open own bug by `update-own`, or a dry run's would-file for it; a pending filing for the key holds it (`intent-pending`), and so does a closed task that blocks nothing, such as the MIR's (`shared-task-closed`), or a removed case tag (`management-ended`: the bug keeps its key, but takes no more writes). The same package after a new blockage start has its task there already (`own-bug`).

**Partial architecture**:
An architecture that builds only the sources on its allowlist (in Ubuntu today, `i386` only); a config list in pmtriage.

**Allowlist**:
The Launchpad packageset of sources a partial architecture builds (`i386-whitelist` for i386), maintained by archive admins; a source not on it has no build record there.
_Avoid_: Whitelist (except as the packageset's literal name)

**Allowlist needed**:
A case where the candidate needs, on a partial architecture, a dependency that another architecture has but whose source has no build record on the partial one and whose `Architecture:` field allows it; the bug asks to add it to the allowlist or to stop needing it there.
_Avoid_: Missing from Ubuntu (which now means absent on every architecture)

**Closure**:
For an allowlist-needed bug, the other sources that enabling the dependency on the partial architecture would also need, through runtime and build dependencies, recursively: `Build-Depends` and `Build-Depends-Arch` with no build profile active, and the Pre-Depends and Depends of the needed binaries read from amd64; a clause met on the partial architecture needs nothing. The bug lists at most 50 names, with the count.

**Subject** (of a bug-coverage question):
What the problem is about beside the package, for a case whose bugs are shared (its shared key or declined key). A candidate whose title names another subject for sure (`[MIR] <source>`, pmtriage's allowlist titles) does not cover; one not read for sure is `unsure`; the same subject is left to the case-tag rule, never to the age rule, since a subject spans blockage starts.

**Waiting in -proposed**:
Recognised, nothing to file: everything the candidate needs exists, at least one of it only in -proposed (to migrate together, or a source there not yet built), or the excuse is blocked by other britney items (`blocked-by`).
_Avoid_: Dependencies only

**Build reason**:
An excuse reason that makes pmtriage read a source's build records: `missingbuild`, `no-binaries` or `cruft`.

**Builder fault**:
A build that failed for a reason outside the package, known from Launchpad alone: a `Chroot problem`, or a "Failed to build" with no build log. A fact, report-only; a retry is the remedy.
_Avoid_: Infrastructure flake

**Builder failure**:
A failure-extraction label for a "Failed to build" whose log shows the builder, not the package, failing (the build killed for inactivity, a full disk). An interpretation, unlike a builder fault: nothing is filed for that architecture, and the run summary lists it (report-only, reason `builder-failure`) when no other architecture is left.

**Failure extraction**:
The interpretation point that reads the failing `Build` stage of an FTBFS log and answers with an excerpt and a label, or unsure; an unsure answer leaves the bug with its log links only.

**Excerpt**:
The log lines a failure-extraction answer quotes, verbatim and inside the failing stage.

**Fact**:
A value read from an authoritative source, such as a build state or the version in the release pocket; it is wrong only if the source or the code reading it is wrong.

**Interpretation**:
A value drawn from reading evidence, such as which log line is the real error or whether a bug covers a failure; it can be wrong even when the code is correct.
_Avoid_: Judgement, inference

**Interpretation point**:
A place in the pipeline whose answer is an interpretation, not a fact; it has a fixed input and output, so a heuristic, a model or a human can answer it interchangeably.
_Avoid_: Judgement point, typed step

**Annotation**:
A judgement recorded after the fact on whether an interpretation answer, a case evaluation, or a blocked package no case matched (its package evaluation) was right, with its source (a human review, or later evidence such as a fix); its **assessment** is right or wrong, and a wrong one names the part that was wrong and may give the correct answer. Never changes the answer it is about.
_Avoid_: Label (a label is the fixed category in a failure-extraction answer), score, verdict

**Label**:
The category from a fixed list that a failure-extraction answer gives a build failure, such as `compiler-error`.

**Heuristic**:
A rule that fills an interpretation point, such as a regex over a build log; its accuracy has to be measured.

**Policy table**:
The configuration saying, for each case and each write kind, whether pmtriage writes automatically, in dry-run, or only reports, and for which scope; a case whose variants need different modes has one entry per variant.
_Avoid_: Human gate, approval flow

**Write kind**:
One of the four kinds of Launchpad write the policy table governs separately: filing a new bug, closing an own bug, updating an own bug, and updating a bug pmtriage did not file.

**Report-only**:
A case outcome that appears in the run summary with nothing written to Launchpad.
_Avoid_: Flag, propose-only

**Place** (of a source in a run summary):
The one of four places the summary puts each source of the excuses in: case outcomes (a case said something about it), recognised (every blocking reason in a state that needs no bug, ticket 01's "recognised, nothing to file"), report-only (a reason pmtriage only reports: a Debian removal, an autopkgtest regression, a builder fault, a reason it does not know), or blocked, nothing matched. Each britney reason is accounted for on its own; a report-only reason wins over a recognised one, and a source whose only case outcomes are `covered` or `lookup-failed` is placed by its other reasons when one is not accounted for.

**Blocked, nothing matched**:
A source something blocks that no case, recognised state or report-only reason accounts for: the place `review` samples for a case that should have matched.

**Debian removal**:
A source Debian removed (from testing, or from Debian altogether), read from madison and the Debian tracker for each source that is not a valid candidate. Report-only; it sets the source's other matches aside (report-only, reason `debian-removal`), since removing the package is then the likelier remedy. A failed read is `unknown`, never a removal.

**Would-file**:
A case outcome where pmtriage built a full bug proposal but held it back (dry-run, cap reached, writes stopped, or declined in an interactive run); the proposal is recorded.

**Would-update**:
A case outcome where pmtriage built a full edit of an existing bug (a task, tags, a comment) but held it back, for the same reasons as a would-file: of its own bug (`update-own`) or of one it did not file (`update-other`), the write kind telling them apart. The proposal is recorded; joining a would-file of the same run has no bug number.

**Team mapping**:
The `package-team-mapping.json` file from static-reports.ubuntu.com, read each run, giving each team's source packages; a team opts in to a case by its key there. `unsubscribed` is never a team.

**Scope**:
A policy row's set of packages: `all`, or opted-in teams. A package is in scope if any of its teams opted in; a match outside it is report-only, reason `out-of-scope`.

**Wait**:
How long a policy row lets a version sit in -proposed (the excuse's `current-age`) before filing; a younger match is report-only, reason `waiting`.

**Late**:
An excuse whose `current-age` is over 3 days, the archive team's threshold (`generate-team-p-m`), past every wait in the policy; never read from britney's age requirement, 0 for every Ubuntu entry. `pmtriage run --newest N` evaluates the N youngest late entries (equal ages in the excuses' order), `--min-age DAYS` moving the floor; like `--package`, a partial run whose row records the sources it selected.

**Cap**:
The most writes per run for one policy row and write kind (at least 10); dry-run would-files count too, and matches beyond it are would-file, reason `cap-exceeded`.

**Stop file**:
`STOP-WRITES` in the state directory, checked before every write, an intent's steps being one write; while it exists every write is would-file, reason `stopped`. Only a human removes it.
_Avoid_: Kill switch

**Lookup failed**:
A case outcome where a read that a write depends on failed; nothing is written for that case in that run, and the failure is never taken to mean "found nothing".

**Dry-run**:
A policy mode in which a case does everything except the Launchpad write and records what it would have written.

**Interactive run**:
A run started by a person in which every write the policy table names is shown and waits for their yes or no; each response is recorded as annotations on the records the proposal was built from.
_Avoid_: Approval flow, human gate

**Interrupted run**:
A run ended by Ctrl-C, or by end of input at a prompt: every decision made is stored, and a write in progress is an intent the next run's recovery finishes. Its row has an interruption time and no finish time, with the counts reached so far, so the sources it never reached are not called absent from -proposed.
_Avoid_: Stopped run (stopped is the stop file's)

**Verbose** (`pmtriage run --verbose`):
What a person running the tool wants to see while it works, such as the progress counter; off by default, so a run as a service keeps its journal clean. Never developer diagnostics: those, if ever wanted, get their own flag (`--debug`).
_Avoid_: Debug output

**Review**:
A person judging a sample of earlier interpretation answers and case evaluations, chosen from what an interactive run never shows (bugs judged to cover a blockage, failure extractions, blocked packages no case matched); each judgement is recorded as an annotation.
_Avoid_: Audit, labelling

**Accuracy figure**:
Raw counts per interpretation point and answerer version over the distinct inputs it was asked (an input answered again in a later run counts once): how many are annotated, right and wrong by their latest annotation, and unsure. An unsure answer is never right or wrong; a reviewed one is *rightly unsure* or *missed* (there was an answer to find). No percentages; a new answerer version starts its own count.
_Avoid_: Score, precision

**Promotion report**:
Per case and write kind, one line for each of the last runs that decided such a write (interactive answers, writes made, would-writes new and still pending, cap-exceeded, stopped, write-failed), then its latest wrong annotations, and for closes and update comments the latest reasons given for an `n`; the figures a commit making the case automatic quotes. Closes come from the close check, update comments count with the joins of `update-own`.

**Own bug**:
A bug pmtriage filed and keeps a record of; the only kind of bug it may close. Recorded with its own-bug key, at most one open per key: per package (source, case, blockage start), per shared key (case and subject, whichever package filed it), or per declined key (case, package and subject, whatever the blockage start: the bug asking a package to stop using a dependency whose request was declined). Each of its tasks is recorded and read back on its own, with the blockage start of the package it is for; a task that blocks nothing (a MIR's dependency task) has none.

**Intent**:
The row committed before a Launchpad write and completed as the write goes: for a filing, `pending` with the own-bug key and the full proposal, then the bug number as soon as the create returns, each follow-up write as a step, then `done` with the own-bug row; for an update, `pending` with the bug number and the full proposal, each edit as a step, then `done` (with the task it added, or the task it reopened for a later blockage, for an update of an own bug; with the condition it described as the own bug's last commented, for an update comment); for a close, `pending` with the bug and the full proposal (task, status, comment), the status then the comment as steps, then `done` with the task's close on record. An interactive prompt's `yes` is committed with it too, before the write it answers for (a person answering `no` never reaches an intent, so none is ever `no`): it survives a crash or a Ctrl-C once the bug is known, filed directly or adopted by a later run's recovery. The promotion report reads a filing's `yes` from there, matched by its own identity (run, source, case, blockage start, subject), never by bug number, when its run's case evaluation was never written; one whose bug stays unknown (the create itself was interrupted, or recovery found no single bug to adopt) is not reconstructed, so that `yes` can still be lost. A pending intent is what recovery looks at.
_Avoid_: Journal, transaction

**Recovery**:
The step at run start that looks at every pending intent, one at a time, each intent's own `Recovery` already recorded before the next is even looked at (never a list built up front: a Ctrl-C or end of input at a later intent's prompt, read or write never takes back an earlier one's). A filing with no bug number is matched against the bugs pmtriage's account reported on the package since the intent, and adopted only if exactly one matches; otherwise its key stays blocked (report-only, reason `intent-pending`) and the run summary lists it. Any other intent has its remaining steps made, each checked on the bug first so none is made twice. Each finishes with no further edit once a person has closed the package's task (or, for an update, the MIR's; for a reopen, the task again after pmtriage's reopen, its step recorded or Launchpad dating the close after the intent); in an interactive run the person is asked first, and the bug read and checked after their answer. Finishing so, it first records what Launchpad shows it took before the crash (a reopen, a comment by pmtriage's account since the intent); a read that fails leaves the intent pending. Whether it made a real Launchpad write (as opposed to recognising one Launchpad already took, or finding nothing left) is counted on the run the same way a filing, an update, a close or a comment is; a crash or Ctrl-C during that write itself, not at the prompt before it, still loses it, the same in-flight boundary the per-package loop already has.

**Human close**:
An own bug whose task a person closed: its status, read back each run, is closed and pmtriage did not set it. Nothing is refiled for its key (report-only, reason `human-closed`) until the blockage start changes; a reopen ends it.

**Management ended**:
The sticky flag set on an own bug once a person removes its case tag; listed in the run summary, and the bug still holds its key.

**Fix evidence**:
What lets pmtriage close a task of its own bug, read from publication records and never from the package leaving the excuses: for every case, the version filed for (or a later one) in the release pocket (Fix Released), or that version deleted from -proposed with nothing as new there (Invalid, citing the deletion record); then the case's own fact (FTBFS: a version at least the filed one built on every architecture failing in the latest matching run; leftover binary: the leftover versions gone from -proposed; dropped architecture: the stale binaries gone from the release pocket; missing from Ubuntu: every unmet relation met in the release pocket or -proposed; new MIR requirement: the package's excuse, read this run, no longer naming the dependency); for allowlist needed, a blocked package's task when its build on the partial architecture succeeds or its runtime need is met or dropped there, and the dependency's task when every need resolves there (Fix Released), or every blocked task closed and no version that meets the need ever built there (Invalid, "no longer needed"). A MIR's own task is never pmtriage's to close.

**Close check**:
The step after the packages of a run that looks at every open task of every own bug: `would close` or `closed` with the status and evidence comment; `still holds` (no evidence, the case still matches); `condition gone` (no evidence, it does not: the bug stays open); `lookup failed`. A partial run checks only the bugs with a task on its packages. Closing has no wait and takes no scope. An own bug pmtriage closed holds the same blockage of each package with a task on it (report-only, reason `own-bug-closed`): that blockage files nothing new; another package and a later blockage are free, except a later blockage of a package whose task is on a shared own bug still open: `update-own` reopens that task, with a comment naming the new upload. A task reopened this run, or whose reopen is pending from any run, counts as open (so the dependency's task stays open beside it); a pending one is not checked for evidence, its record being the earlier blockage's.

**Human reopen**:
A task pmtriage closed that a read-back finds open: the sticky flag set on it is never cleared (a later reopen by pmtriage keeps it), the task is never closed again, and its fix evidence is still listed in the summary; the bug is open again on record and holds its key. A task open by pmtriage's own reopen, done or pending, is no human reopen. pmtriage's earlier closes stay in the task's close history, so an earlier run's read-back still shows them as pmtriage's.

**Filing condition**:
The exact observed problem a bug was filed for, recorded so a later run can check whether it still holds.

**Other blockers**:
What else blocks a package besides the remedy one bug asks for: another case matched on it, whatever its outcome, or what the case read and set aside, still blocking (sources already in main for a new MIR requirement; dependencies built on another architecture only, or waiting in -proposed, for missing from Ubuntu). A filed body names them, without asking for them.
_Avoid_: Secondary causes

**Blockage start**:
When a package's current blockage began: the upload of the first version in -proposed newer than the version in the release pocket, or the first upload of a new package.

**Case tag**:
The one bug tag that identifies a case on Launchpad, distinct for each case. A bug can carry other tags beside it, such as `nbs` for the two NBS cases; those don't identify a case.

**Candidate bug**:
An existing bug that might already report a problem pmtriage is about to file, checked one at a time for coverage.

**Covered**:
A case outcome where a candidate bug was judged to report the problem already, or where an own bug holds the key (reason `own-bug`, matched from the record, outside the coverage point); nothing is filed and the summary names the bug.

**Declined**:
A coverage outcome for an allowlist request whose dependency task is Won't Fix and whose wording would cover the request (it names the architecture and one of `allowlist`, `whitelist`, `seed`, `enable`, "build on"): it never covers, a blocked package already on it gets nothing new (`declined`, report-only), and another gets a bug asking it to stop using the dependency, its own bug under the *declined key* (blocked package, dependency source and architecture), whatever its blockage start.

**Measure-only source**:
A way of finding existing bugs (a keyword search, recent bugs on the package) whose hits are listed in the run summary but never stop a filing; only its failure does, as for any lookup.

**Investigation layer**:
An optional downstream service that analyses a filed bug's root cause or proposes a fix; not part of the core pipeline.
