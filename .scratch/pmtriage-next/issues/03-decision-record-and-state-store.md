# Decision record and state store

Type: grilling
Stage: 1
Status: open

## Question

What does pmtriage remember, and where? Covers: how an item is identified (source, version, case), what is recorded per run, per decision and per filed bug, what input snapshot is kept so a decision can be replayed, and whether state lives in files or SQLite. Must leave room for the stage-2 capture record (prompt version, model, raw reply) without rework.
