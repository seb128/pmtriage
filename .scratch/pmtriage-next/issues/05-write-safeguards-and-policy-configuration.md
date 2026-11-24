# Write safeguards and policy configuration

Type: grilling
Stage: 1
Status: resolved

## Question

With no human in front of each write, what stops a classifier bug from filing wrong bugs across the archive? Covers: per-run write caps, dry-run and promotion of a case to automatic, how a team opts in to FTBFS / test-failure reports, where the policy table lives (file in the repo, charm config), and which component holds the write token.

## Comments

- 2026-11-11, from [Dedupe and bug lifecycle](04-dedupe-and-bug-lifecycle.md):
  to decide here, how dry-run interacts with the own-bug key (source,
  case, blockage start): whether a dry-run "would file" is recorded once
  per key rather than every run, and what happens to it when the case
  switches to automatic. Closing, Invalid-on-deletion and update comments
  are writes too and fall under the policy table.
- 2026-11-11, inputs from Sebastien's Pydantic lessons, reviewed with him:
  - **The writer takes a validated model object, never a dict.** The old
    writer accepted two shapes for the same field without complaint.
  - **Config format of the policy table.** PyYAML follows YAML 1.1:
    `mode: off` and an unquoted `no` load as `False`, `1.10` as `1.1`,
    before validation runs. The file that controls automatic filing must
    not be misread this way: decide the format (TOML, or YAML with a
    1.2-safe loader) and validate it into a class.
  - **A dry-run "would file" holds the full bug proposal as a typed,
    validated field.** The old `reduce.py` rewrote the op in place and
    left the set-aside bug flat and unvalidated.
