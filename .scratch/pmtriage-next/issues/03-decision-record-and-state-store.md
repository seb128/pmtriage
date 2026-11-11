# Decision record and state store

Type: grilling
Stage: 1
Status: open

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
