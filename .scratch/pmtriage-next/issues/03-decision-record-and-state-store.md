# Decision record and state store

Type: grilling
Stage: 1
Status: claimed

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