- 2026-11-11, decided: **a policy row is one case's entry** in the policy
  table: a scope (all of proposed, or opted-in teams) set once per case,
  and a separate mode per write kind (`file`, `close`, `comment`), each
  `dry-run` or `automatic`; a missing case or write kind is report-only.
  Closing can thus be proven in dry-run while filing is automatic.
  Rejected: one mode for all writes (couples a low-risk filing to an
  untested close); a scope per write kind (closing only touches own bugs,
  so its scope follows from filing's). `GLOSSARY.md` *Policy table* and
  *Dry-run* widened from filing to all writes.
- 2026-11-11, decided (on Sebastien's challenge): **writes happen as the
  run goes, capped by a running counter**. Each (case, write kind) counts
  its writes this run; once it reaches its cap, later matches are
  recorded as would-file with reason `cap-exceeded` and the run summary
  flags the case; other cases keep writing. Caps live in the policy row,
  at least 10 per (case, write kind), sized for busy periods such as the
  start of a cycle. Rejected: deferring all writes to the end of the run
  to trip all-or-nothing (a 5k-package run can take hours; a Launchpad
  failure late in the run would lose everything, as happens to britney);
  a canary pause (the same problem, smaller); a latch needing a human to
  clear. A crash loses nothing written; the own-bug record and intent
  rows prevent refiling. Whether a crashed run resumes rather than
  re-evaluating everything goes to the Deployment fog.
- 2026-11-11, from Sebastien: a case is brought up through **interactive
  runs**, as in ubuntu-sponsoring-frontdesk (`--dry-run` /
  `--interactive` / `--yes`, a `[y/N]` per write, refused without a TTY):
  he runs it, decides each write, and iterates on problems in a coding
  session. By the time a case goes automatic, interactive runs have
  covered the current proposed, so it starts with an empty backlog.
- 2026-11-11, decided: **write modes are a run flag over the per-case
  modes**, as in frontdesk: `--dry-run` (nothing written), `--interactive`
  (a human drives the run), unattended (the per-case modes apply). In an
  interactive run, every write a policy row names, `dry-run` or
  `automatic`, is shown with its full proposal and waits for `[y/N]`
  (refused without a TTY); cases with no row stay report-only; caps do
  not apply. A yes is written and recorded as a `right` annotation, a no
  as a `wrong` annotation with an optional reason, both `human-reviewed`:
  interactive runs are where Sebastien drives the process and reviews
  accuracy, and they feed the alpha's first accuracy figure. Switching a
  case to `automatic` stays a deliberate policy edit. Rejected: an
  `interactive` mode inside the row (mixes how a case is configured with
  who is at the keyboard). Not in conflict with "no per-action human
  approval": the unattended service never waits on a human.
- 2026-11-11, decided: **dry-run and the own-bug key**. A dry-run
  would-file is the case evaluation row in the state store (outcome
  `would-file` with its typed proposal), written every run; no separate
  table keyed by (source, case, blockage start). The run summary splits a
  case's would-files into *new* (no earlier `would-file` row for that key)
  and *still pending*. On a switch to `automatic` nothing carries over:
  the next run re-evaluates from fresh facts and files what still
  matches, under the cap; old would-file rows are never replayed (they may
  be weeks stale). Expected path: an interactive run over the current
  proposed just before the switch.
- 2026-11-11, decided: **team opt-in**. A team is a key in
  `package-team-mapping.json` (static-reports.ubuntu.com; 23 teams, 5,364
  packages, 83 in several teams), read each run as a fact; if the read
  fails, team-scoped cases are `lookup-failed` and write nothing. Opt-in
  is a list of team names in the policy row's scope, per case; a team asks
  and the operator edits the table (no self-service in the alpha). A
  package is in scope if any of its teams opted in; a package in no team
  or only in `unsubscribed` is never in a team scope. A team name absent
  from the mapping is a configuration error that stops the run.
- 2026-11-11, decided (on Sebastien's naming): **four write kinds, split
  by whose bug is touched**, each with its own mode and cap in the policy
  row; this replaces `comment` in the first decision above.
  - `file`: a new bug, with its tags, subscriptions and assignee (one
    intent row);
  - `close`: own bug, Fix Released or Invalid with its evidence comment;
  - `update-own`: own bug, condition-changed comments, tag or task edits;
  - `update-other`: a bug pmtriage did not file, any edit (tag, task or
    affects-another-package, comment, subscription), never a close.
    Expected to be common (MIR on an existing bug, tagging an open bug,
    later the uninstallable build-dependency culprit), and riskier: a
    mistake lands on a bug a human is working.
  Rejected: folding foreign-bug edits into `file`; the names `update` and
  `change` (same meaning, the difference is ownership).
- 2026-11-11, decided: **policy table is a TOML file in the repo**
  (draft: [policy example](../assets/05-policy-example.toml)): one table
  per case with scope, wait, and per write kind a mode and cap; a
  `schema-version` key. Loaded with stdlib `tomllib`, validated into a
  policy class (`extra="forbid"`, modes an enum, caps at least 10); any
  error stops the run before a write. Changes go through a commit, so a
  promotion or a new team is a reviewable diff; the run record's config
  hash ties each decision to its policy. The charm only selects which file
  (staging can use an all-dry-run one), never carries its contents.
  Weighed: YAML is more familiar in Ubuntu ops (netplan, snapcraft, charm
  config) and, with a strict class, most YAML 1.1 misreads fail loudly
  rather than silently; TOML chosen because it cannot be misread at all
  and is the Python-tooling standard (`pyproject.toml`). Rejected: YAML
  with `ruamel.yaml` (extra dependency, and every contributor must avoid
  plain `yaml.safe_load`); the table in charm config (no review trail).
- 2026-11-11, decided: **one writer holds the write token and enforces the
  policy**. Only the writer loads the Launchpad write credential (path is
  configuration: Sebastien's token in dev, the bot's in staging); fact
  gathering, classifiers and interpretation points read Launchpad
  anonymously, so a classifier bug cannot write. For each write the writer
  takes a validated proposal object (one class per write kind, never a
  dict), checks run flag, the case's mode for that write kind and the
  running cap, then writes with its intent row, prompts (interactive), or
  records `would-file` / `cap-exceeded`, as frontdesk's `LPClient._decide`.
  It refuses `close` and `update-own` on a bug not in the own-bug record,
  and any close under `update-other`. A test checks nothing outside the
  writer imports the write login. Anonymous reads are expected to suffice:
  Sebastien expects `update-excuse` bugs to be public (accepted cost: a
  private bug covering a blockage is invisible to dedupe). To verify at
  implementation; any read that needs auth uses a separate read-only
  token.
- 2026-11-11, decided: **global stop file**. The writer checks for a
  `STOP-WRITES` file in the state directory before every write, so it
  takes effect mid-run; while it exists the run continues as `--dry-run`,
  every write recorded as would-file with reason `stopped`, flagged at the
  top of the run summary. Only a human removes it; the charm exposes
  `stop-writes` / `resume-writes` actions (mechanism to Deployment). Caps
  bound damage without a human; the stop file is what a human reaches for
  once they notice.
- 2026-11-24, amended (slice 13 review, from Kimi's finding): **the stop
  file is checked before every intent, not between its steps.** A
  filing's create and follow-ups, and an `update-other`'s task,
  assignment, subscriptions, tags and comment, count as one write.
  Stopping between them would leave a half-edited bug on Launchpad (a task
  added with no comment saying why); finishing them limits the damage to
  that one bug. Recovery checks the stop file again before it finishes a
  pending intent.
- 2026-11-11, decided: **promotion to `automatic` is Sebastien's
  judgement, backed by figures**. A read-only report shows each case and
  write kind's interactive record (yes/no counts, recent `wrong` reasons,
  cap-exceeded history); the promotion commit quotes them, so the diff
  that turns a case automatic carries its evidence. Rejected: a hard
  threshold enforced by the policy loader (invented without data, couples
  loading to the annotations table); judgement alone (no trace of why a
  case was trusted). The report is not yet on the map: added to the
  Evaluation set fog's stage-1 part, next to the annotation path.
- 2026-11-11, decided: **`--dry-run` is the default** when no flag is
  given, as in frontdesk; a bare run never writes. Unattended writing
  needs an explicit flag.
- 2026-11-12, decided while writing the [build plan](../build-plan.md)
  (amends "a policy row is one case's entry"): **dropped architecture has
  two policy rows**, `dropped-architecture-virtual` and
  `dropped-architecture-narrowed`, each with its own scope, wait, modes
  and caps, as in the draft. Both map to the one case
  `dropped-architecture` of
  [Dedupe and bug lifecycle](04-dedupe-and-bug-lifecycle.md) for the
  own-bug key and the case tag.
- 2026-11-12, decided while writing the [build plan](../build-plan.md)
  (settles a conflict with the [Case catalogue](01-case-catalogue.md),
  which says three cases "start as automatic"): **every policy row starts
  in `dry-run`**. The committed `policy.toml` has every write kind in
  `dry-run`; the draft's `automatic` entries are not carried over. Cases
  the catalogue marked automatic need no proving period and are promoted
  by the usual commit right after their first interactive pass.
- 2026-11-18, verified at slice 3: every read slice 3 makes works
  anonymously (binary and source publications, bugs with their tasks,
  bug-task search with tags, free text and creation date); probe details
  on [Dedupe and bug lifecycle](04-dedupe-and-bug-lifecycle.md).

## Answer

Resolved 2026-11-11 with Sebastien. Detail is in the Comments above.

| Topic | Decision |
|---|---|
| Policy row | per case (per variant for dropped architecture, amended 2026-11-12): scope, wait, and per write kind a mode (`dry-run` / `automatic`) and a cap; anything missing is report-only; every row committed in `dry-run` (amended 2026-11-12) |
| Write kinds | `file`, `close`, `update-own`, `update-other`, split by whose bug is touched |
| Run flags | `--dry-run` (default), `--interactive` (`[y/N]` per write, answers recorded as annotations, no caps), unattended (per-case modes apply) |
| Caps | writes as the run goes; running counter per (case, write kind), at least 10; beyond it `cap-exceeded`, flagged in the summary |
| Dry-run | a would-file is the case evaluation row, every run; summary splits new from still pending; nothing carries over on promotion |
| Promotion | Sebastien's judgement, backed by a read-only report's figures quoted in the commit; after an interactive pass cleared the backlog |
| Team opt-in | teams from `package-team-mapping.json`; list per case; any of a package's teams counts; unknown team stops the run |
| Policy file | `policy.toml` in the repo ([draft](../assets/05-policy-example.toml)), `tomllib`, strict class; charm selects the file only |
| Writer | sole holder of the write token; enforces policy; takes validated proposal objects; other reads anonymous |
| Stop | `STOP-WRITES` file checked before every write, an intent's steps being one write (amended 2026-11-24); removed only by a human |

**Handed on**: crash resumption to the Deployment fog; the promotion
report to the Evaluation set fog (stage-1 part); the stop actions'
mechanism to Deployment. **To verify at implementation**: that no read
pmtriage needs requires authentication. No ADR.
