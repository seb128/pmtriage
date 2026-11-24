-- Slice 13 (ticket 05): a recovery that finishes may say why it made no
-- further edit: a person closed the package's task (task-closed) or the
-- MIR's (bug-closed) since the crash. A blocked one still always says why.
-- SQLite cannot change a CHECK: the table is rebuilt, its rows kept.
CREATE TABLE recovery_new (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES run(id),
    intent_id INTEGER NOT NULL REFERENCES intent(id),
    outcome TEXT NOT NULL CHECK (outcome IN ('adopted', 'finished', 'blocked')),
    reason TEXT,
    bug INTEGER,
    -- The bugs the search found, as a JSON list; NULL when none was made.
    matches TEXT CHECK (matches IS NULL OR (
        json_valid(matches) AND json_type(matches) = 'array'
    )),
    CHECK (outcome <> 'blocked' OR reason IS NOT NULL),
    CHECK (outcome = 'blocked' OR bug IS NOT NULL)
);
INSERT INTO recovery_new (id, run_id, intent_id, outcome, reason, bug, matches)
    SELECT id, run_id, intent_id, outcome, reason, bug, matches FROM recovery;
DROP TABLE recovery;
ALTER TABLE recovery_new RENAME TO recovery;
