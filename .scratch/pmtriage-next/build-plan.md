# Alpha build plan: pmtriage-next

Written 2026-11-12 from the [map](map.md) and its stage-1 tickets. The
design is settled there; this plan only orders the building. Where the plan
had to choose something the tickets leave open, it is listed under
[Choices this plan makes](#choices-this-plan-makes), so it can be challenged
in one place.

Ticket short names used below:

| Short | Ticket |
|---|---|
| 01 | [Case catalogue](issues/01-case-catalogue.md) |
| 02 | [Interpretation points](issues/02-judgement-points.md) |
| 03 | [Decision record and state store](issues/03-decision-record-and-state-store.md) |
| 04 | [Dedupe and bug lifecycle](issues/04-dedupe-and-bug-lifecycle.md) |
| 05 | [Write safeguards and policy configuration](issues/05-write-safeguards-and-policy-configuration.md) |
| 06 | [Reuse audit](issues/06-reuse-audit.md) |
| 09 | [What britney reports about binaries](issues/09-what-britney-reports-about-binaries.md) |
| 10 | [Alpha annotation and review tooling](issues/10-alpha-annotation-and-review-tooling.md) |
| 13 | [New dependency not built on i386](issues/13-new-dependency-not-built-on-i386.md) |

## 1. How to build a slice

A slice is one piece of the build that can be run and checked on its own,
sized for one coding session.

- **One slice per session**, started with:

  ```
  /mattpocock-skills:tdd Implement slice N of .scratch/pmtriage-next/build-plan.md.
  Read the tickets the slice lists first; stop when its done-when is
  met; don't start the next slice.
  ```

- **Model**: Opus for slices marked risky, Sonnet acceptable for the rest.
- **Review**: when a slice is done (tests green, committed), review it in a
  fresh session:

  ```
  /mattpocock-skills:code-review since <commit before the slice>
  Spec: slice N of build-plan.md and the tickets it lists.
  ```

  Sebastien decides which findings to fix. Risky slices get a second review
  with a different model from the implementer.
- **If a slice needs more context than its entry gives, fix the plan, not
  the prompt.**
- **Guardrails** (Launchpad writes, commit messages) are in `AGENTS.md`
  and apply to every session.
- **Code runs and is tested in the Workshop container** (see `AGENTS.md`):
  `workshop run dev check` for lint and tests, `workshop run dev pmtriage …`
  for the tool.
- **Bookkeeping**: at the start of a slice, write the current commit
  (`git rev-parse --short HEAD`) on the slice's *Status* line; at the end,
  the last commit of the slice. The review command takes its
  `<commit before the slice>` from there.
- **"To verify" items**: several slices carry a check the tickets left for
  implementation. Do it with a read-only probe, and write the result as a
  dated comment on the ticket that asked for it. If the result contradicts
  the ticket, stop and tell Sebastien; don't adapt the design in the slice.

## 2. Tech stack

Checked in the Workshop container on 2026-11-12 (Ubuntu 26.04.1, Python
3.14.4). Everything the design assumes is installed: `python3-pydantic`
2.12.5, `python3-launchpadlib` 2.1.0, SQLite 3.46.1 (stdlib `sqlite3` and
the `sqlite3` CLI), `python3-yaml` 6.0.3, `python3-pytest` 9.0.2,
`ubuntu-dev-tools` 0.210, `devscripts` 2.26.7, stdlib `tomllib`. The
existing 512 tests pass there.

| Need | Library | Package | Slices | Note |
|---|---|---|---|---|
| Every class validated from outside input (excuses, TOML, Launchpad, a model answer) or stored as a payload: facts, conditions, answers, proposals, policy | Pydantic 2, based on `model.Model` | `python3-pydantic` | all | `extra="forbid"`, strict, frozen. Plain frozen dataclasses are fine for in-process results and views (store rows read back, summaries). (Reworded 2026-11-18, slice 1 review.) |
| State store | stdlib `sqlite3`, WAL mode | none | 1, 2, then all | |
| Payloads in the store | Pydantic JSON (`model_dump_json`) | none | 1, 2 | never YAML |
| Content hashes, log file names | stdlib `hashlib` (SHA-256) | none | 2, 11 | |
| Run lock | stdlib `fcntl.flock` on a file in the state directory | none | 2 | see choices |
| Policy table | stdlib `tomllib` | none | 1, 4 | |
| Excuses parsing | PyYAML, `CSafeLoader` | `python3-yaml` | 1 | as the old code; parse once per run |
| HTTP downloads (excuses, team mapping, build logs, archive indexes) | stdlib `urllib.request`, `lzma`, `gzip` | none | 1, 4, 10, 12 | **flag 1** |
| Launchpad reads | launchpadlib, `login_anonymously` | `python3-launchpadlib` | 1, 3, 8– | |
| Launchpad writes | launchpadlib, credentials file, writer only | `python3-launchpadlib` | 5– | must fail, never open a browser |
| Debian version comparison, `.dsc` and `Packages` parsing | `debian.debian_support`, `debian.deb822` | `python3-debian` | 1, 3, 9, 12 | **flag 2**: declared in slice 1 |
| Reverse dependencies | `reverse-depends` subprocess | `ubuntu-dev-tools` | 9 | as `revdeps.py` today |
| Debian removal status | madison over `urllib` | none | 14 | as `debian.py` today |
| Command line | stdlib `argparse` | none | 1– | |
| Prompts (`--interactive`, `review`) | stdlib `input()`, `sys.stdin.isatty()`, `$PAGER` via `subprocess` | none | 7, 15 | no curses, no rich |
| Tests | pytest, hand-written fakes | `python3-pytest` | all | as the old tests; no mocking library |
| Lint | ruff 0.17.1 | pip (already in `setup-base`) | all | the one non-apt tool, dev only |
| Type check | mypy 1.19.1, `strict`, with Pydantic's plugin | `mypy` | all | added 2026-11-18 after the slice 1 review; `src/pmtriage` only |

Flags for Sebastien:

1. **HTTP library.** The plan keeps stdlib `urllib.request`, which the old
   code uses, and adds what the audit found missing: a timeout on every
   call and one shared retry helper. `python3-requests` 2.32.5 is in the
   container, but only as a dependency of another package; it is not in
   `setup-base`. Using it would give connection reuse and simpler retries
   for one more declared package. I am not sure which is better over a few
   thousand log downloads; urllib is the default because it adds nothing.
2. **`python3-debian`** 1.0.1 is installed, but only as a dependency
   (of `ubuntu-dev-tools` / `devscripts`). The plan uses it, so the first
   slice that imports it (slice 3) adds it to `setup-base` and to the
   import check in `check-health`. Nothing new is downloaded.
   (2026-11-18: declared in slice 1 after its review, for the leftover-binary
   version comparison.)
3. **"Is it in Ubuntu", with Provides** (slice 12). Launchpad's publication
   records do not resolve virtual packages. The plan downloads the
   `Packages.xz` indexes of the release and -proposed pockets and parses
   them with `python3-debian`. Unsure: how many architectures to read
   (amd64 only is cheap but misses architecture-specific Provides), and
   whether `python3-apt` (also present as a dependency) would be simpler.
   Decide at slice 12.
   (2026-11-21, decided at slice 12, Sebastien: every architecture a run
   needs, parsed with `python3-debian`'s deb822. Probe: the excuses never
   name the unmet dependency, so the -proposed index also gives the
   candidate binary's own Depends. One architecture, all components of
   both pockets: 9 s and 190 MB peak. `python3-apt` is not declared: its
   parser cannot read an in-memory index and falls back to deb822, 2.7 s
   either way for universe amd64.)
4. **launchpadlib at scale.** The audit measured no request times. Slice 8
   measures a run over all build-reason sources and reports the figure; if
   it is hours, caching build records by (source, version, build states) is
   a follow-up, not part of this plan.

Not needed, so not installed: an HTTP mocking library, a TOML writer, any
ORM, any model-call library (no model calls in the alpha).

## 3. Shape shared by all slices

So that every session uses the same names.

**Layout.** New code is a Python package in `src/pmtriage/`, with tests in
`tests/next/` and fixtures in `tests/next/fixtures/` (since slice 16,
`tests/` and `tests/fixtures/`). The launcher
`./pmtriage` at the repository root puts `src/` on the path and calls
`pmtriage.cli.main`; slice 1 replaces the old script with it. The old tree
(`scripts/pmtriage_lib/`, `skills/`, the old tests) is only a source to
copy from: a slice copies the functions it reuses into the new package,
types them, and copies their tests. Nothing is edited in the old tree, so
`make all` stays green; slice 16 deletes it. (Sebastien, 2026-11-12: no
compatibility to keep.)

**Modules** (a starting point; a slice may split one):

| Module | Holds |
|---|---|
| `cli.py` | `run`, `summary`, `review`, `report` subcommands |
| `run.py` | the per-run pipeline below |
| `store.py`, `migrations/`, `payloads.py` | state store, numbered migrations, payload versions and upgrade chain |
| `excuses.py`, `facts.py` | excuses download and parse; typed package facts |
| `lp_read.py` | the anonymous Launchpad client and every read |
| `builds.py`, `buildlog.py`, `archive.py`, `revdeps.py`, `debian.py` | deeper facts |
| `cases/<case>.py` | one rule per case: facts in, match and filing condition out |
| `points/failure_extraction.py`, `points/bug_coverage.py` | the two interpretation points |
| `dedupe.py` | blockage start, candidate bugs, own-bug match |
| `texts/` | bug titles and bodies per case |
| `policy.py` | `policy.toml` loading and the policy class |
| `writer.py` | the only module that loads the write credential |
| `annotations.py`, `review.py`, `report.py`, `summary.py` | annotation writer and the read-only views |

**Pipeline, per run**: take the lock → load policy and run facts (excuses,
devel series, team mapping) → recover pending intents → for each package in
the excuses: gather facts, then for each case: rule → interpretation points
→ dedupe → policy and writer → record. Every package and every case gets a
row, matched or not (03).

**Tables**: `run`, `package_evaluation`, `case_evaluation`, `answer`,
`snapshot` (payloads by content hash), `intent` with its `intent_step`
rows (one per follow-up write that returned), `own_bug`, `recovery` (what
run-start recovery did with each pending filing), `own_bug_observation`
(each run's read-back of an own bug), `annotation`.

**Case identifiers** (04): `leftover-binary`, `dropped-architecture`,
`ftbfs`, `missing-from-ubuntu`, `mir-requirement`.

**Commands**:

```
pmtriage run [--dry-run | --interactive | --unattended]
             [--policy FILE] [--state-dir DIR] [--excuses FILE] [--team-mapping FILE]
             [--package NAME ...] [--credentials FILE]
pmtriage summary [--run ID]
pmtriage review [--bucket B] [--count N]
pmtriage report accuracy | promotion [--runs N]
```

## 4. Decisions taken for this plan

Answered by Sebastien on 2026-11-12 while the plan was written. The first
two settle places where tickets disagreed; they are copied to tickets 01,
04 and 05 as dated comments (2026-11-17).

1. **Dropped architecture: two policy rows, one case.** 04 fixes a single
   identifier `dropped-architecture`; 01 gives its two variants different
   modes and the draft `policy.toml` has two rows. Decided: the policy table
   has one row per variant (`dropped-architecture-virtual`,
   `dropped-architecture-narrowed`), each with its own modes and caps; both
   map to the case `dropped-architecture` for the own-bug key and the case
   tag, so a bug filed under one variant stops the other from filing.
2. **Every row starts `dry-run`.** 01 says three cases "start as
   automatic"; 05 says a case becomes automatic by a commit quoting the
   promotion report after an interactive pass. Decided: the committed
   `policy.toml` has every write kind in `dry-run`. "Starts as automatic" is
   read as "needs no proving period": those cases are promoted right after
   their first interactive pass, by the usual commit.
3. **Order: one case to a real write first.** After slice 1, the slices
   finish everything leftover binary needs to file for real, then widen.
   Reasons: the writer is built and reviewed while the code is small, and
   what a real write teaches arrives before the large cases.
4. **Closing and update comments are the last slices of this plan**
   (17, 18), started only after the first round of real filings.
5. **The wait is measured with the excuses' own age**:
   `policy_info.age.current-age` (days the candidate version has been in
   -proposed; present on all 629 entries of the 2026-09-30 snapshot). A
   case is past its wait when `current-age` is at least the row's wait. It
   is per version: a new upload resets it. It counts from the upload, not
   from the failure. The wait applies to filing only: once a bug is
   filed, update comments are not delayed (decision 9).
6. **Layout**: as in section 3; no compatibility with the old pipeline.
7. **Case tags are placeholders until the first real write.** All tag
   names live in one table in the code. Working names equal the case
   identifiers (`leftover-binary`, `dropped-architecture`,
   `missing-from-ubuntu`, `mir-requirement`, and `ftbfs`); `nbs` stays
   beside the first two. Slice 7 has a gate: Sebastien confirms or changes
   the names against Ubuntu's official tag list before his first real
   filing.
   (2026-11-19: `leftover-binary` and `nbs` confirmed at that gate; each
   other case's tag is confirmed at its first interactive run.)
8. **First opted-in team: Debcrafters** (Sebastien, 2026-11-12, named as
   `~canonical-debcrafters`). The policy scope uses the team's key in
   `package-team-mapping.json`, `debcrafters-packages` (1,330 packages in
   the 2026-09-30 copy), because 05 makes a name absent from the mapping
   stop the run. It is the scope of both team-scoped cases, `ftbfs` and
   `missing-from-ubuntu`.
9. **Update comments have no wait** (Sebastien, 2026-11-13; amends 04,
   which said a change must stand for the case's wait). The wait gives
   the uploader time to react before a bug exists; once the bug exists,
   keeping it accurate matters more, and a human triager would update it
   on sight. A change is judged on finished builds only: a build that is
   pending, queued or being retried is not a change, so a new upload
   whose builds have not finished triggers nothing. Accepted cost: a
   flaky architecture can produce a comment per flip. It is measured
   before any real comment is posted, because `update-own` starts in
   `dry-run` and is promoted with figures like any write.

Not a conflict, noted so nobody reopens it: 01 says one FTBFS bug "per
source package and version"; 04, later, says one per (source, case,
blockage start) and that a newer version files nothing new. The plan
follows 04.

## 5. Slices

Order: 1 tracer → 2 store → 3 dedupe → 4 policy → 5 writer → 6 recovery →
7 interactive (**first real filing possible, leftover binary**) → 8 build
facts → 9 dropped architecture → 10 FTBFS → 11 failure extraction →
12 missing from Ubuntu → 13 MIR → 13a shared bugs → 13b allowlist needed → 14 remaining states → 15 review →
16 report and cleanup → 17 closing → 18 update comments → 18a writer and
report follow-ups.

After slice 12, before slice 13: the backlog item **failure-extraction
heuristic `alpha-2`** (Sebastien, 2026-11-21), in its own session.
Also before slice 13: slice 12's **narrowing** (ticket 13), listed under
slice 12.

Each slice's done-when always includes: `workshop run dev check` is green
(ruff, mypy, the new tests, and the old tests until slice 16).

---

### Slice 1: leftover binary, end to end, in `--dry-run`

Status: done, de29661..6454e5a; review fixes: 3c7df9a, b7753a1, 6429b21, 274af6f

**Risky**: no. No write path exists in this slice.

**Tickets**: 01 (leftover binary), 09 (`cruft`), 03 (store, record
levels), 05 (policy file, `--dry-run` default, writer takes a validated
proposal), 06.

**What it builds**, each layer at its minimum:

- Launcher and package skeleton; `Makefile` lints `src/` and runs
  `tests/next/` as well as the old tests; the Workshop `pmtriage` action
  keeps working.
- Excuses: download (xz), parse once, iterate `sources`. The run row
  records the excuses `generated-date`. `--excuses FILE` reads a local
  file instead.
- Facts class for a package, only the fields this case needs: source,
  old and new version, reasons, `current-age`, the "old binaries left on"
  lines (architecture, binaries, from-version), `old-binaries`.
- Case rule `leftover-binary`: the excuse carries the `cruft` reason.
  Then, for each leftover binary, one anonymous Launchpad read of its
  -proposed publications in the development series, which gives both the
  confirmation that the newest upload did not build it and the
  architectures it is still published on (01). The case is confirmed only
  if every leftover binary is; any failed read makes it `lookup-failed`.
  (2026-11-18, slice 1 review: reworded from "one Launchpad lookup" to
  match the code.)
- Proposal class `FileBugProposal` (target, title, body, tags,
  subscribers) and the bug text: against the source package, tags
  `<series> update-excuse nbs leftover-binary`, `ubuntu-archive`
  subscribed, asking to delete the binary from -proposed.
- Policy: `policy.toml` at the repository root with all rows in `dry-run`
  (decision 2), loaded with `tomllib` into a strict class. Only what this
  slice needs is enforced: the row exists, scope `all`, wait.
- Writer: takes the proposal object; supports only `--dry-run`, returning
  would-file. `--interactive` and `--unattended` exit with "not built
  yet". No credential code.
- Store: one migration creating `run`, `package_evaluation`,
  `case_evaluation`, `snapshot`; payloads stored as JSON with class name
  and schema version 1. State directory from `--state-dir`, else
  `$PMTRIAGE_STATE_DIR`, else `~/.cache/pmtriage/state`.
- `pmtriage summary`: counts, and each would-file with its full proposal.

**Existing modules**:

- Copy and change: `excuses.py` (loader; replace the per-package linear
  scan with one pass), `fetch.py` (download and xz; add a timeout; record
  `generated-date` instead of file mtime), `facts.py` (`_strip_html`, the
  line-parsing style; add `old-binaries` and the `cruft` line), the
  anonymous client from `launchpad.py`, `config.py` (URLs only).
- Replace: the `pmtriage` CLI script (deleted, with `tests/test_cli.py`).
- Reference only: `skills/investigate-nbs/SKILL.md` "Action template" for
  the bug wording.

**Done when**:

```
workshop run dev pmtriage run --dry-run
```

prints a summary for the live excuses: the number of packages evaluated,
"0 Launchpad writes", and under `leftover-binary` one would-file per source
whose excuse carries `cruft` (on 2026-11-10 these were `brial` and
`eclib`), each with target, title, tags, subscriber and an architecture
list read from Launchpad. `workshop run dev pmtriage summary` prints the
same from the store. If no source carries `cruft` that day, run with
`--excuses tests/next/fixtures/excuses_cruft.yaml` and expect `eclib`.

**Tests**: a fixture with the real `eclib` and `brial` excuses entries
plus a few unaffected sources; excuses parsing; the rule (matches on
`cruft`, not on `missingbuild` alone); the Launchpad lookup against a fake
(confirmed, not confirmed, lookup failure); proposal validation (unknown
key refused); policy loading (unknown key, bad mode, cap under 10 all stop
the run); the whole pipeline over the fixture with a fake Launchpad,
asserting the rows written and that the writer was never asked to write.

---

### Slice 2: state store and migrations

Status: done, 2549f5b..8de772f; review fixes: de7e367, 2084913, 95b2b0d, 21bb9e6, cae7765; second review fixes: 1f117d2, 010912e, 66d2b6c, a4715ab; third review fixes: edc0b78, c4dd13f, e12b7dd; fourth review fix: c975071; second-model review fix: 02886aa

**Risky**: yes (payload migrations; a mistake corrupts history).

**Tickets**: 03 (all of it except intent rows and the own-bug record,
which come with the writer in slice 5).

**What it builds**:

- Table migrations: `PRAGMA user_version`, numbered forward-only steps run
  at start-up in a transaction; refuse a database newer than the code.
- Payloads: class name and schema version on every stored payload; new
  writes use the current class; stored payloads are never rewritten;
  reading runs the upgrade chain then validates with the current class;
  the original stays readable.
- The four record levels for every package and every case, matched or not;
  the `answer` and `annotation` tables (empty until later slices) with the
  columns 03 lists (answerer kind and version, unsure source, validation
  errors as `(type, loc)`).
- Snapshots by content hash, so an unchanged package adds rows, not bytes;
  large inputs as hash-named files beside the database.
- Run row: pipeline commit, config hash (the policy file), times, counts.
- One run at a time under a lock; a second run exits and logs the skip.
  WAL mode, so `summary` works during a run.

**Existing modules**:

- Copy the habits from `metrics.py`, not the code: schema number, pipeline
  commit on every record, no untrusted free text, tests cannot touch the
  real store (the `tests/conftest.py` redirection, applied to the state
  directory).
- `metrics.py` itself is not carried over.

**Done when**:

```
workshop run dev pmtriage run --dry-run     # twice
workshop run dev pmtriage summary
```

The second run reports the same would-files, marked *still pending* rather
than *new* (05), and "0 new snapshots" for unchanged packages. Starting a
run while another is going prints "another run holds the lock" and exits
non-zero. `workshop exec dev -- python3 -m pytest tests/next -k "migration or payload"`
passes.

**Tests**: a database at each old `user_version` migrates to current; a
newer database is refused; one stored example per old payload version
loads through the upgrade chain (03 asks for this test by name); a payload
with an unknown key is refused on write; a failed migration leaves the
database unchanged; lock contention; identical facts stored once.

---

### Slice 3: is it already reported (for leftover binary)

Status: done, 27c1f8e..ad0ade2; review fixes: 913be57, 1af74b5, 62d613e, aa113b2, b770909, 7913d6c, 620c0e3, f5c32d1; re-review fixes: e96228e, 21c5516, 9de3cb1, 4a56226; third review fix: 0f23c8d

**Risky**: yes (a lookup error read as "no bug" files a duplicate).

**Tickets**: 04 (candidate bugs, measure-only sources, the alpha
heuristic, blockage start, lookup failure, unsure), 02 (bug coverage
point), 03 (answer rows).

**What it builds**:

- Blockage start as a fact, from Launchpad publication records. The
  summary's *new* / *still pending* split (slice 2) keys on (source, case)
  in `Store.case_evaluations`; add the blockage start to that key here
  (05). (2026-11-18, slice 2.)
- Candidate bugs: linked on the excuse; open bugs on
  `ubuntu/+source/<pkg>` with the case tag or `update-excuse`. Typed bug
  fact: title, description, tags, status, tasks with series, creation
  date.
- Measure-only sources (keyword search per case; open bugs since the
  blockage start, top 5): listed in the summary, never block.
- The bug-coverage interpretation point: input and answer classes, the
  three-rule heuristic with an answerer version, one answer row per
  candidate. `covers` → outcome `covered` with the bug; `unsure` →
  report-only with the candidate's link.
- The one lookup-failure rule: any failed lookup means no write for that
  case this run, `lookup-failed`, counted per lookup in the summary.
- A shared retry helper for Launchpad reads.

**To verify** (04, 05): Launchpad's `search_text` and creation-date
filters on bug-task search; that every read here works anonymously.

**Existing modules**:

- Copy and change: `facts._linked_bugs` (drop `rc-bugs`, which are Debian
  numbers), `launchpad.bug_show` and `_extract_series_tasks`.
- Replace: `prep._lpcli_bug_search` (CLI scraping, empty on error) with a
  launchpadlib search.
- `python3-debian` is already declared (slice 1 review); use its version
  comparison for blockage start.

**Done when**:

```
workshop run dev pmtriage run --dry-run
```

shows, for each `leftover-binary` match, the candidate bugs found and the
answer for each, and the outcome is `would-file`, `covered` (with the bug)
or report-only (unsure, with the bug link). The summary has a "lookups
failed" count per lookup and an "unsure" count for bug coverage.

**Tests**: each heuristic rule on fixtures (old bug with no devel task and
no version mention; bug with the case tag; `nbs` alone is unsure for this
case; linked bug without case tag is unsure); blockage start for a package
with several -proposed uploads and for a new package; a search that raises
gives `lookup-failed` and never `would-file`; measure-only hits never
change the outcome; a failed measure-only lookup blocks the write (04).

---

### Slice 4: policy table

Status: done, a5c295d..32c0b0b; review fixes: 8d82b3f, d6f34df; second review fixes: dcdba0a; third review fixes: bb373c9; fourth review fixes: 169fee6; fifth review fix: 88fee85

**Risky**: yes (it decides whether a write happens).

**Tickets**: 05 (policy row, four write kinds, caps, team opt-in, stop
file, run flags), 01 (scope and wait per case), decisions 1, 2 and 5.

**What it builds**:

- The full policy class: per case a scope (`all` or a team list), a wait,
  and per write kind (`file`, `close`, `update-own`, `update-other`) a
  mode and a cap of at least 10; `schema-version`; the two
  dropped-architecture rows mapping to one case. Any error stops the run
  before anything else.
- Team mapping read each run as a fact; a failed read makes team-scoped
  cases `lookup-failed`; an unknown team name stops the run. The
  committed `policy.toml` scopes `ftbfs` and `missing-from-ubuntu` to
  `["debcrafters-packages"]` (decision 8).
- A read that returns HTTP 200 with something other than the mapping is a
  failed read. This happened from 2026-11-12: the URL
  (`https://static-reports.ubuntu.com/package-team-mapping.json`)
  returned 200 with "Default page for the haproxy-operator charm". Fixed
  by 2026-11-17 (23 teams, `debcrafters-packages` 1,333 packages). Tests
  use `tests/fixtures/team_mapping_sample.json`, never the live file.
- The writer's decision, still with no write behind it: run flag, mode
  for the write kind, wait (`current-age`), scope, running cap per (case,
  write kind), `STOP-WRITES` file checked before every write. Outcomes:
  would-file with reason `dry-run`, `cap-exceeded` or `stopped`;
  report-only with reason `no-policy-row`, `out-of-scope` or `waiting`.
- `--unattended` is accepted; with every row in `dry-run` it writes
  nothing. A row set to `automatic` exits with "writer not built yet".

**Existing modules**:

- Copy and change: `excuses.load_team_mapping`,
  `fetch.ensure_fresh_team_mapping` (timeout; no mtime freshness).
- Reference: frontdesk's `LPClient._decide`, named in 05, for the shape of
  the decision.

**Done when**:

```
workshop run dev pmtriage run --dry-run --policy tests/next/fixtures/policy_no_cruft.toml
```

lists the leftover-binary matches as report-only, reason `no-policy-row`.
With `touch ~/.cache/pmtriage/state/STOP-WRITES` inside the container
(`workshop shell dev`), a run prints "writes stopped" at the top of the
summary. A policy file with `mode = "off"` or `cap = 5` stops the run with
the validation error.

**Tests**: every policy validation error; a 200 response that is not the
mapping is `lookup-failed`; scope by team (any team counts,
`unsubscribed` never does, package in no team); the wait boundary; the cap
(the eleventh match is `cap-exceeded`, other cases keep going); the stop
file appearing mid-run; the config hash changes when the file changes.

---

### Slice 5: the writer and intent rows

Status: done, 6864a39..b621f4d; review fixes: a746e2f, d3af4a3, c8d9042; second review fix: dfd9485; missing `--excuses` file (backlog): 3dcd219

**Risky**: yes.

**Tickets**: 05 (one writer holds the token; refusals), 03 (intent rows,
own-bug record), 04 (own-bug key), 06 (writer findings).

**What it builds**:

- The `file` write: commit an intent row (`pending`, own-bug key, the full
  validated proposal) → create the bug → commit the bug number at once →
  each follow-up write (subscription; assignee later) committed as it
  returns → own-bug row → intent `done`. A failed subscription is a failed
  step, not a warning.
- The `own_bug` table with every field 03 lists, and the key (source,
  case, blockage start), unique among rows not closed. An existing open
  own bug for the key gives outcome `covered` (own bug), outside the
  coverage point.
- Credentials: a file path from configuration, loaded only inside
  `writer.py`, only when the first real write is about to happen; a
  missing or invalid file is an error, never a browser prompt.
  Production Launchpad only: no test instance (Sebastien, 2026-11-12;
  first writes are reviewed one by one in `--interactive`). Target URLs
  come from the client's own service root rather than a second
  hard-coded base, so reads and writes cannot disagree.
- Refusals: `close` and `update-own` on a bug not in `own_bug`; any close
  under `update-other`; a proposal that is a dict.
- A test that nothing outside `writer.py` imports the write login.

**Existing modules**:

- Copy and change: `launchpad.file_bug` (the core call sequence; drop the
  debdiff path), `_load_lp_target` (remove the hard-coded production
  base).
- Replace: `launchpad._auth_client` (browser fallback), `actions.py` (its
  op vocabulary and `REQUIRED_FIELDS` become the proposal classes).
- Copy the `file_bug` tests from `tests/test_launchpad.py`, with its fake
  bug and task classes.

**Done when**: tests only; no command of this slice writes.

```
workshop exec dev -- python3 -m pytest tests/next -k "writer or intent or own_bug"
workshop run dev pmtriage run --dry-run
```

The tests pass, and the dry run behaves as after slice 4 (no credential is
looked for: moving the credentials file away changes nothing).

**Tests**, against a fake Launchpad that records calls: the order of
commits and calls (the intent is committed before the create; the bug
number before the subscription); a crash injected after each step leaves
the rows 03 describes; a second run with an own bug for the key files
nothing; subscription failure leaves the intent unfinished; the refusals;
dry-run never constructs the authenticated client; the import test.

---

### Slice 6: recovery, and respecting what humans did

Status: done, 2dd0679..2a7756b; review fixes: 80153f4; second review fix: 63e5bc6

**Risky**: yes.

**Tickets**: 03 (recovery at run start; human actions derived by
comparison), 04 (human action on a pmtriage bug).

**What it builds**:

- At run start: a `pending` filing intent with no bug number blocks its
  key; search `ubuntu/+source/<pkg>` for bugs reported by pmtriage's
  account since the intent time; exactly one match is adopted and its
  follow-up writes finished; otherwise the key stays blocked and the
  summary lists it. An intent with a bug number and unfinished follow-ups
  is finished. Adoption only runs when writes are allowed; in `--dry-run`
  it is reported.
- Each run re-reads the state of every open own bug as a fact and derives:
  a closed status pmtriage did not set is a human close (no refiling for
  that key until the blockage start changes); a removed case tag sets
  `management ended`. (`human reopened` needs closing, slice 17.)
- Outcomes: report-only with reason `intent-pending` or `human-closed`.

**Existing modules**: none carried over; nothing like this exists (06:
"nothing prevents filing a bug twice").

**Done when**: tests only.

```
workshop exec dev -- python3 -m pytest tests/next -k "recovery or human"
```

**Tests**: zero, one and two matching bugs on recovery; a match older than
the intent is not adopted; a failed search keeps the key blocked;
follow-ups are finished exactly once; a human-closed own bug suppresses
refiling, and a new blockage start lifts it; a removed case tag; recovery
in `--dry-run` writes nothing.

---

### Slice 7: `--interactive`

Status: done, 5d5e77b..8048dca; review fixes: 7c9ef3f; second review fixes: 27c0851

**Risky**: yes (a `y` is a real write).

**Tickets**: 05 (interactive runs), 10 (interactive `y` and `n`), 03
(annotations).

**What it builds**:

- `--interactive`: refused without a TTY; every write a policy row names,
  `dry-run` or `automatic`, is shown with its full proposal and waits for
  `[y/N]`; caps do not apply; the stop file still does.
- `y`: the write happens through the writer, and `right` annotations are
  recorded on the case evaluation and on every answer the proposal was
  built from (each `does-not-cover`; later the failure extraction).
- `n`: one key for what was wrong (`c` case, `b` covering bug plus its
  number, `e` excerpt, `l` label, `o` other), an optional reason; the
  `wrong` annotation lands on that record; nothing is filed. Outcome
  would-file with reason `declined`.
- The annotation writer (append-only; source `human-reviewed`; who is the
  local user name), shared later with `review`.
- `--unattended` with a `file` row in `automatic` writes under the caps
  since slice 6; this slice adds the cap tests beside interactive.
- Recovery in an interactive run: an intent left unfinished by slice 6's
  recovery (adopted bug, follow-up writes missing) is shown with what is
  left to do and waits for `[y/N]` like any other write.
- A fault-injection flag, `--crash-after-create`, for the gate below: the
  writer stops the process right after Launchpad returns the new bug and
  before the bug number is committed, as a real crash would (no cleanup,
  no further commit, non-zero exit). It is refused unless `--interactive`
  is also given, so an unattended run can never crash itself on purpose,
  and it fires at most once per run. Production code, accepted because
  recovery cannot otherwise be tested against real Launchpad (Sebastien,
  2026-11-12).

**Existing modules**:

- Reference only: the old CLI's `_action_summary` as a proposal renderer,
  and `_gate_prompt`'s TTY check.

**Done when**, in a coding session: tests green.

```
workshop exec dev -- python3 -m pytest tests/next -k "interactive or annotation"
```

Then **Sebastien's gate, outside any coding session**:

1. Confirm or change the case tag names in the tag table (decision 7).
   Done 2026-11-19: `leftover-binary` kept, `nbs` kept beside it; the
   other cases' names deferred to each case's first interactive run.
2. Create the Launchpad token in the container (`AGENTS.md`).
3. **First filing, with a crash on purpose**, to test recovery on a bug
   that should exist anyway (no test bug, nobody to confuse):
   `workshop run dev pmtriage run --interactive --crash-after-create`,
   answer `y` on the first leftover-binary proposal (`eclib` if still
   there). The bug is created and the run stops (exit 70). On Launchpad
   it exists with its tags (they are set by the create) but without the
   `ubuntu-archive` subscription; the run was cut before its summary, and
   the intent is `pending` with no bug number.
4. `workshop run dev pmtriage run --interactive`: recovery finds exactly
   that bug among those your account reported since the intent time,
   adopts it, and offers the missing `ubuntu-archive` subscription; `y`
   finishes it. On Launchpad: one bug, complete. The summary lists the
   recovery as `adopted` with the bug number, and the package's case as
   `covered` (`own-bug`) by it. The same run then offers the other
   leftover-binary proposals normally.
   (Gate wording corrected 2026-11-19 at slice 7: tags were already set
   by the create, and the adopted bug shows as covered, not filed.)
5. A third run offers nothing: each bug shows as `covered` by
   pmtriage's own bug.

Gate passed 2026-11-19 with a test user's production token: eclib
LP: #2175102 through the crash and recovery, then ifcopenshell, bear,
secsipidx and brial (#2175105, #2175107, #2175108, #2175109); the third
run offered nothing. Design journal #17. The bugs are left open for
slice 17.

If step 4 finds zero or two bugs, the key stays blocked and listed: stop,
fix the bug by hand on Launchpad, and bring the result to a coding
session.

**Tests**, with scripted input and a fake Launchpad: no TTY is refused;
`y` writes once and records the annotations; each `n` key puts the
annotation on the right record and writes nothing; `b` stores the bug
number as the correct coverage answer; a case with no policy row is never
prompted; unattended respects the cap and interactive does not;
`--crash-after-create` without `--interactive` is refused before any
work; with it, the fake Launchpad holds one bug, the store holds a
`pending` intent with no bug number, and a following interactive run
adopts that bug and finishes it once.

---

### Slice 8: build facts for all of proposed

Status: done, 0db8835..2794afe; review fixes: 2bd386e; second review fixes: 1fb5035. Measured 2026-11-20 (run 30): a full
dry run of 2,824 sources, 931 with a build reason, took 1,535 s and 3,927
Launchpad HTTP requests after connecting (design journal #18).

**Risky**: no.

**Tickets**: 01 ("recognised, nothing to file" and report-only build
states), 09 (what each excuse line means; the look-alikes), 02 (`Chroot
problem` and no build log are facts), 06 (scale).

**What it builds**:

- For every source with a build reason (`missingbuild`, `no-binaries`,
  `cruft`): typed build records of the candidate version and of the
  release version, across all publications of the version (09), reusing
  the distribution and archive objects.
- Typed facts for the states that are not a filing case: build pending or
  running; built but unpublished or held in NEW; already failing with the
  release version; `Chroot problem` or no build log (report-only).
- `--package NAME` to run on named sources during development; the run
  row marks such a run as partial.
- A measurement: time and Launchpad calls for a full run, written into
  this slice's Status line (tech stack flag 4).

**Existing modules**:

- Copy and change: `builds.py` (`BuildRecord` becomes a Pydantic class;
  `get_builds`; the state constants; `classify_builds`' regression check,
  split into facts per architecture instead of one sub-verdict; the `nbs`
  branch is dropped, 09), `prep.write_builds` lines 388–425 (no build log
  means builder fault; judged per architecture), `config.BUILD_REASONS`.
- Copy the tests: `tests/test_builds.py` with its fake client classes,
  and the gating tests of `tests/test_prep.py`.
- Drop: `prep.py`'s mtime and YAML half.

**Done when**:

```
workshop run dev pmtriage run --dry-run --package cracklib2 --package libheif
workshop run dev pmtriage run --dry-run
```

The first shows whatever those two sources are today with their build
facts (or "not in proposed"); neither is ever a filing match from the old
`nbs` rule. The full run completes, and the summary groups sources with a
build reason into: pending or running, unpublished or in NEW, already
failing in release, builder fault, and "not yet classified".

**Tests**: the old `builds` fixtures re-expressed as typed records; the
same version published in two series; a "Successfully built" record on a
missing architecture is never a match (09); a failed build query is
`lookup-failed`, not an empty list; `corpus/` build snapshots
(`cracklib2`, `libheif`, and the FTBFS and dependency-wait ones) load into
the new classes.

---

### Slice 9: dropped architecture

Status: done, 11e97ca..16dd6d1; bug texts as template files (backlog): 1d9b26a; review fixes: 190314f, 918bdc6, 59038ce, 2aac3fe, 5f762be; second review fix: 2ae9858. Live run 2026-11-20 (run 32): 7 dropped-architecture matches, 4 would-file, 3 unsure on a human's linked bug; 4,765 Launchpad requests in 1,706 s (design journal #19)

**Risky**: no (it only produces proposals; the writer is unchanged).

**Tickets**: 01 (dropped architecture, both variants), 09, decision 1.

**What it builds**:

- Variant *virtual*: a dependency wait whose dependencies are all
  `architecture-is-*`.
- Variant *narrowed*: no build record on an architecture across all
  publications of the version, and the `.dsc` Architecture field narrowed
  between the release and candidate versions.
- Both give the case `dropped-architecture`; the policy row is chosen by
  variant.
- The bug: against the source package, tags `<series> update-excuse nbs
  dropped-architecture`, `ubuntu-archive` subscribed; the body reports the
  state of the other architectures; hard reverse dependencies add a note;
  a failed reverse-dependency lookup is `lookup-failed`.
- The second case, so the shared shape moves out of the first:
  `RuleResult` goes from `cases/leftover_binary.py` to `cases/__init__.py`,
  with `condition` typed as the union of the two cases' condition classes
  (or a shared base), and `run.CASES` holds both modules. Adding a case
  must keep needing no change in `run.py` beyond adding it to `CASES`.
  (2026-11-18, slice 1 review.)

**To verify** (01, 09): the narrowed-Architecture rule on a live example.
If none exists, say so on the ticket; the variant stays in dry-run.

**Existing modules**:

- Copy and change: `builds._is_arch_restriction_dep`, `revdeps.py` (keep
  as is, typed result), `prep.write_builds` lines 427–468 (title, pockets,
  reverse-depends preparation), `prep._rmadison_removal_pockets`.
- Reference: `skills/investigate-arch-restriction-nbs/SKILL.md` "Action
  template" for the wording.
- Copy the tests: `tests/test_revdeps.py`, the arch-restriction tests of
  `tests/test_builds.py`.

**Done when**:

```
workshop run dev pmtriage run --dry-run
```

lists `dropped-architecture` would-files (if any source matches today)
with the variant, the architectures, the stale binaries and the
reverse-dependency note. With no live match, the corpus fixture for an
`arch-restriction-nbs` package, run through
`pytest -k dropped_architecture`, produces the expected proposal.

**Tests**: mixed dependency waits do not match; the narrowed rule with a
`.dsc` pair; a build elsewhere in another series is not "no build record";
reverse-depends failure; both variants on one package give one case
evaluation and one own-bug key.

---

### Slice 10: FTBFS

Status: done, 6441ead..2af163b; review fixes: f3199d4; second review fix: 1dac44a (design journal #21). Live run 2026-11-20 (run 33): 309 ftbfs matches, 4 would-file in `debcrafters-packages`, 305 out-of-scope; 5,121 Launchpad requests in 2,473 s (design journal #20)

**Risky**: yes (assignment and subscriptions are new writes, on bugs that
reach uploaders).

**Tickets**: 01 (regressing FTBFS, new package failing everywhere,
assignment, scope, wait), 02 (`Fail-Stage: install-deps` is a fact), 04
(own-bug key over versions).

**What it builds**:

- The rule: "Failed to build" on an architecture where the release
  version built; or a new package built nowhere with one or more failed
  builds. Not a match: already failing in release, builder fault, pending
  or running.
- Build logs downloaded with a timeout, stored as hash-named files; the
  `Fail-Stage` line read as a fact. `install-deps` on an architecture
  takes it out of this case.
- Upload facts: uploader, author of the change, sponsor, or automatic
  sync.
- The bug: one per (source, case, blockage start) covering all regressing
  architectures; tags `<series> update-excuse ftbfs`; no subscribers by
  default; body with regressing architectures and log links, and
  already-failing ones as context. In this slice the body has log links
  only (as an unsure failure extraction would).
- Assignment as part of the proposal: direct upload → uploader; sponsored
  → author assigned, sponsor subscribed; sync → unassigned. The writer
  gains the assign step with the fallback: no right to assign →
  subscribe the same people.

**To verify**: on a sample of Launchpad logs, `Fail-Stage` is always
present and `install-deps` matches the dependency-failure cases (02).
Whether assigning needs `ubuntu-bugcontrol` (01) can only be learned from
a real write: Sebastien's first interactive FTBFS filing; the fallback is
built either way.

**Existing modules**:

- Copy and change: `buildlog.fetch_log` (timeout, stream to file),
  the FTBFS gating in `prep.write_builds`, the regression check from
  `builds.classify_builds`.
- Drop: `buildlog`'s `unmet-build-dependency` gate (`Fail-Stage` replaces
  it) and `prep.is_reportable_ftbfs`.
- Reference: `skills/investigate-ftbfs/SKILL.md` "Action template".
- Copy the routing tests of `tests/test_orchestrator.py` that concern
  FTBFS (lines 174–352) as rule tests.

**Done when**:

```
workshop run dev pmtriage run --dry-run
```

lists `ftbfs` matches: `debcrafters-packages` ones past the wait as
would-file with the assignee or subscribers it would set; younger ones as
report-only `waiting`; packages of other teams as `out-of-scope`.
This is the first live run of a team scope (slice 4 tested it on fixtures
only): check by hand that a matched package in `debcrafters-packages` and
another team is in scope, and one only in `unsubscribed` or in no team is
`out-of-scope`.

**Tests**: regression versus already failing; new package failing
everywhere versus partly built; `install-deps` excluded; no log is builder
fault; each assignment path and the fallback (fake Launchpad refusing the
assign); a new version in the same blockage files nothing new; wait
boundary with `current-age`.

---

### Slice 11: failure extraction

Status: done, 8afe1ce..d273f10; review fixes: bff0c7e (design journal #22, the probe of stored logs). Live run 2026-11-21 (run 37): 288 ftbfs matches, 4 would-file with label and excerpt, 2 builder-failure; 650 extraction answers, 94 unsure (all declined); 5,249 Launchpad requests in 2,051 s (design journal #23)

**Risky**: no.

**Tickets**: 02 (failure extraction, checks, unsure, `builder-failure`),
03 (answer rows, unsure source, validation errors), 10 (interactive `e`
and `l`, and `y` on the extraction answer).

**What it builds**:

- The point's input class (the failing `build` stage of the log, with
  package, version, architecture) and answer class (*found*: verbatim
  lines and a label from the fixed list; or *unsure*).
- Cutting the log to the failing sbuild stage.
- The regex heuristic as the alpha answerer, with a version; no match is
  unsure (source: declined).
- The checks: every excerpt line is in the log verbatim and inside the
  failing stage; a failed check is unsure (source: check failed) with the
  errors as `(type, loc)`.
- A short list of known builder-failure lines giving the label
  `builder-failure`: nothing filed, listed in the summary.
- The FTBFS body gains the label and excerpt per architecture; the
  summary counts unsure answers per point.
- Interactive runs (slice 7 left these for this slice): `n` offers `e`
  (excerpt) and `l` (label) when the proposal was built from a
  failure-extraction answer, and the `wrong` annotation lands on that
  answer (`interactive.WRONG_KEYS`, `annotations.from_response`, the
  answer class added to `Annotation.correct_answer`); `y` also records
  `right` on each extraction answer the proposal was built from.

**Existing modules**:

- Copy and change: `buildlog.py` `SIGNATURES`, `classify_log`,
  `_evidence_line`, `trim`. Labels map to the new list (see choices).
- Copy the tests: `tests/test_buildlog.py`.

**Done when**:

```
workshop run dev pmtriage run --dry-run
```

shows each `ftbfs` would-file with a label and quoted lines per
architecture, or "log links only" where the answer was unsure, and a line
"failure extraction: N answers, M unsure (declined a, check failed b)".

**Tests**: each label on a log fixture; an excerpt altered by one
character fails the verbatim check; a real line outside the failing stage
fails the stage check; `builder-failure` files nothing; unsure files with
links only; the two unsure sources are recorded apart; in an interactive
run, `e` and `l` each put the `wrong` annotation on the extraction answer
of that architecture and `y` marks each extraction answer `right`.

---

### Slice 12: missing from Ubuntu

Status: done, 7e77588..60e19fe. Live run 2026-11-21 (run 39): 61 missing-from-ubuntu matches, 3 would-file (all i386-only, design journal #25), 58 out-of-scope; 92 waiting on another package in -proposed; 5,303 Launchpad requests in 4,366 s; review fixes: b3adcdf, b0663af (design journal #26: `blocked-by` only). Live run 2026-11-22 (run 40, at b3adcdf): 62 matches, the same 3 would-file, 59 out-of-scope, 422 waiting once `blocked-by` only is read; 4 h 39 min; third review fixes: cab4db3

**Risky**: no.

**Tickets**: 01 (waiting on dependencies splits in two; missing from
Ubuntu), 02 (dependency waits and Provides are facts).

**What it builds**:

- "Is it in Ubuntu": a lookup over the release and -proposed pockets that
  resolves virtual packages and Provides, and version constraints.
- The rule: the package needs, at runtime (excuse lines) or to build
  (dependency-wait text), something in neither pocket.
- Nothing to file: waiting on another package that is in -proposed, or a
  build-dependency that exists but is still building or not installable.
- The bug: against the blocked package, tags `<series> update-excuse
  missing-from-ubuntu`, assigned as for FTBFS; the body names the missing
  package or version and quotes the excuse line or dependency-wait text.

**Existing modules**:

- Copy and change: `facts._unsatisfiable_binaries`, the `dependencies`
  handling in `facts.build_facts`, the `Dependency wait` records from
  slice 8.
- Reference: `skills/investigate-dependencies-only/SKILL.md` and
  `investigate-unsatisfiable-dep/SKILL.md` for the decision logic; no
  bug text exists for this case.
- Tech stack flag 3 is decided at the start of this slice.

**Done when**:

```
workshop run dev pmtriage run --dry-run
```

lists `missing-from-ubuntu` matches (would-file, `waiting` under 3 days,
or `out-of-scope`) naming the missing package or version, and the summary
has a "waiting on another package in -proposed" group.

**Tests**: a dependency provided only through Provides is not missing; a
version nothing meets is missing; present only in -proposed is "waiting",
not missing; a failed index download is `lookup-failed`; dependency-wait
on `architecture-is-*` stays with slice 9.

**Follow-up, narrowing (ticket 13)**, done, ad520c6..b8e4b9c; first review fixes: 3f18515; dry-run 2026-11-23 (run 41, `--package`): jpeg-xl, sqlite3, harfbuzz report-only "dependency not built on i386": missing from Ubuntu
matches only a dependency in no index on any architecture. One present on
some other architecture is report-only, reason "dependency not built on
`<arch>`", whatever the architecture. Test: `jpeg-xl`'s
`libgoogle-perftools-dev` (amd64 only) is report-only, not
missing-from-ubuntu. "Another architecture" is every series architecture,
loaded for the check. On a partial architecture, an unbuilt source in
-proposed counts as waiting only if it has a build record there
(`archive.py` assumes it from `Architecture: any` today). Slice 13b sorts
these further.

---

### Slice 13: new MIR requirement

Status: done, e3d8085..6270c9a; code f173e5a; run 44 fixes bb960bc, 9ac5c6e; first review fixes 87f56b8..413ac9e; second review fixes cf05642..2189536, fcd37b1; third review fixes f176057..89a3363; fourth review fixes e428290..21fc628; fifth review fixes a4e07b6, d24716c. Live runs 2026-11-23/24 (runs 44-49): run 49 at 89a3363, 3 would-file and 2 would-update, both tasks or the MIR bug and its edits shown (design journal #28)

**Risky**: yes (`update-other`: the first write to a bug pmtriage did not
file; multi-task bugs).

**Tickets**: 01 (new MIR requirement; existing MIR bug), 05
(`update-other`), 04 (dedupe on the dependency).

**What it builds**:

- The rule: the excuses say a binary of this package in main depends on a
  package in universe. One proposal per dependency, not per (binary,
  dependency) pair.
- The search for an open MIR bug on the dependency (a closed one does not
  count).
- No existing bug → `file`: one bug affecting both packages; the task on
  the package-to-MIR set to Incomplete; the task on the blocked package
  assigned to its owning team (or the team subscribed); `ubuntu-mir`
  subscribed; tags `<series> update-excuse mir-requirement`; the body
  lists the excuse lines, one per (binary in main, universe binary) with
  its architectures (amended 2026-11-24, run 44), and the ways out.
- Existing open bug → `update-other`: add a task for the blocked package,
  add the `update-excuse` and series tags, add a one-line comment. With
  its own proposal class, intent row, mode and cap.
- Writer steps: add a task, set a task status, comment on and tag a
  foreign bug; never a close under `update-other`.

**Existing modules**:

- Copy and change: `facts._component_mismatches`.
- Reference: `skills/report-mir/SKILL.md` "Action template".

**Done when**:

```
workshop run dev pmtriage run --dry-run
```

lists `mir-requirement` matches, each as either a would-file with both
tasks shown, or a would-update naming the existing MIR bug and the three
edits.

**Tests**: two binaries needing one universe package give one proposal;
a closed MIR bug does not count; a failed MIR search is `lookup-failed`;
the intent row brackets each `update-other` step; a crash between steps
is finished by recovery without repeating a step (no duplicate comment);
`update-other` in `dry-run` while `file` is promoted, and the reverse.

**Decided at the start of the slice** (2026-11-23, Sebastien; ticket
01's comments of that date, after a Kimi and Gemini review of the test
plan):

- One proposal per dependency *source* (the excuse names a universe
  binary, resolved to its source); only "in main … in universe" lines,
  architectures kept.
- An existing MIR bug: open, on the dependency's source, title starting
  `[MIR]`. Several: an open task on the blocked package is `covered`,
  else a closed one `task-closed` (lowest number first), else one match
  gets `update-other`, else report-only `several-mir-bugs`. Every read
  failing is `lookup-failed`.
- Report-only until later: `source-in-main` (backlog: promotion
  request), `several-dependency-sources` and `own-mir-bug` (slice 13a).
- The bug is created on the blocked package (pmtriage's own task, the
  own-bug key's), the dependency's task added as a follow-up,
  Incomplete and unassigned. Title `[MIR] <dep-source>`.
- The blocked package's task, on both paths: its one team assigned
  (subscribed if refused); several teams subscribed; none, nobody; a
  failed mapping read is `lookup-failed`. The case gets the mapping.
- `update-other` adds only what is missing (task, `<series>` and
  `update-excuse`, never the case tag, then the comment last). The
  writer re-checks the bug's state before writing and recovery before
  each step (ticket 03), so a step applied but not recorded is never
  repeated. It refuses a bug in `known_bugs()`; a pending intent on
  (bug, blocked package) holds a second one. `check_mode` lets an
  automatic `update-other` row run; the run's write count includes it.
- A new filing goes through ticket 04's coverage on the blocked package
  (keywords `MIR`); the update path does not. The blockage start is read
  on both, for the summary's new / still pending.
- Interactive: the two-task filing and `update-other` are shown in full
  and answered y/n with annotations; recovery of either asks too.
- Store-backed dedupe: an open own bug or pending intent of this case
  on the same dependency source gives `own-mir-bug`, in the same run
  too.

**Test seams**: `facts.from_excuse`; `cases.mir_requirement.evaluate`;
`LaunchpadReader` (component and binary-to-source reads);
`Writer.file_bug` (two tasks), `Writer.update_other`,
`Writer.recover` with `FakeWriteLaunchpad` (per-task state,
`fail_after` on every step); `run_pipeline` with `summary`, and the CLI
for unattended mode combinations.

---

### Slice 13a: shared bugs, `update-own`, and several proposals per package

Status: done, d8e36bb..64029a4 (plan split c916e13), review fixes 45f2b17..b73308c; tests and `check` green. Live dry run 51 (2026-11-25, excuses of 2026-11-24): `mir-requirement` 9 matched; python3-defaults is a would-update joining mod-wsgi's would-file for python3.15 (run 49, before the slice, gave it report-only `own-mir-bug`). No package in those excuses needed MIRs for two sources, so that half rests on the tests

Split from the first slice 13a on 2026-11-25 (Sebastien), after a Kimi
and Gemini review of its test seams: the groundwork allowlist needed
builds on, proved first on new MIR requirement. Slice 13b is the case
itself.

**Risky**: yes (a store migration of the own-bug record; a new write
kind's writer; the pipeline's one-result-per-case assumption).

**Tickets**: 04 (own-bug key, amendment of 2026-11-23), 05
(`update-own`), 01 (new MIR requirement, comments of 2026-11-23/24), 13
(amendment points 9 and 10).

**What it builds**:

- Every case's `evaluate` returns a non-empty list of `RuleResult`, in a
  fixed order, one per subject decided on its own; a case with nothing
  returns one not-matched result, so every package and case still gets
  a row (03). Each result goes through precheck, dedupe, the writer and
  its record before the next. Done first, as its own green commit, while
  every case returns one result.
- Store migration: the own-bug key is one non-null text per shape, so
  that the unique index on open own bugs holds (SQLite lets NULLs
  through a unique index): *package* (source, case, blockage start),
  *shared* (case, dependency source, and the architecture for allowlist
  needed), *declined* (blocked package, dependency source, architecture;
  used from slice 13b). The own bug records its candidate set; tasks,
  task. Existing rows are migrated and read back through the store API.
  *Moved at the review (2026-11-25)*: the *declined* shape and the
  candidate set go to slice 13b, the first to use them (the key is JSON
  text, so the shape needs no schema change); close targets come with
  closing (slice 17). Human closes are per task from the per-task
  read-back.
- Identity per result: intent and own-bug keys, the case evaluation's
  "still pending" (`seen_before`, today joined on the blockage start) and
  "is it already reported" tell two results of one package apart
  (pmtriage's own MIR bug for one dependency does not cover another).
  *Limit, found at the review*: a human MIR bug for another dependency,
  with a task on the package, is still a coverage candidate and gives
  `unsure` (nothing written, listed for a person). `covers` would need
  the case tag on a bug not on record, outside the supported state
  (tags are Launchpad's: a person can add one). Slice 13b gives
  coverage a subject.
- `update-own`'s base writer (moved from slice 18): add a task on an own
  bug, its assignee or subscriptions, and a one-line comment, bracketed
  by an intent row with a step per write, finished by recovery without
  repeating a step; refused on a bug not in the record; `check_mode`
  lets an automatic `update-own` row run. Slice 18 keeps the
  material-change comment.
- Read-back per task (`own_bugs.observe`): a person closing one blocked
  package's task is told from a close of the shared task. Replaces the
  interim `own-mir-bug-closed`.
- Recovery adopts a bug by searching the proposal's target, which may
  not be the key's source.
- New MIR requirement adopts both: a package needing MIRs for several
  sources gets one proposal per source (report-only
  `several-dependency-sources` goes); a blocked package whose dependency
  has pmtriage's own open MIR bug joins it by `update-own` (report-only
  `own-mir-bug` goes), also on a filing pending or proposed in the same
  run. Partial evidence still never writes: an unconfirmed dependency
  beside a confirmed one keeps the whole package `not-confirmed`.
- Policy row: `update-own` on `mir-requirement`, dry-run.

**Existing modules**: slice 13's multi-task and `update-other` writer
steps; `own_bugs.py`; `store.py`.

**Done when**:

```
workshop run dev pmtriage run --dry-run
```

lists `mir-requirement` matches with a package needing MIRs for two
sources as two proposals, if the excuses hold one, and a second blocked
package on one dependency as a would-update-own of the first one's
would-file; `workshop run dev check` is green.

**Tests**: an unmatched case still records one row; one package needing
two MIRs files two real bugs (unattended), the second not held by the
first's key; pmtriage's own MIR bug for A does not cover B; run 1 proposing A, run 2
A and B: A still pending, B new; two results of one package each get
their own cap count, interactive answer and annotation; an unconfirmed
dependency beside a confirmed one files nothing; migration: rows of
each slice-5-to-13 shape read back through the store; the unique index
refuses a second open own bug for each key shape; a second blocked
package joins the own MIR bug by `update-own` (task, comment), and in a
dry run joins the first's would-file; `update-own` refused on a bug not
in the record; the intent row brackets each `update-own` step and a
crash between steps is finished by recovery without a duplicate
comment; a person closing the first blocked package's task does not
hold the next package, a closed MIR task does; recovery adopts a bug
created on a target other than the key's source; `update-own` in
`dry-run` while `file` is promoted, and an automatic `update-own` row
accepted by `check_mode`.

**Test seams**: `Store` (opened through its migrations);
`cases.mir_requirement.evaluate`; `Writer.file_bug`,
`Writer.update_own`, `Writer.recover` with `FakeWriteLaunchpad`;
`own_bugs.observe`; `run_pipeline` with `summary`, and the CLI for
unattended mode combinations.

---

### Slice 13b: allowlist needed

Status: done, 81f3f5e..289b61f; tests and `check` green. Live dry run 52 (40f1864, excuses of 2026-11-24): sqlite3 would-file on tcl9.1 joined by expect, harfbuzz two (glew, glfw3), libplacebo (rust-dolby-vision, closure 236); it missed mypy, fixed in 289b61f and shown by partial run 53 (python-ast-serialize, closure 691); jpeg-xl now builds on i386. Full run 55 at 289b61f (excuses of 2026-11-25): 6 matched, the five would-files of runs 52 and 53 plus expect's would-update; uharfbuzz waits on harfbuzz in -proposed, so it is not this case; design journal #29. Review (two models) fixes: 0d23dff..ed20760; partial run 56 at ed20760: the same six, mypy's closure 709 now that a same-source binary's dependencies are read. Second review fixes: e90c2cc..1bbed88 (old-tree tests restored after a stray `ruff format`; coverage heuristic alpha-6); partial run 57 at 1bbed88: the same six. Third review fixes: e0171d3..ddab6da (pmtriage's record decides before the search; outer alternatives kept through a wait); no run after them. Review of the decline and alternatives logic stopped there by decision; K2 (two versions of one source), K3, K4 left as they are. Fourth review: two regressions of the third round fixed (a task a person added to a declined own bug; the chosen version kept), glossary's own-bug key shapes; review of the slice closed. **After slice 13a.**

**Risky**: yes (multi-task bugs keyed on the dependency; a choice among
candidate sources; the closure computation). Ticket 13's
amendment of 2026-11-23 holds corrections this list must follow.

**Tickets**: 13 (the whole case), 04 (dedupe, closing), 05 (`update-own`,
`update-other`). After slice 13a, whose own-bug model, `update-own`
writer and several results per package it uses.

**What it builds**:

- Config: the list of partial architectures (`i386`).
- Facts: the release pocket's `Sources` indexes; build records of a
  dependency's source on the partial architecture.
- The rule (ticket 13's five tests) and its report-only reasons: failed
  build of the dependency, `Architecture:` excludes the architecture,
  blocked package not built there before, no usable candidate.
- Choice among candidate sources by smallest closure, then first listed.
- The closure: runtime Depends and build-dependencies, recursively,
  resolved against the partial architecture's indexes; capped at 50 names
  in the body.
- The bug: tasks on the dependency and the blocked package; title
  `<dep-source> is not built on <arch>, needed by <blocked>`; both
  remedies; tags `<series> update-excuse allowlist-needed`; ~ubuntu-archive
  and the uploader subscribed, nothing assigned.
- Dedupe: own bug per (dependency source, architecture), recording the
  candidate set; a later blocked package joins (`update-own`); the
  dependency source's open bugs go through coverage (`update-other`); after
  a Won't Fix, a new bug `<blocked> should stop using <dep-source> on
  <arch>` on the blocked package only.
- Several proposals per package evaluation (harfbuzz: glew and glfw3),
  on slice 13a's list of results.
- The own bug on slice 13a's *shared* key (case, dependency source,
  architecture) with its candidate set, joined by slice 13a's
  `update-own`; the *declined* key after a Won't Fix. A covering bug on
  the dependency's source leads to `update-other`, not to `covered`.
- Missing from Ubuntu returns not-matched for what this case handles.
- Ticket 13's decisions 11-14: a `declined` coverage outcome and Won't
  Fix bugs searched on the dependency's source; "dependency building" and
  "built, not yet published" recognised states; a dependency wait
  followed to the first source with no build record; test 5 as "on *P*";
  the coverage rule for dependency-source candidates.
- Policy row: all of proposed, no wait, dry-run.
- Replaces slice 12's interim "dependency not built on `<arch>`" reason
  with these outcomes. Closing rules go to slice 17.

**Existing modules**: slice 12's "is it in Ubuntu" lookup; slice 13's
multi-task writer steps; slice 13a's own-bug model and `update-own`;
`tags.py` (new case tag).

**Done when**:

```
workshop run dev pmtriage run --dry-run
```

lists `allowlist-needed` would-files for `sqlite3` and `expect` as one
proposal on `tcl9.1` (or the source providing `tcl9.1-dev`), `jpeg-xl`,
`harfbuzz`, `libplacebo` and `mypy` (on `python-ast-serialize`, design
journal #27), each with its closure count, and the report-only reasons
above for the rest.

**Tests**: two blocked packages on one dependency give one bug and an
`update-own`; a dependency with a failed i386 build is report-only; an
`Architecture: amd64 arm64` dependency is report-only; a blocked package
with no i386 binaries in release is report-only; alternatives pick the
smallest closure and the first on a tie, on the closure before the cut
at 50; a match whose candidates include an open own bug's target joins
it even if another candidate now has the smaller closure, and one whose
candidates only overlap that bug's (not its target) does not join;
a Won't Fix dependency task gives the "should stop using" bug;
a closure above 50 is cut with a note; a full architecture is never
matched; a match joins an own bug only when that bug's target is among
its candidates; an `Architecture: all` binary alone does not pass test 5;
a `Package-List` entry restricting the needed binary to amd64 is
report-only; the closure ignores `Build-Depends-Indep`, `[!i386]` clauses
and `<nocheck>` clauses; a Won't Fix dependency task is `declined`, never
`covers`; a dependency building on i386 is recognised, nothing filed; a
dependency in dependency wait is followed to the source with no build
record; a new package with an i386 build record passes test 5; an
unrelated open bug on the dependency's source does not cover, one titled
"Please add X to the i386 allowlist" covers.

Added 2026-11-25 from the review of slice 13a: bug coverage gets the
result's subject (a MIR's or allowlist bug's dependency source). A
candidate gets `does-not-cover` only when its subject is positively
identified and different; an unknown or ambiguous one (a `[MIR]` title
not parsed, say) stays `unsure`, since a wrong `does-not-cover` files a
duplicate. Whether the subject comes from the title, the tasks or both
is decided in the slice. Test: a package with a human MIR bug for A
(with a task on the package) and a new requirement for B: B is not held
back by A's bug.

Added 2026-11-25 from the Kimi and Gemini review of the seams: the
closure takes the amd64 `Packages` index explicitly, keeps
`Build-Depends-Arch` and `<!nocheck>`, drops `<cross>` and `<stage1>`,
honours a positive `[i386]` restriction, reads Pre-Depends, ends on a
dependency cycle, and skips an `A | B` clause already met on i386; tests
3 and 4 read the newest version meeting the relation, from either
pocket; the relation is met on a series architecture not yet loaded;
missing from Ubuntu returns not-matched for a need mixing an
allowlist-needed relation with relations met in release or -proposed,
and keeps its full-architecture report-only outcome; the search on the
dependency's source returns Won't Fix bugs, and a failed one is
`lookup-failed`; a blocked package already holding a task on a declined
bug gets nothing new, nothing is posted on it, and a declined own bug
stops absorbing packages; the proposal shows both remedies, the other
candidates with their closure counts, no assignee, and the uploader
subscribed (author and sponsor if sponsored, nobody for a sync).

**Test seams** (agreed 2026-11-25): `cases.allowlist_needed.evaluate`
with `FakeReader` and `FakeArchive`; the closure, a function over the
release indexes in `archive`; `missing_from_ubuntu.evaluate`;
`bug_coverage.heuristic` with a subject; `Store`; `run_pipeline` with
`summary` and `FakeWriteLaunchpad`; `Archive` with a fake `urlopen` for
the release `Sources`.

**To ask at the start of the slice**: whether "declined" (decision 11)
needs the bug to pass decision 14's coverage rule too, so that an
unrelated bug whose dependency task is Won't Fix does not count
(Gemini's finding; recommended: yes). *Answered 2026-11-25 (Sebastien):
yes, recorded on ticket 13.*

---

### Slice 14: the remaining recognised and report-only states

Status: done, 3a1c7ba..916958b; tests and `check` green. Full dry run 58 at 916958b (excuses of 2026-11-26): 2,594 sources, case outcomes 259, recognised 1,202, report-only 1,128 (autopkgtest regression 789, build-dependencies not installable 218, Debian removal 110), nothing matched 5; 68 min, no failed lookup. Backlog "dependency wait listed twice" landed in 916958b. Review (Gemini, Kimi) fixes: 4234835; second review fixes: 8e7a930; third review fixes: 6d8a3a8; review of the slice closed there by decision (Kimi 1a, a would-file beside a dependency not built stays a case outcome; Kimi 4, partial Debian failures through a crash, left to the backlog's unfinished-run item); run 58 re-rendered after them (no new run): nothing matched 2 (dxvk, baloo-widgets5), report-only 1,131. **After slice 13b.**

**Risky**: no.

**Tickets**: 01 ("Recognised, nothing to file" and "Report-only" lists),
06 (`reduce.py`, `debian.py`).

**What it builds**:

- Report-only: Debian removed the package; autopkgtest regressions (the
  reason only, no log fetching); anything unrecognised.
- Nothing to file: blocked by a release-team hint or freeze (`block`).
- The two rules `reduce.py` encodes: never show a package as covered
  while another of its reasons is unaddressed; a Debian removal sets the
  other proposals aside (report-only in the alpha).
- The summary's final shape for the alpha: per case its outcomes; the
  recognised groups; report-only with reasons; and "blocked, nothing
  matched", which is the third bucket `review` samples from (10).

**Existing modules**:

- Copy and change: `debian.py` (keep; typed result; query it only for
  packages that are blocked for another reason, 06), `reduce.py`
  (`summarise` and `apply_removal_precedence`, re-keyed from skill names
  to cases), `prep.add_debian_facts`, `facts.py` `hints` handling (new).
- Copy the tests: `tests/test_debian.py`, `tests/test_reduce.py`, with
  `tests/fixtures/debian/`.
- Not carried over: `findings.py`, `atp_fetch.py` (autopkgtest is the
  next round).

**Done when**:

```
workshop run dev pmtriage run --dry-run
workshop run dev pmtriage summary
```

Every source in the excuses falls in exactly one of: one or more case
outcomes, a recognised nothing-to-file group, report-only with a reason,
or "blocked, nothing matched". The summary prints the four totals and
they add up to the number of sources.

**Tests**: the partition is total and exclusive on the full excuses
fixture; removal precedence; `block` hints; a madison failure is
`unknown`, never "removed".

---

### Slice 15: `pmtriage review`

Status: done, e6eb3ce..5a3d6b1; tests and `check` green. Done-when checked on a copy of the real store (run 58): `review --count 2` offered two per bucket, answers were written as annotations, a second review did not offer the answered items; about 30 s to sample, most of it placing 2,594 sources. Review (Kimi, Gemini) fixes: be1c32e; second review: no findings from Kimi, Gemini's five minor ones fixed in the next commit; review of the slice closed there (MissedBlockage stays in `partition.py`, `Item` and the two judgement flows stay as they are).

**Risky**: no (it never writes to Launchpad; annotations are append-only).

**Tickets**: 10 (offline review, sampling, recording), 03 (annotations).

**What it builds**:

- Three buckets: `covered` case evaluations, failure-extraction answers,
  blocked packages with nothing matched. About 5 each by default;
  `--bucket`, `--count`. Inputs whose hash already has an annotation are
  not offered again.
- A terminal prompt, one item at a time with its evidence: `y`, `n` with
  the what-was-wrong flow of slice 7, `s`kip, `q`uit, `v` (the whole
  failing stage in `$PAGER`).
- Correct answers: an excerpt as a line range of the shown log, stored
  verbatim from it; a covering bug as a number or none; for a missed
  blockage, which case should have matched.
- It ends by listing the unreported blockages it just recorded.

**Existing modules**: none. `corpus.py`'s `verdict.yaml` idea (what the
code decided versus what a human says) is what the annotation table now
holds.

**Done when**:

```
workshop shell dev
./pmtriage review --count 2
```

offers up to two items per bucket from the latest run; answering writes
annotations (visible in `pmtriage report accuracy` after slice 16, or
with `sqlite3`); running it again does not offer the same items.

**Tests**, with scripted input: sampling per bucket; already-annotated
inputs skipped; a line range outside the log is refused at once; each
answer is written immediately (quitting half way keeps the earlier ones);
no Launchpad client is ever built; a correction is a new row.

---

### Slice 16: `pmtriage report`, and removing the old tree

Status: done, cb7984a..04e4ef8; tests and `check` green (1,163 tests, none old). Done-when checked on the real store (run 58): `report accuracy` shows bug-coverage `alpha-4` to `alpha-6` and failure-extraction `alpha-1` (859 inputs, 14 annotated, right 10, wrong 4, unsure 121); `report promotion` shows leftover-binary `file` with interactive run 26 (y 4, n 0, written 4), the only interactive run that decided a leftover-binary write (runs 24, 25, 27 and 28 have covered or not-confirmed outcomes only); about 1 s each. `git grep pmtriage_lib` finds only this plan and the tickets, which record history.

Decided with Sebastien during the slice: accuracy counts distinct inputs per (point, answerer kind, version), not answer rows (5,015 rows for 859 inputs over 58 runs); an unsure answer is never right or wrong, a reviewed one is *rightly unsure* or *missed*; `--runs N` is the last N runs that decided a write for that case and write kind, not the last N runs; interactive y/n are counted from outcomes (written or `write-failed`, `declined`), not annotation rows; the wrong list takes wrongs on write decisions and their answers only; all of `corpus/` deleted, not only `expected.yaml`. Promotion is per case, not per policy row: the two dropped-architecture rows share one group, since the stored record does not keep the row. Review (Kimi, Gemini) fixes: the would-write look-back also matches the write kind (shared by the summary), the wrong list shows the subject, y/n come from a new `case_evaluation.answered` column (migration 0017, old interactive runs backfilled from their outcomes) so a `y` counts whatever then happened to the write, `open_read_only` tidied; a crash leaving no case evaluation went to the backlog; corrected wrong annotations, the accuracy counts' dict, and the plan's `git grep` wording left as they are. Second review (Kimi): no findings; the prompt answer named `model.Answer`; the key fields travelling together and the store's positional row reads left as they are. Slice closed.

**Risky**: no.

**Tickets**: 10 (accuracy figure, promotion report), 05 (promotion), 06
(what is dropped).

**What it builds**:

- `pmtriage report accuracy`: per interpretation point and answerer
  version, raw counts of right, wrong, unsure, and annotated out of total;
  the latest annotation per answer wins; no percentages.
- `pmtriage report promotion`: per (case, write kind), one line per run
  over the last 10 (`--runs N`): date, pipeline commit, interactive or
  unattended, y/n counts, cap-exceeded, stopped, would-file new and
  pending; then the last 5 `wrong` annotations with key and reason.
  Read-only; works during a run.
- Cleanup: delete `scripts/`, `skills/`, the old tests and
  `tests/fixtures/` files nothing new uses, `corpus/` goldens
  (`expected.yaml`) and `corpus.py`; move `tests/next/` to `tests/`;
  update `Makefile` and `.workshop/dev.yaml` comments; delete the old-tree
  paragraph at the end of `README.md` and the "Old tree" section of
  `AGENTS.md`. The rest of the docs were replaced by the ticket
  [Replace the docs](issues/12-replace-the-docs-for-the-new-system.md).

**Existing modules**:

- Reference: `metrics.py`'s report code and `tests/test_metrics_report.py`
  for layout ideas only.
- Deleted here: everything the audit marks drop, and the originals of
  everything copied.

**Done when**:

```
workshop run dev pmtriage report accuracy
workshop run dev pmtriage report promotion
workshop run dev check
```

The first shows the bug-coverage and failure-extraction heuristics with
their counts; the second shows the leftover-binary `file` rows of the
interactive runs from slice 7 onward. `check` is green with no old test
left, and `git grep pmtriage_lib` finds nothing.

**Tests**: counts over a fixture store (latest annotation wins; unsure
apart; a new answerer version starts its own row); promotion lines for
interactive and unattended runs; both views open the store read-only.

---

### Slice 17: closing its own bugs

Status: done, 7eb55ed..2d8d400; tests and `check` green (1,264 tests). Done-when checked on the real store (run 64, dry run, 24 min): 17 own bugs, 24 tasks; 2 `would close (dry-run) Fix Released` with the migration comment (ifcopenshell, secsipidx, migrated 2026-11-20 and still open), 15 `still holds`, none condition gone; 5 tasks closed by a person left alone, the 2 MIR tasks never checked (journal #33). Sebastien's first real close is an interactive run. Choices left open by the tickets are in [Choices this plan makes](#choices-this-plan-makes) (moved there from ticket 04 after Gemini's review). Also: dry-run `close` rows for every case in `policy.toml`; `Writer.check_mode` removed (every write kind is built); closes not yet in the promotion report (backlog). Review (Kimi, Gemini) fixes: close recovery and the write re-read the bug and stop on a reopen, a changed task or a removed case tag; a failed status write is `write-failed`, not a close; a closed bug holds only its package's same blockage, never a shared key, and a reopen clears its close; only a written close counts towards the dependency's "no longer needed", whose evidence needs a needed binary built and a build never made; FTBFS takes the latest stored failing set and a lookup failure as one; MIR's `source-in-main` is no evidence; Pending release publications are no migration; deletion of a superseding upload ends the blockage; mixed dropped-architecture bugs close under the narrowed row; bugs filed in the run are not checked; close lookups counted on the run; the `n` reason kept (migration 0019). Second review (Kimi, Gemini) fixes: a closed task on a first attempt is a person's whatever its status; recovery keeps pmtriage's close once its status was set and reads the bug once; a reopen is retried while another bug holds the key; a closed bug holds its packages' same blockage, shared key or not; allowlist dependency evidence from the partial architecture's index, every build record read for "never built"; FTBFS's stored set within the blockage; MIR maps the excuse's remaining lines to sources; the deleted bug's back-reference names no version; an archive-index failure counted once; tidy-ups (no review names in code, the stored condition passed in, `variant()` shared, `case_tag` typed). Third review (Gemini, Kimi): the move confirmed behaviour-neutral; the stored condition matched on the subject too; the build need judged on the newest series' record; every closed bug for a shared key checked before joining or filing; the dependency's Fix Released needs its own binary; shared helpers (`met`, `built_on`, `binary_sources`) and two stray comments. Decided with Sebastien: blocked allowlist tasks close on build or archive records (never the excuses); dropped architecture reads the release pocket only (backlog: one request with its -proposed leftover); each case's fix evidence moves to its case module.

**Risky**: yes.

**Tickets**: 04 (closing, deleted from -proposed, human reopen, no wait),
05 (`close` write kind), 03 (own-bug record).

**What it builds**:

- Fix evidence per case, from publication records and never from the
  package leaving the excuses: FTBFS (a version at least the filed one
  built on every architecture failing in the latest run), dropped
  architecture, leftover binary, missing from Ubuntu, MIR; and migration
  past the filed version for all.
- `close`: Fix Released with a comment naming the clearing fact and
  links; Invalid with the deletion record when the filed version is
  Deleted from -proposed and nothing newer is there. Only the task
  pmtriage filed for is changed. Intent row; recovery re-checks the bug's
  state.
- Allowlist needed (ticket 13), per task: a blocked package's task on
  its blockage clearing; the dependency's task Fix Released on a
  successful build on the partial architecture, Invalid with a "no longer
  needed" comment once every blocked task is closed and it was never
  built; a human Won't Fix on the dependency task is left alone.
- `human reopened`: an open bug pmtriage closed is never closed again;
  the summary notes fix evidence.
- Condition gone without evidence: the bug stays open, listed in the
  summary. A later failing upload after a deletion is a new blockage: a
  new bug referencing the old one.

**Existing modules**: none.

**Done when**: tests green, then

```
workshop run dev pmtriage run --dry-run
```

lists, for each open own bug, either "would close" with status and the
evidence comment, "still holds", or "condition gone, no evidence".
Sebastien's first real close is an interactive run.

**Tests**: each case's evidence and its near-misses (still building,
superseded by a newer upload, lookup failure); multi-task bug; closing a
bug not in `own_bug` is refused; human reopen is sticky; a crash between
the status change and the comment is finished once.

---

### Slice 18: update comments

Status: done, 71121c1..07d0b5f; tests and `check` green (1,291 tests; 1,299 after the review fixes). The "would comment" path is shown by the tests only (decided with Sebastien, 2026-12-01): run 69 (dry run, 39 min) found no own bug whose condition changed, so no "would comment" line (journal #34); MIR bugs come back `covered (mir-bug)` with no condition and never get a comment. Choices in [Choices this plan makes](#choices-this-plan-makes). Review (Kimi, Gemini) fixes: a failed comment is `write-failed`, its intent pending, never a comment; a failed build read is `lookup-failed`, not finished builds, and counted once on the run (second review); pending builds judged on the newest series' record; only a written close or a dry run's would-close skips the comment; this run's condition taken only in the task's blockage; the policy row from this run's condition; `new_version` on `Condition`, so the comparison is typed. Backlog: a skip with no row (no `file` kind), the declined-key bugs beside MIR's; 18a's promotion item takes the update comments. Backlog "MIR bugs never get an update comment" landed in 063c5f3: a `covered (mir-bug)` result carries its condition, and on pmtriage's own bug the blockage start is read, so a new version or architecture set is commented; review (Kimi, Gemini) fixes: the own MIR bug named before another covering one, its record deciding when another bug has the package's closed task, no "candidate bugs: none" under a covered result; allowlist needed's `covered` comes back only on a request not in the record and its `declined` posts nothing by decision 11, so neither needs it. Backlog "an update comment skipped with no row" landed in 521deb9: a result the precheck held, whose package's task on an own bug for the case is one the update comment looks at, reads its blockage start and the record (no search), unless `update-own` is out of scope or not configured; the record names the own bug, else the precheck's outcome stands. So a row with no `file` comments, and a failed team mapping gives a `lookup-failed` comment row. Review (Kimi, Gemini) fixes: no coverage search, so a later blockage or a task pmtriage closed keeps its policy outcome; a join with a failed mapping held as before; one store query, after the `update-own` scope check. Second review (Kimi, Gemini) fixes: a failed blockage-start read kept on the case row and counted; the failed team mapping counted once, not again by the comment; only an own-bug or human-closed hold names the bug (a join, a reopen or a task pmtriage closed keeps the policy outcome, never a write from this path). **After slice 17.**

**Risky**: yes.

**Tickets**: 04 (update comments), 05 (`update-own`). The base
`update-own` writer comes from slice 13a.

**What it builds**:

- A material change on an own bug (a new version in the same blockage; a
  changed failing architecture set) adds a comment on the first run that
  sees it, with no wait (decision 9); never a description edit. Only
  finished builds count: pending, queued or retrying builds are not a
  change. `last condition commented` on the own-bug row stops repeats.
- Also on bugs a human closed, without changing their status, and flagged
  in the summary ("human said fixed, still failing"). Never on bugs whose
  case tag was removed.

**Existing modules**: none.

**Done when**: tests green, then `workshop run dev pmtriage run --dry-run`
lists "would comment" entries with the comment text for own bugs whose
condition changed.

**Tests**: no comment for an unchanged condition; one comment per change;
no wait (a change seen on a version just past its filing wait, or long
past it, comments on the same run); a new upload with builds still
pending comments nothing until they finish; a retry in progress is not a
change; human-closed bug gets the comment and keeps its status;
`management ended` gets nothing; `update-own` on a bug not in `own_bug`
is refused.

---

### Slice 18a: writer and report follow-ups

Status: done, ffd26ba..b8e7f0a; tests and `check` green (1,316 tests). `pmtriage report promotion` shows run 68's `leftover-binary close` line (y 2, n 0, closed 2). Run 70 (dry run, 30 min, 1,565 packages) has no "Update comments" section: no own bug's condition changed, as in run 69, and no later blockage reopened a task; both are shown by the tests only. Backlog items landed: the failed write connection, closes and update comments in the promotion report, the reopen on a later blockage. Review (Gemini, Kimi) fixes, b67d06a (1,327 tests): pmtriage's closes kept as history when a task is reopened (migration 0021), so earlier summaries do not change; a task reopened this run is open for its close check (no dependency closed "no longer needed" beside it); recovery finishes a fully made reopen on record and stops at a person's close after it; a pending reopen is no person's reopen; the sticky person's reopen flag kept; the last commented condition only once the comment is posted; pmtriage's own MIR bug chosen among several; the promotion report's tie order. Second review (Kimi, Gemini) fixes, 0412416 (1,331 tests): a reopen counts as open for the close check from this run's recorded reopen steps, a person's earlier close or a pending reopen included; recovery stopping early records a reopen or a comment Launchpad took before a crash; the fake's `hold` sets a status as Launchpad holds it, so the reopen tests make a real status write. Third review (Kimi) fixes, c62e5b6 (1,334 tests): a pending reopen is not closed on its earlier blockage's evidence; a person's close after an unrecorded reopen stops recovery, by Launchpad's close date; recovery stays blocked when it cannot read what Launchpad took. Fourth review (Gemini, Kimi) fix, 1817811 (1,337 tests): a pending reopen counts in the close check whatever its run and whether its status step was recorded. Not fixed: migration 0021 rebuilds no history for a reopen made before it, since none was ever made (the store has no reopen step; runs 69 and 70, the only ones since, are dry runs). Kept: a server error a read would retry (429, 500, 504) fails only that write. Choices in [Choices this plan makes](#choices-this-plan-makes). **After slice 18.**

**Risky**: no.

**Tickets**: 05 (writer, promotion report), 04 (own bugs), 10 (promotion
report). Each item's full text is in the [Backlog](#backlog); remove it
there when it lands, naming the commit here.

**What it builds** (three backlog items, gathered here so they have a
place in the order):

- **A failed write connection stops the whole run**: retry connecting as
  a read; if it still fails, that write is `lookup-failed`
  (`write-target`), the `y` stays recorded, and the run goes on. Missing
  or invalid credentials, or a refused token, still stop it.
- **Closes and update comments in the promotion report**: `pmtriage
  report promotion` reads `close_evaluation` and `comment_evaluation`
  too: per case, one line per run that decided a close or an update
  comment (y/n, closed or commented, would-close or would-comment new and
  still pending, cap-exceeded, stopped, write-failed), and the `n`
  reasons (`note`).
- **A later blockage on an open shared bug reopens its task**: by
  `update-own`, status back to New, a comment naming the new upload, the
  task's blockage start updated on record; the hold in slice 17's choice
  is lifted for it.

**Existing modules**: `writer.py`, `report.py`, `store.py`; the
`update-own` writer of slice 13a as slice 18 leaves it.

**Done when**: tests green, then

```
workshop run dev pmtriage report promotion
```

shows the `close` lines of run 68 (y 2, closed 2) for leftover binary.

On the run before it (`pmtriage run --dry-run`), check the summary's
"Update comments" section: slice 18's "would comment" lines were shown
by its tests only, run 69 having no own bug whose condition changed
(journal #34).

**Tests**: a connection reset mid-run makes that write `lookup-failed`
and the run finishes; a refused token still stops it; close and
update-comment lines in the promotion report (interactive and dry-run
runs, `n` reasons); a later
blockage reopening its task on an open shared bug, once, never on a bug
whose case tag was removed.

---

## Choices this plan makes

Things the tickets leave open that the plan had to fix to be buildable.
None was asked as a question; object to any of them and the plan changes.

| Choice | Where | Why |
|---|---|---|
| The unattended flag is `--unattended` | 4, 7 | 05 only says "an explicit flag"; frontdesk uses `--yes`, which reads as answering prompts |
| State directory `~/.cache/pmtriage/state` by default, `--state-dir` and `$PMTRIAGE_STATE_DIR` to change it | 1 | the only directory Workshop keeps across a refresh; Deployment chooses the real one |
| Lock is `fcntl.flock` on a file in the state directory | 2 | 03 leaves the mechanism to Deployment; the alpha needs one |
| `pmtriage summary` prints the run summary as plain text from the store | 1– | the format is in the map's fog (Clients); this is the minimum the tickets' "listed in the run summary" needs |
| `--excuses FILE` and `--package NAME` | 1, 8 | development aids; a `--package` run is recorded as partial |
| Outcome reasons: would-file `dry-run` / `cap-exceeded` / `stopped` / `declined`; report-only `no-policy-row` / `out-of-scope` / `waiting` / `human-closed` / `intent-pending` / `unsure-coverage` / `builder-failure` (slice 11) / `write-failed` (the create failed: whether the bug exists is unknown, the intent stays pending); filed `follow-up-failed` (a subscription or the task read failed, intent pending with its bug number); covered `own-bug`; lookup-failed `write-target` (the target read before the intent) | 3–7 | 03 fixes the outcomes, 05 names two reasons; the rest follow the same pattern |
| A build that failed at `install-deps` is not an FTBFS match and is listed in the summary as "build-dependencies not installable"; missing from Ubuntu reads only excuse lines and dependency-wait text | 10, 12 | finding the culprit in the log is in the map's fog |
| Old matcher labels: `unmet-build-dependency` is dropped (`Fail-Stage` covers it); `missing-library-or-header` becomes `compiler-error` | 11 | neither is in 02's label list |
| Tags are passed to bug creation in one call where Launchpad allows it, so fewer follow-up writes can fail | 5 | fewer partial states; 03's intent row still records each step |
| Production Launchpad only; target URLs built from the client's service root | 5 | 06 found a second, hard-coded production base; Sebastien needs no test instance (2026-11-12). Built with no URL at all: the target is `distributions["ubuntu"].getSourcePackage(name=…)` on the authenticated client |
| `--unattended` with an `automatic` row was refused by the CLI after slice 5; slice 6 lifts it for `file` rows only, and an `automatic` `close`, `update-own` or `update-other` row still stops the run ("not built yet") until its writer exists; slice 13 lifts it for `update-other`; slice 17 removes the check (`Writer.check_mode`), every write kind having its writer and recovery | 5, 6, 13 | without recovery (slice 6), a crash between the create and the commit of its bug number could file twice; the other kinds have neither writer nor recovery yet |
| A bug pmtriage closed on every task holds the same blockage of a package with a task on it (report-only, `own-bug-closed`, or `human-closed` if a person closed that task): that blockage files nothing new. Another package, or a later blockage start, is free, shared key or not, with one exception: a later blockage of a package whose task is on a still-open shared bug is not filed (one open bug per key, and Launchpad allows one task per package): update-own reopens that task (slice 18a); every closed bug for the key is looked at, before joining an open one; a person's reopen clears the bug's close, retried on each read-back while another own bug holds the key, so it is the key's open own bug again | 17 (review) | 04 says closing ends a blockage's bug, not what the record does with the key afterwards; holding a shared key would stop every later package needing the same dependency |
| FTBFS fix evidence: the architectures of this run's FTBFS match, else of the latest stored one in the task's blockage and for the bug's subject, else the filed one; an FTBFS lookup failure this run is a failed close lookup | 17 (review) | 04's "failing in the latest run" when the latest run did not match |
| New MIR requirement's evidence is this run's read of the package's excuse: no result of the case names the dependency, none failed, none is `source-in-main`, and no main-on-universe line left in the excuse names a binary of the dependency source or one whose source is unknown | 17 (review) | 04 says "the excuse no longer lists the dependency", which only the excuse shows |
| A later blockage on an open shared own bug (the package's task closed, by pmtriage or a person, for an older blockage start) reopens the task by `update-own`: the record's hold `reopens-own-task`, then the case's join proposal with `reopen_task` in place of its task (status back to New, its subscriptions, its comment naming the new upload; `UpdateOwnProposal` v2). Not when management ended or the request's task is closed. On record: the task's blockage start and version are the new ones, its current close cleared; pmtriage's earlier close stays in the task's close history (migration 0021, `own_bug_task_close`, with the run that reopened it), so an earlier run's read-back still shows pmtriage's close, never a person's; a person's sticky reopen flag stays. On the filing package's task, the reopen's condition is the bug's last commented once its comment is posted, so the run's condition comment says nothing more. The close check of the run takes a task it reopened as open (an update-own reopen step recorded this run, its intent done or pending, whoever had closed the task), whatever the read-back found before; so is a task whose reopen is still pending, from any run, its status step recorded or not (Launchpad may have taken it), and that one it does not check for evidence, its record being the earlier blockage's. A pending reopen is pmtriage's own: the read-back flags no person's reopen for it. Recovery: a task closed again after pmtriage's reopen step is a person's close (`task-closed`), nothing more written; every step made, the reopen goes on record; stopping early, it first records what Launchpad shows it took before the crash (the task open or closed since the intent, the comment by pmtriage's account since the intent), each before the next read, retried; a read that fails leaves the intent pending (`bug-read-failed`). A task Launchpad dates closed after the intent is a person's close even with no reopen step recorded (`task-closed`). The MIR rule leaves a closed task on pmtriage's own MIR bug to the record (`own-bug-closed`, `human-closed`, or the reopen), as when its search misses the bug, instead of `task-closed`; among several MIR bugs for the dependency, pmtriage's own is the one | 18a | ticket 04: a human close holds until the blockage start changes, as a pmtriage close does; the task is the package's one place on the bug |
| Connecting with the write credential is retried as a read is (three attempts, `lp_read`'s waits) for any failure a read would retry (network failures, HTTP 429, 500, 504; kept at the review, 2026-12-02); one that persists is `lookup-failed` (`write-target`) for that write, counted on the run, an interactive `y` kept on the decision, and the next write connects again; in recovery it is the read's usual blocked reason (`bug-read-failed`, `search-failed`). Missing or invalid credentials, a refused token (401, 403) or any other failure still stop the run | 18a | run 67: a reset connection ended the run before its close check |
| The promotion report's `close` group comes from `close_evaluation`, and condition comments count in the `update-own` group beside joins (a would-comment is a would-update there). A check counts when a write was decided: written, held back, `write-failed`, or answered at a prompt (no evidence, builds pending and the like do not). A would-close or would-comment is still pending when an earlier run had the same outcome for the task. A close line says `closed N` where the others say `written N`; every line counts `write-failed`. The `n` reasons of closes and comments (kept on the check, not as annotations) are listed as "last n reasons" in the `close` and `update-own` groups; a `close` group lists no wrong annotations | 18a | tickets 05 and 10 name the figures; a close's `n` is no annotation (slice 17) |
| Closing takes no scope and no wait | 17 | it only touches own bugs, filed in scope; 04 says closing has no wait |
| A close is the task's status, then the evidence comment, two intent steps. Before writing, the bug is read: a removed case tag or any closed task (a person's, whatever its status) stops it. In recovery, pmtriage's status counts as set when its step is recorded, the task is in it, or Launchpad's `date_closed` follows the intent; a removed tag, a task closed otherwise or a task changed since pmtriage's status stop it with no further write, and a status pmtriage set stays on record as its close (the summary lists a person's later change). A failed status write is report-only `write-failed`, never counted as a close | 17 (review) | 03's "recovery re-checks the bug's state"; the reviews' crash-and-reopen cases |
| An interactive `n` on a close asks only for a reason, kept on the close check (`close_evaluation.note`), not as an annotation | 17 | a close judges no interpretation answer |
| Migration and deletion are read in the development series only; deletion is the blockage's newest upload (the filed version or later) deleted with nothing as new active; a Pending release publication is no migration | 17 (review) | an older series' copy is often Deleted when a series opens; a superseding upload is the same blockage (04) |
| Allowlist needed's dependency task: Fix Released once every need of the filed condition is met in the partial architecture's archive index (release or -proposed) by the dependency's own binary from a version at least the candidate's (through a chain, its own binaries there): in the index means built; another source meeting it is not this one's fix; Invalid "no longer needed" once every blocked task is closed on Launchpad or by a close this run actually wrote, and no build record of a version at least the candidate's, any record, succeeded there. A blocked package's task (Sebastien, 2026-11-28, from records only, never the excuses): a build need, a version at least the task's built on the partial architecture (the newest series' record counts), read against that package's latest condition for the bug's subject; a runtime need, the relation now in the index there, or the newest upload's binary there no longer depending on it | 17 (review) | 13's amendment 2 (a version that meets the relation); a would-close or a reopened task is open |
| Dropped architecture closes under the narrowed row if any of the bug's architectures is narrowed, as filing chooses (`DroppedArchitectureCondition.variant`). Its evidence reads the release pocket only (Sebastien, 2026-11-28): a copy left in -proposed is leftover binary's case, with its own bug | 17 (review) | decision 1 gives each variant its row; a bug can have both |
| The own-bug row stores the task's API link (`task_link`), not a task id | 5 | Launchpad gives a bug task no id (probe 2026-11-19); the link (target and bug) identifies it |
| Write credential path: `--credentials FILE`, else `$PMTRIAGE_LP_CREDENTIALS`, else `~/.cache/pmtriage/credentials`; loaded with `Credentials.load` and `Launchpad(…, authorization_engine=None)` | 5 | 05 says "path is configuration"; with no authorization engine a refused token fails the request instead of starting a browser login |
| The running cap counts dry-run would-files too, so a dry run shows where the cap would bite once the row is automatic; report-only and `stopped` do not count | 4 | 05 says "counts its writes"; counting only real writes would make `cap-exceeded` unobservable until promotion |
| Order of the writer's checks: policy row and write kind, scope, wait, stop file, cap, then run flag and mode. The first two (`Writer.precheck`) run before "is it already reported", so a match with no write due makes no bug lookups and is never `covered`; the wait runs after, so a waiting match still shows a covering bug | 4 | report-only reasons say why no write was due; the stop file wins over the cap so a stopped run does not consume it |
| Recovery searches only when writes are allowed (not `--dry-run`, no stop file), with the authenticated client's `me` as `bug_reporter`, every status and duplicates included; in `--dry-run` it builds no client and lists the intent as blocked, reason `dry-run`. It does not consult the policy row: it finishes a write already decided | 6 | the reporter is only known from the write credential, which a dry run never loads (slice 5's done-when) |
| A recovery match must also be a bug created at or after the intent (Launchpad's `created_since` filters on the task's creation) and not a bug already on record (an intent or own bug) | 6 | a task added to an older bug, or another key's bug on the same package, would otherwise count as a match |
| Recovery's blocked reasons: `no-match`, `several-matches`, `search-failed`, `bug-read-failed`, `follow-up-failed`, `dry-run`, `stopped`, `declined` (slice 7), `no-own-task` (slice 13); a finished or adopted recovery may give `task-closed` or `bug-closed` (slice 13, migration 0014); failed reads counted on the run as `recovery-search`, `recovery-bug`, and `own-bug` for the read-back | 6 | same pattern as the outcome reasons |
| A human close is derived from the latest successful read-back, not stored as a flag, so a reopen by the human makes it an own bug again; a failed read keeps the last known state. pmtriage's task is the source's Ubuntu task (not a series task); the own-bug row's `task_link` is the task on `ubuntu/+source/<pkg>`, not the first one listed | 6 | 03 lists only `human reopened` and `management ended` as sticky |
| Each read-back row stores `management ended` as it stood after that read, so an earlier run's summary never changes and a tag put back does not clear the flag; a failed read is listed only as "read failed" | 6 (review) | the flag on `own_bug` is current state, not history |
| A follow-up whose step was not committed is made again on recovery; Launchpad's `Bug.subscribe` returns the existing subscription, so a repeat adds none (checked in `lib/lp/bugs/model/bug.py`, 2026-11-19) | 6 (review) | reading the subscriptions first would add a read for nothing |
| An own bug whose case tag was removed still holds its key (`covered`, `own-bug`) and is still read back | 6 | refiling beside a bug a human kept would be a duplicate; 04 only says management ends |
| Interactive `n` keys `c`, `b`, `o` only until failure extraction (slice 11) adds `e` and `l`; `b N` lands on the bug-coverage answer about bug N if there is one (correct answer `covers`), else on the case evaluation with correct answer `CoveringBug(bug=N)` (no search found N, or N is a closed linked bug, which is never asked); migration 0012 adds `annotation.part` (`case`, `coverage`, `excerpt`, `label`, `other`) so `c` and `o` on one record are counted apart | 7 | 10 names the keys and records but not how two keys on one record stay apart, nor where a bug no candidate answer covers goes |
| The writer returns the interactive answer with its decision; the pipeline writes the annotations right after the case evaluation and its answers are recorded | 7 | the records an annotation is on do not exist when the prompt is answered |
| An annotation's `who` is `getpass.getuser()`: `workshop` when run in the container | 7 | 10: "the local user name" |
| Interactive recovery prompts only when a follow-up write is left; `n` is blocked `declined`, keeps the adopted bug number on the intent, and records no annotation (it judges no answer); the stop file is checked again after a `y`, so one created while the prompt waits holds the follow-ups back (blocked `stopped`) | 7 | 05 and 10 cover prompts on proposals, not on recovery |
| A `y` records `right` even when the write is then held back (stop file) or fails: it judges the proposal, not the write | 7 (review) | the outcome row already says nothing was filed; dropping the annotation would lose accuracy data |
| In code the right/wrong of an annotation is its `assessment` and an interactive answer a `ProposalResponse`; the slice-2 column keeps the name `verdict` | 7 (review) | GLOSSARY.md avoids "verdict" for an annotation and keeps "review" for `pmtriage review`; renaming the column would need a migration for nothing |
| `--interactive` needs stdin to be a terminal; stdout may be piped (`\| tee log`). End of input at a prompt stops the run (exit 1) rather than answering no | 7 (review) | a piped or closed input must never look like a person's answer; `input()` writes its prompt to a piped stdout all the same |
| `--crash-after-create` stops with `os._exit(70)` after a flushed message, between the create and the commit of its bug number | 7 | "as a real crash would": no cleanup, no further commit |
| A policy row with an unknown name, or opting in `unsubscribed`, stops the run; `--team-mapping FILE` reads a local mapping | 4 | a misspelt row would silently be report-only; the flag mirrors `--excuses` |
| The candidate's build records come from every publication of the version (any series, pocket, status), each build once, ordered newest series first (development, then by release date); on each architecture the newest series' record counts. No early stop: the architectures a source builds on are only known by reading them all, and slices 9 and 10 need the other architectures' states | 8 | ticket 09: `getBuilds` returns one series' builds; correctness over requests (Sebastien, 2026-11-20) |
| The release version's builds are read only when a missing architecture failed with a log; then on every architecture where the candidate failed with a log, missing or not (amended at slice 10's review), and only until each such architecture has a record; only those architectures' records are kept, so the facts do not depend on where the read stopped | 8 (review), 10 (review) | they answer one question, "already failing in release"; where the release version failed britney lists no missing build (journal #18), yet the FTBFS bug names it as context |
| Per missing architecture: `pending`, `built`, `failing-in-release`, `builder-fault`, and, left to later cases, `failed`, `dependency-wait`, `no-record`, `other`. A failure without a log is `builder-fault` even where the release version failed too. `no-binaries` has no `missing-builds` list: every architecture with a candidate record counts | 8 | without a log the failures cannot be compared, and a retry is the remedy |
| Summary group of a source: `built` architectures are set aside (they clear on their own); the rest in one recognised state gives that group, all `built` gives "unpublished or in NEW", any mix or unclassified state gives "not yet classified", as does a source britney reports unbuilt with no record at all; a cruft-only source has no group (its case speaks for it), even when its read failed. "Unpublished or in NEW" stays one group: build records cannot tell the two apart | 8 | the plan's five groups, made total; a mix is visible with its per-architecture states |
| A failed build read is stored in the facts as the lookup's name only (`candidate-builds`, `release-builds`), no partial records; the error text goes to stderr | 8 | facts are content-hashed: varying text would make equal facts hash apart |
| A `--package` run stores the names asked for on its run row (migration 0013), so `summary` lists those not in -proposed; a run that did not finish lists the ones it never evaluated as "not reached" instead | 8 (review) | the run row only said "partial" |
| The run prints its Launchpad HTTP requests (counted at launchpadlib's transport after connecting, retries included) and its duration on stderr | 8 (review) | tech stack flag 4's measurement |
| Bug texts are template files (`texts/<case>.title.txt`, `.body.txt`, `string.Template`), done first in slice 9's session; a header of `# name: example` lines documents each placeholder and is what the template test renders | 9 | backlog item (Sebastien, 2026-11-20): wording reviewable without reading Python |
| Dropped architecture applies only under `missingbuild`: `no-binaries` is a source new to the release pocket, with no old binaries to remove. A failed build read is `lookup-failed` for the case, counted once on the package's build facts | 9 | a failure is never "found nothing" (04); counting it twice would double the run's figure |
| Both variants on one package: one case evaluation, one own-bug key, under the `narrowed` row. The `detail` lists the architectures of each variant | 9 | the stricter row: the proposal then rests on the unproven rule too |
| The `.dsc` Architecture fields are read only when a missing architecture has no build record of the candidate in any series, from any publication of each version (`sourceFileUrls`, downloaded through `fetch.retrying`). Wildcards are matched with python-debian's `debian._arch_table` (private by name, the only implementation short of `dpkg-architecture`); `amd64v3`, unknown to dpkg, is read as `amd64`; a source with no release version is never narrowed | 9 | ticket 01: "the `.dsc` is a likely source"; Launchpad builds amd64v3 wherever amd64 builds |
| The stale binaries are named by the excuse's "missing build on <arch>" lines (a new fact, `PackageFacts` v4) and confirmed with their pockets by Launchpad binary publications in every pocket of the series; a named binary not published on that architecture, or an architecture with no such line, is `not-confirmed`. rmadison is not used | 9 | one anonymous Launchpad read per binary instead of a second service; an admin removal between britney's run and ours shows up instead of being filed |
| Reverse dependencies: one runtime query per dropped architecture (`-a`) and one build query, through the `Reader` (`reverse-depends` is not Launchpad, but every outside read goes through it, so `evaluate` keeps its signature). Output that is not an answer, "Unknown package" and "not published" included, is `lookup-failed`. The note names hard reverse dependencies other than the source itself and its own binaries; the outputs stay verbatim in the body | 9 | liferea build-depends on its own `liferea-data` (live, 2026-11-20); a self-reference is removed with the binaries |
| The measure-only keyword search for dropped architecture is `NBS` only | 9 | "architecture" and "remove" listed dozens of unrelated bugs per package in the first live run |
| FTBFS matches only a failure whose log says `Fail-Stage: build`. A regression is such a failure where the release version's record is not "Failed to build", no record included (britney's "missing build" line says the old binaries are there); a new package (no release version) matches only when no architecture is built or pending. Any other stage, or a log without the line, stays "not yet classified" | 10 | ticket 02: only the `build` stage is the package's own; the probe's two logs without the line were builds retried since the run (comment on 02) |
| The log of every `failed` architecture is downloaded, whatever the source's team, since the summary group needs its stage; stored as downloaded (gzip, about a tenth of the text) under its hash; never cached by URL, because a retry replaces the log at the same URL. A failed download is the build facts' `build-log` lookup, no partial records | 10 | probe 2026-11-20: 1,225 such logs, 6–950 KB compressed |
| Upload facts come from the earliest publication of the version (a later one is a series-opening copy): signer present is an upload, the author being Changed-By and the signer a sponsor when different; no signer is a copy, by `~katie` the auto-sync, else a manual sync by its creator, for the sponsored person if the copy names one other than its creator. A manual sync is assigned like an upload | 10 | Sebastien, 2026-11-20 (comment on 01) |
| The assignment is the last follow-up, after the subscriptions and the task read, recorded as step `assign:<name>`; a refusal (HTTP 401 or 403) subscribes the same person, recorded as `assign-fallback:<name>` (amended at slice 10's review: never the planned subscription's `subscribe:<name>`, so an assignee who is also a subscriber is still assigned on recovery); any other failure is a failed step for recovery. A subscriber named twice is subscribed once. Interactive prompts, recovery's included, name the assignee and the fallback. `FileBugProposal` gets no validator against such overlaps | 10, 10 (review) | ticket 01's fallback; the real refusal is learned at the first real FTBFS filing. A validator would make any stored proposal with an overlap, dry runs' included, unloadable |
| The FTBFS title names the architectures only when some architecture with a candidate record is neither regressing nor already failing; "already failing" (title and body context) is every architecture, missing or not, where the candidate failed with a log and the release version's record is "Failed to build" | 10, 10 (review) | the old skill's action template; read on the missing architectures only, it almost never fired (journal #18) |
| The FTBFS body states only what Launchpad records for the release version on each regressing architecture: "built with X", "no build record of X found", or "Launchpad records the build of X as <state>", grouped by evidence (one sentence when all built); the newest series' record counts | 10 (review) | a regression is a failure where the release version is not recorded as failing; claims made to uploaders must follow the evidence |
| An empty build log (no bytes, or a gzip of nothing) is a cut-short download (`EOFError`, retried); corrupt gzip is `gzip.BadGzipFile` (an `OSError`, not retried), so it becomes the `build-log` lookup failure. No end-of-log line is required | 10 (review) | `zlib.error` is not an `OSError` and crashed the run; a log-end contract would turn complete logs of retried builds into failed reads |
| The failure-extraction input stores the log's SHA-256 name and the `Build` stage as a line range, not the stage text (the log is already a file in the store); the stage runs from sbuild's `Build` header to the next header. A log with no `Build` section is declined | 11 | 03: raw text only where a point reads it, and once |
| An excerpt is whole log lines, unstripped; the checks compare whole lines (verbatim: a line of the log; stage: a line of the stage), errors `not_verbatim` / `outside_stage` at loc `["excerpt", i]`. A check-failed answer is stored as the answerer gave it, beside its errors; the bug is built from unsure | 11 | the old matcher stripped its line, which a verbatim check refuses; the failed answer is the evidence an evaluation needs |
| The builder-failure list is `E: Build killed with signal` (the inactivity timeout) and `No space left on device`, checked before every other label. Network failures are not in it: Launchpad builds have no network, so "Could not resolve host" is the package's bug (one stored log has it in a test suite) | 11 | 02 names disk full, timeout and network fetch as examples |
| An architecture labelled `builder-failure` is taken out of the filing and named in the body as "a retry may fix it"; with none left the case is report-only, reason `builder-failure`. It does not count toward "fails everywhere" in the title | 11 | 02: `builder-failure` files nothing; the other architectures' failures stand on their own |
| The generic `compiler-error` signature skips the wrapper lines of dpkg-buildpackage and debhelper (`dh_auto_build: error: make … returned exit code 2`): they say a step failed, not why. On the 692 `Fail-Stage: build` logs in the store, this turns 105 answers from `compiler-error` quoting a wrapper into declined | 11 | a heuristic that can never decline makes unsure unobservable |
| A case rule takes `read_log` (a stored log by its name, `Store.read_file`); the cases that read no log accept and ignore it | 11 | the rule builds the body, so it needs the answer; the log is in the store, not the reader |
| Interactive `e` and `l` are offered only when the proposal quotes a found, checked, non-builder extraction answer; with several such architectures the prompt asks which. No correct answer is asked (the reason is free text); `Annotation.correct_answer` accepts a `FailureExtractionAnswer` for `review`. `y` marks `right` only the quoted answers, never an unsure one | 11 | 10: "unsure is counted apart, never as wrong"; a yes judges what the bug says |
| "Is it in Ubuntu" reads, per architecture, the `Packages` indexes of every component of the release pocket and -proposed, and the -proposed `Sources` once per run, through the `Reader` as `reverse-depends` is (amended at slice 12's review). A binary a -proposed source declares and has not built yet counts as in -proposed, at the source's version, on the architectures its `Package-List` `arch=` (else the source's `Architecture`) builds it on, `all` being every one; a source with neither shows nothing. A binary already built in -proposed is judged from its own stanza only. `foo:any` is met only with `Multi-Arch: allowed`, `foo:native` by anything but `Multi-Arch: foreign` (unknown for an unbuilt binary, taken as allowed); a qualifier naming the index's own architecture (`amd64v3` read as `amd64`) is judged there, one naming another (`foo:i386`) is `unresolved`; `<` and `>` are dpkg's deprecated `<=` and `>=`. Best place first: release, -proposed, a -proposed source not yet built, unresolved, missing. Each architecture is read on first use and kept for the run, a failed read or an index that does not parse too: one `archive-index` failed lookup on the run, the cases it held back `lookup-failed` | 12, 12 (review) | the `gradle` / `bnd` / `gradle-debian-helper` loop: each waits on another not yet built, in no `Packages` index; deb-control(5), deb-src-control(5) |
| The runtime path reads the "<binary>/<arch> has unsatisfiable dependency" lines (`PackageFacts` v6) and the binary's Pre-Depends and Depends from the -proposed index of that architecture, for the candidate's source and version. The build path reads Launchpad's dependency-wait text on each architecture britney reports missing. `architecture-is-*` names are left out of both: with nothing else, the case is not matched (slice 9's). A binary not in -proposed, or an unresolved clause, is named as not confirmed: with a relation missing elsewhere the match stands and its detail names them; with none, the case is `not-confirmed` | 12, 12 (review) | probe 2026-11-21: 70 such lines in the excuses, none naming the dependency; filing on what is confirmed |
| Nothing to file: every relation judged is met, one in -proposed or the excuse blocked by britney items (`blocked-by`, `PackageFacts` v7, in -proposed by definition): `waiting-in-proposed`. `migrate-after` is stored but not read: it is an order, and the sources carrying it alone in run 40 were blocked by their autopkgtests (`migrate-after: perl`); on run 40's facts the group is 422, not 1,365; all in the release pocket: `dependency-present`, a dependency itself not installable. Both are report-only and listed in the summary's "Dependencies, nothing to file" group, not among the case's matches. Any relation missing on any architecture is a match, its body naming each architecture's unmet relations | 12, 12 (review) | ticket 01's "recognised, nothing to file"; the old `dependencies` handling |
| The measure-only keyword search for missing from Ubuntu is `unsatisfiable` only | 12 | ticket 04 lists none for this case; Launchpad matches words, not phrases: `not in Ubuntu` listed 22 unrelated sqlite3 bugs in run 39 |
| The rule reads the archive for every package with an unsatisfiable line or dependency wait, whatever its team, as FTBFS reads every failed log | 12 | the scope is the writer's, after the rule (slice 4) |
| A MIR body lists the excuse lines one per (binary in main, universe binary) with its architectures, not verbatim | 13 | run 44: python3-defaults quoted 48 near-identical lines for six binaries (journal #28) |
| A dry run keeps its would-files in memory (`Writer.dry_run_filings`) and the shared hold reads them; never the store | 13 | a dry run must show the dedupe a live run makes, and recovery must never see a filing that was not made |
| `Condition.shared_key()` names what one bug is filed for across packages (None by default; a MIR's dependency source). `Writer.own_record_hold` (one check on the exact key since slice 13a; `key_hold`, then `shared_hold` before) is asked before any search and on the update path, and again by `file_bug` and `update_other` (an `Update` carries the blockage start, so the writer has the key) | 13 (reviews) | slice 1's rule that a case changes nothing in `run.py` beyond `CASES`; the writer enforces the whole policy on its own; slice 13a keys allowlist needed the same way |
| Report-only `own-mir-bug-closed`: the first package's task of a shared-key bug closed by a person holds the others under that reason, for a person to look at, rather than refiling. Replaced in slice 13a by per-task statuses: that close holds nothing, a closed task blocking nothing (the MIR's) is `shared-task-closed` | 13 (second review), 13a | a duplicate MIR bug costs the MIR team more than a held package listed in the summary |
| `UpdateOtherProposal.open_task` (payload v2): the task that must stay open (a MIR bug's, on the dependency), checked before the first write (report-only `bug-closed`) | 13 (review) | a closed MIR bug does not count; an interactive prompt can wait hours between evaluation and write |
| Recovery of an update reads the package's task and `open_task` first; either closed, the intent is `finished` with reason `task-closed` or `bug-closed` and no further edit | 13 (review) | a person's close after a crash stands, as on the first attempt |
| Every write path runs one order: any prompt, answered from the record; one retried read of the bug and its tasks, and every check; the stop file last; then the writes. Filing recovery too: a task a person closed since the crash is recorded as the key's own bug, `finished (task-closed)`, with no follow-up | 13 (fourth review) | each review round had found a check made in one path and missing from its sibling |
| Every step is checked on the task first: an assignee already the one wanted is recorded, someone else is kept and the team subscribed (the fallback step); a status is set only on a task still `New` | 13 (reviews) | launchpadlib sends any attribute set, so an unchecked step repeats after a crash and overwrites a person's change |
| A dependency source in main in either pocket is `source-in-main`; one with no component read, or any unconfirmed dependency of the package, makes it `not-confirmed` | 13 (reviews) | promoted with its new version still in -proposed needs no MIR; partial evidence never writes, and a second source would find the package's key taken |
| A bug and its tasks are one retried read (`_read_bug`) before an update or its recovery | 13 (second review) | launchpadlib reads collections lazily: a failure there must be a failed read, not an escape |
| The own-bug key is stored as one JSON array: `["package", case, source, blockage start]` or `["shared", case, shared key]`; slice 13b adds its *declined* shape the same way | 13a | a unique index on open own bugs needs one non-null text per key (SQLite lets NULLs through); a new shape needs no schema change |
| Outcome reasons of slice 13a: report-only `joins-own-bug` (the record's answer, never recorded: the pipeline turns it into `update-own`), `shared-task-closed`, `management-ended` (a removed case tag: the bug keeps its key, takes no join, recovery included), `own-bug-other-key` (an own bug on record under another key: a person retitled or retargeted it, neither edited nor joined); would-update `joins-would-file` (an automatic `update-own` whose bug is a would-file of this run). `update-own` reuses `would-update` and `updated` | 13a | Sebastien, at slice 13a: reuse the edit outcomes; the rest follow the pattern of slice 13's reasons |
| `UpdateOwnProposal.bug` is optional (None: a would-file of this run); the writer refuses a real write without a bug number. Its `shared_key` is optional since slice 18: `update_own` (a join) refuses one without a shared key and a task, `comment_own` (an update comment) takes the own bug's key, None for a per-package bug | 13a, 18 | Sebastien, at slice 13a: a dry run shows the join of a would-file |
| For a case with shared keys, pmtriage's own bugs are left out of the coverage candidates: the record matches them by key | 13a | a MIR bug for one dependency carries the case tag, which coverage reads as `covers` for another |
| A result that may join (`RuleResult.join`) passes the up-front precheck when `update-own` is due, even if its own kind (`file`, `update-other`) is not; the writer checks the kind the record leads to | 13a (review) | which write a result leads to is known only after the record is read; the lookups this may cost happen only with such a policy row |
| The stop file is checked before every intent, never between its steps (ticket 05 amended 2026-11-24) | 13 (review) | a half-edited bug is worse than finishing one bug's steps; recovery checks again |
| Debian status is read for every source that is not a valid candidate (`is-candidate`), before the cases, in batches of 100 names per madison request (probe 2026-11-26: madison takes `package=a+b+c`); the tracker only for a source in Debian but not in testing. A failed batch makes its sources `unknown` (`debian-madison`), a failed tracker read its source (`debian-tracker`); each failed request is one failed lookup on the run row, written when the run starts so that an unfinished run keeps it, not one per source (reviews). A madison answer of another shape, or a tracker page whose title is not the source's, is a failed read (review: a proxy page must never read as a removal). "Debian removed" is `removed-from-debian` or `removed-from-testing`, the old `REMOVAL_STATUSES` | 14 | ticket 06: only blocked packages; one request per source would be 2,400 more requests a run |
| A Debian removal sets aside every *matched* result of the source before the policy check: report-only, reason `debian-removal`, no lookup, no write. The source is placed report-only whatever its case outcomes | 14 | `apply_removal_precedence`; the pipeline must hold the write, the summary cannot |
| The summary places each source by a state per britney reason: `block` recognised; `autopkgtest` report-only "regression" when its verdict is `REJECTED_PERMANENTLY`, recognised "waiting or running" when `REJECTED_TEMPORARILY` with no build reason, and left to the build reason when there is one (593 of 607 temporary verdicts on 2026-11-25 had builds missing); any other verdict, or none recorded, report-only naming the verdict, never "regression" (review); `cruft`, `depends`, `missingbuild`, `no-binaries` by their cases' outcomes, then the dependency groups and build groups; any other reason report-only "unrecognised". Order: Debian removal; case outcomes (unless covered-only with a reason not accounted for); report-only; nothing matched if any reason is unaddressed; else recognised, in the first group of a fixed order. A valid candidate is recognised; a non-candidate with no reason is placed by its case outcomes and dependency groups, else nothing matched; facts from before the candidate flag with no reason are recognised "no blocking reason recorded" (review) | 14 | ticket 01's lists made total; `reduce.py`'s "never covered while another reason is unaddressed", and its spirit that a "nothing to file" must not hide a reason only reported |
| A build reason is placed architecture by architecture (review): `pending` and `failing-in-release` recognised, `builder-fault` and `dependencies-uninstallable` report-only, a `dependency-wait` accounted for by missing from Ubuntu or allowlist needed (their outcome, or their dependency group), anything else unaddressed; one report-only architecture makes the reason report-only, then one unaddressed makes it unaddressed. Those two cases account for a build reason only through its dependency waits; FTBFS and dropped architecture for all of it. A failed build read is report-only, and a `lookup-failed` case row accounts for nothing: a source with only such rows (or only `covered` ones) is placed by its reasons when one is open, a case's failed lookup being report-only. `dependency-not-built` is never hidden behind another case's outcome (second review); `dependency-not-built` is report-only, not recognised. The separate "Build states" and "Dependencies, nothing to file" sections are replaced by the places, a source's build states shown on its line | 14 | the backlog's "dependency wait listed twice"; one place per source |
| A blocked package no case matched is judged on its package evaluation: migration 0016 lets an annotation be on an answer, a case evaluation or a package evaluation; a `n` stores `MissedBlockage(case)` (None: no case yet) with part `case` | 15 | ticket 10 judges it per package, and no answer or case evaluation stands for the package as a whole |
| "Already annotated" is: an answer whose (point, input hash) has an annotation; a `covered` case evaluation whose (source, version, case, outcome, condition, bug) has one on such an evaluation or its bug-coverage answers (review: not its extraction answers); a package whose facts hash has one on a package evaluation | 15 | case evaluations have no input hash of their own; the source keeps two packages' identical `covered` rows apart |
| Reviewing a `covered`: `b` with "none" lands `does-not-cover` on the answer that said `covers` (on the case evaluation when the bug is pmtriage's own record), and the blockage is listed as unreported; another bug lands `covers` on its answer if one was asked, else `CoveringBug` on the case evaluation | 15 | the bug-coverage figure is counted on answers (ticket 10); a case evaluation may now carry `does-not-cover` as its coverage correction |
| An extraction correction keeps the part not judged wrong: `e` keeps the label, `l` the excerpt; from an unsure answer, a check-failed one included, both are asked; an empty failing stage offers no excerpt to select. `o` on an extraction answer is a `wrong` of part `other` on the answer (review). The excerpt range is in the log's own line numbers, inside the failing stage (the whole log when it has none) | 15 | |
| Review samples with `random`, unseeded; the store is read in WAL mode and only annotations are written, so it works during a run | 15 | |
| An update comment compares only the filing package's task, with the bug's condition (its last commented, else the filed one): a joined package's task gets none | 18 | a joined package's condition was never described on the bug as the bug's |
| This run's condition counts only from a result that names the own bug, in the task's blockage start | 18 (review) | a shared or declined key holds its bug across blockages: a later one is no change in the blockage the bug was filed for |
| A material change is a different `new_version` (now on `Condition`) or a different `architectures()` set | 18 | ticket 04's two changes, comparable in every case's condition |
| "Builds finished": no candidate record that counts on an architecture (the newest series') is pending, queued or retrying; a failed build read is `lookup-failed`, never finished | 18 (review) | a retry in progress shows a smaller failing set that is no change; an unread list says nothing either way |
| An update comment is `update-own` with no wait, under the policy row of this run's condition (dropped architecture's variant); a failed comment is `report-only` `write-failed`, its intent pending for recovery | 18 (review) | the comment is the whole write; a narrowed condition rests on the unproven rule whatever was filed |
| Only a close Launchpad took, or a dry run's would-close, skips an update comment; a close held back (stopped, capped, declined) leaves the task open, so the comment is still due | 18 (review) | |
| Update comments are recorded in `comment_evaluation` (migration 0020) with the comment text; a dry run says the same would-comment each run, until a written one is the own bug's last commented | 18 | the summary shows the text; "said once" is about Launchpad, not the report |

## Items the tickets left "to verify at implementation"

| Item | From | Slice |
|---|---|---|
| `search_text` and creation-date filters on bug-task search | 04 | 3 (verified 2026-11-18, comment on 04) |
| No read pmtriage needs requires authentication | 05 | 3 (verified 2026-11-18 for slice 3's reads, comment on 05) |
| Case tag names against the official tag list | 04 | 7 (Sebastien's gate): `leftover-binary` and `nbs` confirmed 2026-11-19 (comment on 04); `ftbfs` used for the first real FTBFS filing 2026-11-21 (comment on 04); each other case's at its first interactive run (slices 9, 12, 13) |
| The narrowed-Architecture rule on a live example | 01, 09 | 9 (verified 2026-11-20: four live examples, comment on 01) |
| `Fail-Stage` reliably present; `install-deps` matches dependency failures | 02 | 10 (verified 2026-11-20 on 79 logs, comment on 02) |
| Whether assigning a bug to someone else needs `ubuntu-bugcontrol` | 01 | 10 (learned 2026-11-21 from the first real FTBFS filing, LP: #2175474: yes, bug-supervisor rights; comment on 01) |

## Backlog

Build work that belongs to no slice. Each item is small enough for one
session, or to be folded into a slice that touches the same code. Remove
an item when it lands, naming the commit in its slice's Status line.

- **One request for a dropped architecture and its leftover in -proposed**
  (2026-11-28, Sebastien, at slice 17's review). An old binary left in
  -proposed on an architecture the package dropped matches leftover
  binary and files its own bug beside the dropped-architecture one.
  Recognise it, mention it in the dropped-architecture bug and handle the
  two as one archive-admin request. Not for v1: the second bug still
  tracks it.
- **Promotion request for a dependency whose source is in main**
  (2026-11-23, Sebastien, at slice 13). A binary in main depending on a
  universe binary whose source is already in main (dotnet10 on its own
  `dotnet-host-10.0`) needs no MIR but an archive-admin request,
  "promote `<binary>` from `<source>` to main", `~ubuntu-archive`
  subscribed, referring to the source's existing MIR bug (which often
  lists the binaries to promote; the MIR team may need to look at a new
  one). Slice 13 records these as report-only, reason `source-in-main`.
  To decide: the bug's tasks and status, its own-bug key, and how the
  source's (usually closed, maybe untitled) MIR bug is found. Its own
  policy row, as the dropped-architecture variants.
- **Grill: the MIR fast path for a new version of a source in main**
  (2026-11-24, Sebastien, at slice 13; run 44). A new versioned source
  whose predecessor is in main (python3.15 after python3.14, dotnet11
  after dotnet10) needs a MIR, as `[MIR] <source>` is right
  (MIR re-review docs, "Renamed or reorganized sources"), but qualifies
  for a fast approval when the request names the predecessor in main and
  its original MIR bug (LP: #2166864, `[MIR] golang-1.27`: approved and
  promoted the day it was filed, the reviewer asking for the original
  bug). To grill: should pmtriage's body say so; can a predecessor be
  found generically, or from a list of known versioned families
  (`rustc-<n>`, `golang-<n>`, `gcc-<n>`, `llvm-toolchain-<n>`,
  `python<n>`, `dotnet<n>`, ...); how the predecessor's MIR bug is found
  (often closed, maybe untitled, shared with the promotion request above).
  Same question for **fonts** (run 44: `[MIR] fonts-roboto-slab` for
  sphinx-rtd-theme): the MIR fonts exception page makes a MIR bug
  optional, asks only for a spot check and a valid team subscriber
  (ideally the depending package's team), so the body's "a Main
  Inclusion Review" and the Incomplete task overstate what is needed.
  The bug stays a valid route; to grill with the above as one mechanism:
  a known family (`fonts-*`) and a body line pointing at its exception
  page.
- **`--newest N`: a quick run on late entries** (2026-11-20, Sebastien,
  during slice 9). A full dry run takes about half an hour; for "try the
  current state of the tool" a run on a sample is enough. `pmtriage run
  --newest N` evaluates the N youngest entries that are **late**:
  `current-age` over 3 days, the threshold the archive team's per-team
  reports use (`ubuntu-archive-scripts/generate-team-p-m`, `late` is
  `age > 3`). Late entries are past every wait in `policy.toml`, and
  the start-of-cycle sync burst is left out (532 of 3,112 entries were
  under 3 days on 2026-11-20). `--min-age DAYS` moves the floor. The run
  is partial and its run row records the selection, like `--package`.
  Britney's own age requirement is no help: it is 0 for every Ubuntu
  entry. Add "late" to GLOSSARY.md when it lands. Not a replacement for
  the one full run per slice: rare cases (7 dropped-architecture
  sources in 2,800) seldom show up in a sample.
- **The run's write count leaves out recovery's writes** (2026-11-19,
  slice 7's gate, design journal #17). `run.launchpad_writes` counts
  filed case evaluations only, so a run whose only write was recovery
  subscribing `ubuntu-archive` reports "0 Launchpad writes". Count every
  Launchpad write the run made (recovery's follow-ups included, and
  later closes and comments) from the writer, with a pipeline test where
  recovery finishes an adopted bug.
- **No test reaches the network** (2026-11-18, slice 2). During slice 2 a
  new CLI test built the real `LaunchpadReader` and made an anonymous
  Launchpad read before the mistake was caught; a later review found
  another test one regression away from doing the same. Each was fixed
  by hand with a fake, but nothing stops the next one. Add an autouse
  fixture in `tests/conftest.py` that makes any outbound
  connection fail the test at once (for example by patching
  `socket.socket.connect` and `socket.create_connection`, letting only
  Unix sockets through), plus a test proving it fires. Same spirit as
  the state-directory isolation already there. Must not disturb SQLite,
  `fcntl` locks or the multiprocessing migration test.
  Done 2026-12-03: `_no_network` in `tests/conftest.py` patches
  `socket.socket.connect`, `connect_ex` and `socket.create_connection`;
  `pytest.fail` is a `BaseException`, so a client retrying on
  `Exception` cannot swallow it. Proved by `tests/test_no_network.py`;
  1,356 tests and `check` green.
- **One line when Launchpad refuses an assignment** (2026-11-21, run 38,
  design journal #24). The writer logs the refused assign with the whole
  `HTTPError` text, response headers included. Print one line: who, the
  status and Launchpad's message (`assigning seb128 refused (401: only
  bug supervisors can assign others); subscribing instead`). It shows
  on every FTBFS filing until the write account is in
  `ubuntu-bugcontrol`. Test with the fake Launchpad's refusal.
- **Failure-extraction heuristic `alpha-2`** (2026-11-21, design journal
  #23 and #24). 147 of 285 `testsuite-failure` answers in run 37 quote
  debhelper's command echo; run 38's annotations mark two of three
  declined proposals wrong. Changes: never take a debhelper command echo
  (`   dh_auto_test -a`) as evidence; prefer an `error:` line to a
  `warning:` line within a signature; quote a block (a test's `FAIL:`
  header and traceback) rather than one line; cap a quoted line's
  length; end the window at the step that failed (`dh_makeshlibs:
  error: failing due to earlier errors`). Bump `HEURISTIC_VERSION`.
  Tests: the three cases of run 38 (autopkgtest 6.2 amd64, libraw
  0.22.3-1exp1 armhf and i386) as trimmed log fixtures, with the lines
  Sebastien named as right; rerun the probe of journal #22 to compare
  label counts.
  Added 2026-11-26 from the first `pmtriage review` (annotations 18 and
  21 on run 58): the configure signature `configure:\s*error:` matches
  the wrapper `dh_auto_configure: error: … returned exit code 1`;
  exclude `dh_*: error:` lines there as the compiler signature does
  (koko 26.08.3-0ubuntu1 riscv64: right lines 4344–4350, the missing
  REQUIRED package and `CMake Error`). That cause sits about 3,000 lines
  before the conclusion, behind CMake's `CMakeCache.txt` dump: skip the
  dump, or end the window where `-- Configuring incomplete` is. A Rust
  test failure quotes cargo's `error: test failed, to rerun pass …`
  instead of the test's block (rust-rust-apt 0.11.3-2 arm64: right
  lines 2668–2673, from `---- records::fields stdout ----` to the
  assertion's `right:` line, without the backtrace).
- **Why FTBFS missed dxvk** (2026-11-26, first `pmtriage review`,
  annotation 24). dxvk 3.1.1+ds-2 was "blocked, nothing matched" in run
  58: `missingbuild`, builds `failed` on amd64, arm64 and armhf, the
  failure at configure (`meson.build:106:20: ERROR: C++ shared or static
  library 'd3d9' not found`). The FTBFS case should have matched.
  Investigate from run 58's stored facts and case rows which check
  declined it, fix the rule, with dxvk as a fixture.
- **Grill: a case for binaries taken over by another source**
  (2026-11-26, first `pmtriage review`, annotation 23). baloo-widgets5
  4:24.08.1-0ubuntu3 was "blocked, nothing matched" in run 58:
  `no-binaries`, every architecture's build in state `other`, because
  another source took its binaries over. No case covers it. To grill:
  how it is recognised from the facts, whether it files and against
  what (removal of the source?), or is recognised or report-only.
- **Grill: a newer upload in -proposed than the excuses name**
  (2026-11-26, Sebastien, during the first `pmtriage review`; design
  journal #30). The excuses can lag the archive by hours: britney had
  not run since a Debian sync of libraw reached -proposed and built,
  yet run 58 judged 0.22.3-1exp1's FTBFS. LP: #2175787 already covered
  it, so nothing was proposed; without that bug, the FTBFS rule would
  have proposed a bug for a version the archive had already replaced,
  and an automatic `file` would have filed it. Nothing in the pipeline
  compares the excuses' version with -proposed's current one; the wait
  (`current-age`) counts from the candidate's upload, so it does not
  help. To grill: a check before every write (read the source's current
  -proposed publication; newer than the excuses' version holds the write
  report-only, reason such as `newer-upload-pending`, for every case);
  a run-level staleness guard on the excuses' generation time (refuse
  writes, or warn in the summary); or both. Also: whether a newer
  upload *not yet built* holds too, and what an update comment does in
  the same window. Before promoting `ftbfs` to automatic; before or
  after slice 16 does not matter.
- **Failed archive reads on an unfinished run** (2026-11-22, slice 12's
  third review, Kimi). Each architecture whose indexes could not be read
  reaches the run row only at `finish_run`; a run that stops early keeps
  `archive-index` on its case rows only, and `summary.load` counts the
  run-level lookup once, however many architectures failed. Name the
  architecture on the case rows (`archive-index:amd64`), or record each
  failure on the run row as it happens, so an unfinished run counts
  them apart. The team mapping has the same shape, with one read.
- **`--verbose`: a progress counter** (2026-11-20, Sebastien, during
  slice 10's run 33, 41 minutes with nothing printed between the
  excuses download and the summary). With `pmtriage run --verbose`, a
  line on stderr every 100 packages evaluated: count, total, elapsed
  time and the time left, estimated from the average time per package
  so far (`pmtriage: 1200/3112 packages, 14 min, about 22 min left`).
  Plain lines, never `\r`. Off by default, so a run as a service keeps
  its journal clean (Sebastien: explicit is better than detecting a
  terminal). `--verbose` is the flag for what a person running the tool
  wants to see; developer diagnostics, if ever wanted, get their own
  (`--debug`). Test the line's figures with an injected clock.
- **Filings a crash left without a case evaluation** (2026-11-27, slice
  16 review, Kimi). The case evaluation is written only after the writer
  returns, so a crash anywhere after the bug is created (before its
  number is recorded, or during the follow-up writes) leaves a real
  filing, and an interactive `y`, that `pmtriage report promotion` never
  sees; the next run's evaluation is `covered`, which it leaves out.
  Reconstruct filings missing their case evaluation from the intent and
  recovery records in the promotion report, including interactive
  answers where recoverable, without double-counting filings recovered
  later.
- **A bug that is not the only blocker** (2026-11-27, Sebastien, at
  run 60's prompts; design journal #31). A body reads as if its remedy
  were enough for the package to migrate, when it is not:
  `dropped-architecture` for pg-background says removing the armhf NBS
  binaries lets proposed-migration advance it, while it also fails to
  build on all six 64-bit architectures (`ftbfs` matched, out of
  scope); `mir-requirement` for dotnet10 lists only the dotnet11
  dependencies, while the excuse also has dotnet10's own
  `dotnet-host-10.0` and `dotnet-runtime-10.0` (ppc64el) in universe,
  recorded as `source-in-main` (see the promotion request item). When
  another case matched the same package (whatever its outcome, out of
  scope and report-only included), or the same case set some of the
  excuse lines aside, the body says this remedy is one of the blockers
  and names the others, without asking for them. Check every body
  text; `leftover-binary` has the same "so that proposed-migration can
  advance" sentence.
- **Keys typed before a prompt answer it** (2026-11-27, Sebastien, at
  run 63's sqlite3 prompt). Between prompts the run evaluates packages
  with nothing printed, sometimes for minutes; an Enter pressed in that
  silence stays in the terminal's buffer and answers the next `[y/N]`
  (an empty answer is No), then the next "What was wrong?". sqlite3's
  would-file was declined that way. Before each question, discard what
  was typed ahead (`termios.tcflush(sys.stdin, termios.TCIFLUSH)` when
  stdin is a terminal; nothing when piped), so only a key pressed after
  the question shows answers it. Matters most the other way round: a
  `y` typed ahead must never write. The `--verbose` progress counter
  makes the silence shorter to sit through, not safe. Same run, expect:
  `yy` read as No, since anything but `y` or `yes` is one. `[y/N]`
  takes `y`, `yes`, `n`, `no` and an empty answer (No), and asks again
  for anything else, as the "What was wrong?" menu already does. And a
  way back from a slip that got through: "What was wrong?" offers
  `[r]e-ask`, which shows the `[y/N]` question again; nothing is
  recorded until `ask_proposal` returns, so it is a loop there, and a
  `y` then writes in the same run. Not solved here: libgweather's `n`
  (run 63, the owner team handling it) was right, yet counts as `wrong`
  against promotion; one case so far, to decide when more appear.
- **Review's questions name their keys** (2026-11-27, Sebastien, at the
  review of run 63). "Does that bug cover this blockage? [y/n/s/q]" leaves
  `s` and `q` to guess, while the "What was wrong?" menus spell theirs
  out. Same keys, spelled out: `[y]es, [n]o, [s]kip, [q]uit`, and
  `[v]iew stage` on extraction items (`review._QUESTION`).
- **Review corrects one part of an extraction only** (2026-11-27,
  Sebastien, at the review of run 63: apache-arrow 26.0.1-1 on arm64).
  The excerpt stopped one line short of the unrecognised
  `pyproject.toml` option (6062, not 6062-6063) and the label said
  `compiler-error` for a build backend refusing its configuration
  (`configure-error`). `[e]xcerpt` keeps the answer's label unasked, and
  `[l]abel` its excerpt, so a wrong pair is recorded with one part in
  the free-text note. After correcting one part, ask whether the other
  is right ("Is the label `compiler-error` right? [y]es, [n]o") and ask
  for it on `n`; the annotation's part names the one picked first, or a
  new `both`.
- **Failure extraction alpha-2** (2026-11-27, Sebastien, the review of
  run 63; design journal #32). Three heuristic faults, one new answerer
  version (accuracy counts it apart):
  - *The `error:` catch-all labels everything `compiler-error`*: it
    matches `error:` in any case, so apache-arrow's `ERROR: Unrecognized
    options in pyproject.toml` and plpgsql-check's `Error: debian/control
    needs updating` were compiler errors. Keep it for the excerpt, label
    it `other`; `compiler-error` only for a compiler's diagnostic shape
    (`file:line:col: error:`, `fatal error:`, `internal compiler error`).
    apache-arrow's excerpt also stopped a line short: the option named
    on the next line.
  - *The command echo as excerpt*: geoalchemy2's `debian/rules
    override_dh_auto_test` (as libraw's in run 38), not the
    `OperationalError` that says why. Skip make's echo of a rules
    target, as the dh/dpkg wrapper lines are.
  - *Parallel make pushes the error out of the window*: xilinx-runtime's
    `config_reader.cpp:136:51: error:` sits 434 lines before the
    conclusion line, other jobs building on after it (`make -j8`), past
    `trim`'s 150. Search above the first `make[N]: *** ... Error` too.
- **Review's display** (2026-11-27, Sebastien, the review of run 63).
  The failing stage's last lines read as part of the answer (geoalchemy2:
  the right line was on screen, not in the excerpt): title them as
  context ("for context, not the answer"). A build record's state
  outside failed, dependency wait and builder fault shows as `other`:
  show Launchpad's own (baloo-widgets5: "Failed to upload" on six
  architectures, "Cancelled build" on riscv64).
- **`ftbfs`: a "new package" with old binaries in the release**
  (2026-11-27, Sebastien, the review of run 63; design journal #32).
  dxvk 3.1.1+ds-2's excuse has no old version and its source is not in
  the release pocket, so the case took it for a new package and, built
  on ppc64el, riscv64 and s390x, let it go as one that migrates without
  the rest. But each `missing build` line names binaries `(from
  2.7.1-2)` still in the release on amd64, arm64 and armhf, which
  britney waits for: a regression in effect, failing at meson since
  2026-11-26. Decide new package from the missing-build lines too; the
  excuse's linked LP: #2147987 then goes to the coverage check.
