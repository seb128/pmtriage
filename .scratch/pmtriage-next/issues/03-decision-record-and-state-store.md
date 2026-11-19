# Decision record and state store

Type: grilling
Stage: 1
Status: resolved

## Question

What does pmtriage remember, and where? Covers: how an item is identified (source, version, case), what is recorded per run, per decision and per filed bug, what input snapshot is kept so a decision can be replayed, and whether state lives in files or SQLite. Must leave room for the stage-2 capture record (prompt version, model, raw reply) without rework.

## Comments

- 2026-11-09: [Tracing and evaluation options](08-tracing-and-evaluation-options.md)
  recommends SQLite over JSONL and gives a field list for the decision row
  and a separate append-only labels table. The [Reuse audit](06-reuse-audit.md)
  found `metrics.py` usable as a run log but not as a decision record.
- 2026-11-11, from [Dedupe and bug lifecycle](04-dedupe-and-bug-lifecycle.md):
  per filed bug, record its case, source, blockage start and filing
  condition, and whether pmtriage closed it (to detect a human reopen) or a
  human closed it (suppresses refiling until the blockage start changes).
- 2026-11-11, inputs from Sebastien's Pydantic lessons (checked against
  Pydantic 2.12.5 and the old system's 147 `action.yaml` files), reviewed
  with him:
  - **One class per record**, the single definition of its shape. The old
    contract lived in three places that disagreed (`subscriber` versus
    `subscribers`; `debdiff-path` accepted in two places).
  - **Unknown keys**: Pydantic's default drops them silently; over the old
    data a naive model would have lost `subscribers` on 53 of 70 file-bugs.
    For stored records, `extra="forbid"` alone is not the answer: deleting
    a field would make every old row fail to load. To decide here: a
    schema version on each stored record and a migration rule.
  - **Which source an unsure came from** (the implementation declined, or
    the answer failed a check), and for a failed check the validation
    errors as `(type, loc)` pairs, so evaluations can count failures by
    kind. The old system used `op: unknown` for both, which hid 20
    unparseable replies among honest verdicts.
- 2026-11-11, decided: **one SQLite database** (stdlib `sqlite3`) holds
  both operational state (own-bug records and everything writes depend
  on) and history (runs, decisions, input snapshots). Large inputs such as
  build logs live beside it as files named by content hash, referenced
  from rows. Rejected: files only (no atomic record around a Launchpad
  write) and SQLite plus JSONL (two formats, two migration stories). The
  store is durable, unlike the old `reports/`; backup goes to Deployment.
- 2026-11-11, decided: **every Launchpad write is bracketed by an intent
  row**. Before the call, commit an intent (for a filing: own-bug key and
  the full validated proposal, state `pending`); commit the bug number as
  soon as the create returns, then each follow-up write (tags,
  subscription). At run start, a `pending` filing intent with no bug
  number blocks its key; pmtriage searches `ubuntu/+source/<pkg>` for bugs
  reported by its own account since the intent time: exactly one match is
  adopted and finished, otherwise the key stays blocked and is listed in
  the run summary. Closes and comments use the same intent rows; their
  recovery re-checks the bug's state. Rejected: write-then-record
  (duplicate after a crash) and a key marker in the description (recovery
  would read Launchpad text back).
- 2026-11-11, decided: **four record levels, written every run for every
  package in proposed**, matched or not: run (pipeline commit, config
  hash, times, counts), package evaluation (source, candidate version,
  facts), case evaluation (match, outcome `filed` / `would-file` /
  `report-only` with reason / `covered` with bug / `lookup-failed` /
  `not-matched`, proposal if any), interpretation answer (input, answer,
  answerer and version, unsure source, validation errors as
  `(type, loc)`). Snapshots are stored by content hash, so unchanged
  packages add rows, not bytes. Recording only matches was rejected: it
  cannot explain a missed filing and starves the random sample.
- 2026-11-11, decided: **snapshots are typed facts per package and each
  interpretation point's typed input**; raw text is kept only where a
  point reads it (build logs, hash-named files). Raw Launchpad, excuses
  and BTS responses are not stored; parser regressions stay the job of
  the curated `corpus/` fixtures. Accepted cost: a fact the parser
  dropped cannot be recovered from the store.
- 2026-11-11, decided: **migration rule**. Tables: `PRAGMA user_version`
  and numbered forward-only migrations run at startup in a transaction;
  the service refuses a database newer than its code. Payloads (facts,
  inputs, answers, proposals): each row stores class name and schema
  version; new writes use the current class with `extra="forbid"`; stored
  payloads are never rewritten; reading an old one runs an upgrade chain
  (v1→v2→…) then validates with the current class; removing or renaming a
  field is a version bump with an explicit upgrade step. Replay uses the
  upgraded payload; the original stays readable. A test loads one stored
  example per old version. Rewriting payloads in place was rejected (loses
  the exact input; a bad migration corrupts history).
