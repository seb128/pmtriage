-- Slice 6 (tickets 03, 04): what recovery did with each pending filing
-- intent at run start, and what each run read back about its own bugs.

-- One row per pending filing intent recovery looked at, per run.
-- outcome: 'adopted' (the one matching bug is now the intent's),
-- 'finished' (the intent had its bug number; its follow-ups are done) or
-- 'blocked' (the key stays blocked; reason says why).
CREATE TABLE recovery (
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
    CHECK ((outcome = 'blocked') = (reason IS NOT NULL)),
    CHECK (outcome = 'blocked' OR bug IS NOT NULL)
);

-- One row per own bug pmtriage has not closed, per run: Launchpad's state
-- read back as a fact. Human actions are derived from it by comparison
-- (ticket 03). A failed read has no status and no tags.
CREATE TABLE own_bug_observation (
    run_id INTEGER NOT NULL REFERENCES run(id),
    own_bug_id INTEGER NOT NULL REFERENCES own_bug(id),
    read_failed INTEGER NOT NULL CHECK (read_failed IN (0, 1)),
    -- The status of the task pmtriage filed on; NULL if the bug has no
    -- task on the source any more.
    task_status TEXT,
    -- The bug's tags, as a JSON list.
    tags TEXT CHECK (tags IS NULL OR (json_valid(tags) AND json_type(tags) = 'array')),
    CHECK (read_failed = 0 OR (task_status IS NULL AND tags IS NULL)),
    CHECK (read_failed = 1 OR tags IS NOT NULL),
    PRIMARY KEY (run_id, own_bug_id)
);
