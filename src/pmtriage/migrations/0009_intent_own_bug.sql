-- Slice 5 (tickets 03, 04): intent rows around each Launchpad write, and
-- the record of the bugs pmtriage filed.

-- One row per Launchpad write, committed before the first call. For a
-- filing: the own-bug key, the full proposal, and the filed version and
-- condition, so that recovery (slice 6) can write the own-bug row from
-- the intent alone. The bug number is
-- committed as soon as the create returns, each follow-up write as a
-- step; state becomes 'done' with the own-bug row, in one transaction.
CREATE TABLE intent (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES run(id),
    kind TEXT NOT NULL CHECK (kind IN ('file', 'close', 'update-own', 'update-other')),
    state TEXT NOT NULL CHECK (state IN ('pending', 'done')),
    -- The own-bug key; a write to a bug pmtriage did not file has none.
    source TEXT,
    case_name TEXT,
    blockage_start TEXT,
    proposal_hash TEXT NOT NULL REFERENCES snapshot(hash),
    filed_version TEXT,
    condition_hash TEXT REFERENCES snapshot(hash),
    created_at TEXT NOT NULL,
    bug INTEGER,
    finished_at TEXT,
    CHECK ((state = 'done') = (finished_at IS NOT NULL)),
    CHECK (state = 'pending' OR bug IS NOT NULL),
    CHECK (kind != 'file' OR (
        source IS NOT NULL AND case_name IS NOT NULL AND blockage_start IS NOT NULL
        AND filed_version IS NOT NULL AND condition_hash IS NOT NULL
    ))
);
CREATE INDEX intent_key ON intent(source, case_name, blockage_start, state);

-- Each follow-up write (a subscription; an assignee later), once it returned.
CREATE TABLE intent_step (
    intent_id INTEGER NOT NULL REFERENCES intent(id),
    step TEXT NOT NULL,
    done_at TEXT NOT NULL,
    PRIMARY KEY (intent_id, step)
);

-- One row per bug pmtriage filed (ticket 03's own-bug record).
CREATE TABLE own_bug (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    case_name TEXT NOT NULL,
    blockage_start TEXT NOT NULL,
    bug INTEGER NOT NULL UNIQUE,
    -- Launchpad gives a task no id: its API link (target and bug) is it.
    task_link TEXT NOT NULL,
    filed_version TEXT NOT NULL,
    condition_hash TEXT NOT NULL REFERENCES snapshot(hash),
    filed_in_run INTEGER NOT NULL REFERENCES run(id),
    intent_id INTEGER NOT NULL UNIQUE REFERENCES intent(id),
    filed_at TEXT NOT NULL,
    -- The condition the latest update comment described (slice 18).
    last_commented_hash TEXT REFERENCES snapshot(hash),
    -- Set when pmtriage closes the bug (slice 17).
    closed_at TEXT,
    closed_status TEXT,
    -- Sticky flags derived by comparison with Launchpad (slices 6, 17).
    human_reopened INTEGER NOT NULL DEFAULT 0 CHECK (human_reopened IN (0, 1)),
    management_ended INTEGER NOT NULL DEFAULT 0 CHECK (management_ended IN (0, 1)),
    CHECK ((closed_at IS NULL) = (closed_status IS NULL))
);
-- The own-bug key: at most one open pmtriage bug per (source, case,
-- blockage start).
CREATE UNIQUE INDEX own_bug_open_key ON own_bug(source, case_name, blockage_start)
    WHERE closed_at IS NULL;