- 2026-11-11, decided: **own-bug record**, one row per filed bug: source,
  case, blockage start (the key, unique among rows not closed); bug number
  and task id; filed version and filing condition (typed payload per
  case); filed-in run and intent id; last condition commented; closed by
  pmtriage at / with status; sticky `human reopened`; sticky `management
  ended`. Launchpad's current state is re-read each run as a fact, and
  human actions are derived by comparison: a closed status pmtriage did
  not set is a human close (suppresses refiling for that key); an open
  bug pmtriage closed sets `human reopened`; a removed case tag sets
  `management ended`. Reading the bug activity log was rejected (an extra
  call per bug, free-form parsing).
- 2026-11-11, decided (on Sebastien's challenge): the after-the-fact
  judgement on an interpretation answer is an **annotation**, not a
  "label" as the research called it; **label** keeps its decided meaning,
  the failure kind in a failure-extraction answer. Both in `GLOSSARY.md`.
- 2026-11-11, decided: **stage-2 room and annotations**. The
  interpretation answer row carries point, input hash, answerer kind
  (`heuristic` / `model` / `human`) and version, answer, unsure source and
  validation errors, so a model answer is another answerer kind. A
  model-call table (zero or more per answer, OpenTelemetry GenAI names
  where one exists) arrives by migration in stage 2; answer reuse on a
  matching input hash is decided there (the alpha always recomputes). An
  append-only **annotations** table exists from the alpha: the answer (or
  case evaluation) judged, right or wrong, optional correct answer as a
  typed payload of the point's answer class, source (`human-reviewed`,
  `fix-released`, …), who, when, note. A correction is a new row.
- 2026-11-11, decided: the map's **Evaluation set** fog gains a stage-1
  part: a minimal human annotation path for the alpha (sampled answers
  from a run, a way to record annotations), so the regex heuristic gets a
  first accuracy figure.
- 2026-11-11, decided: **one run at a time**: a run holds an exclusive
  lock for its whole length; a run started while another is going exits
  and logs the skip. SQLite runs in WAL mode so read-only tools and
  annotation writes work during a run. Backups must include the `-wal`
  file or use SQLite's backup command; lock mechanism and cadence are
  Deployment's.
- 2026-11-18, from slice 2's second review, for Deployment: (1) one code
  version at a time against a store: an opener that finds the store
  current takes no lock, so older code running across a deploy that adds
  a migration can fail on the new schema; stop pmtriage processes before
  such a deploy. (2) The state directory must stay writable even for
  read-only views (WAL creates `-wal` and `-shm` on open); read-only
  backup copies are read with the `sqlite3` tool, not `pmtriage`. Both
  are written at the top of `src/pmtriage/store.py`.
- 2026-11-19, from slice 5 (anonymous probe of a bug's tasks): Launchpad
  gives a bug task no id; its API link (`…/devel/<target>/+bug/<n>`)
  identifies it. The own-bug record's "task id" is stored as `task_link`,
  read from the created bug. The filing intent also carries the filed
  version and condition, so that recovery can write the own-bug row from
  the intent alone.

## Answer

Resolved 2026-11-11 with Sebastien. Detail is in the Comments above.

| Topic | Decision |
|---|---|
| Store | one SQLite database for operational state and history; build logs beside it as content-hash-named files |
| Writes | every Launchpad write bracketed by an intent row; a `pending` filing with no bug number blocks its key; recovery adopts exactly one matching bug by pmtriage's account, else run summary |
| Record levels | run → package evaluation → case evaluation → interpretation answer, every run, every package, matched or not |
| Snapshots | typed facts per package and typed interpretation inputs, plus logs; no raw responses (`corpus/` covers parsers) |
| Migration | tables: `user_version` + forward-only migrations; payloads: class and schema version stored, never rewritten, read through an upgrade chain, `extra="forbid"` on new writes |
| Own-bug record | key, bug number and task, filed version and filing condition, intent link, last condition commented, closed-by-pmtriage; sticky `human reopened` and `management ended`; human actions derived by comparison with Launchpad |
| Stage-2 room | answer row carries answerer kind and version; model-call table by migration in stage 2; answer reuse decided there |
| Annotations | append-only table from the alpha; "annotation" versus "label" in `GLOSSARY.md` |
| Concurrency | one run at a time under a lock; WAL mode for readers and annotation writes |

**Handed on**: Capture record details (stage 2) narrows to model-call
columns, size, retention and answer reuse. Deployment gets backup
(including the `-wal` file), the lock mechanism and retention. The
Evaluation set fog gains a stage-1 annotation path (sketch discussed: a
sample command writing a TOML/JSON review file, an annotate command
validating it; or interactive). Dry-run "would file" against the own-bug
key stays with
[Write safeguards and policy configuration](05-write-safeguards-and-policy-configuration.md).
No ADR.
