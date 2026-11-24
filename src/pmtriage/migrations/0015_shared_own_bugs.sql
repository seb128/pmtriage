-- Slice 13a (ticket 04, amended 2026-11-23): an own bug may be shared by
-- several blocked packages. Its key is one non-null text, so that the
-- unique index on open own bugs holds whatever the shape (SQLite lets
-- NULLs through a unique index), as store.OwnBugKey.text writes it:
--   ["package", case, source, blockage start]   one bug per package
--   ["shared", case, shared key]                one bug per subject (a MIR's
--                                               dependency source)
-- Its tasks are rows of their own: one per package, the filing package's
-- with its blockage start, a later blocked package's with its own, a task
-- that blocks nothing (a MIR's dependency) with none.
-- SQLite cannot add a NOT NULL column without a default: own_bug is
-- rebuilt, its rows kept.

CREATE TABLE own_bug_new (
    id INTEGER PRIMARY KEY,
    own_key TEXT NOT NULL CHECK (json_valid(own_key) AND json_type(own_key) = 'array'),
    -- The package filed on, and its blockage start, whatever the key.
    source TEXT NOT NULL,
    case_name TEXT NOT NULL,
    blockage_start TEXT NOT NULL,
    bug INTEGER NOT NULL UNIQUE,
    filed_version TEXT NOT NULL,
    condition_hash TEXT NOT NULL REFERENCES snapshot(hash),
    filed_in_run INTEGER NOT NULL REFERENCES run(id),
    intent_id INTEGER NOT NULL UNIQUE REFERENCES intent(id),
    filed_at TEXT NOT NULL,
    last_commented_hash TEXT REFERENCES snapshot(hash),
    closed_at TEXT,
    closed_status TEXT,
    human_reopened INTEGER NOT NULL DEFAULT 0 CHECK (human_reopened IN (0, 1)),
    management_ended INTEGER NOT NULL DEFAULT 0 CHECK (management_ended IN (0, 1)),
    CHECK ((closed_at IS NULL) = (closed_status IS NULL))
);

-- New MIR requirement's bugs were one per dependency source already
-- (slice 13, Condition.shared_key), from the filed condition.
INSERT INTO own_bug_new (
    id, own_key, source, case_name, blockage_start, bug, filed_version,
    condition_hash, filed_in_run, intent_id, filed_at, last_commented_hash, closed_at,
    closed_status, human_reopened, management_ended
)
SELECT b.id,
       CASE WHEN b.case_name = 'mir-requirement'
            THEN json_array('shared', b.case_name, json_extract(s.payload, '$.dependency_source'))
            ELSE json_array('package', b.case_name, b.source, b.blockage_start) END,
       b.source, b.case_name, b.blockage_start, b.bug, b.filed_version,
       b.condition_hash, b.filed_in_run, b.intent_id, b.filed_at, b.last_commented_hash,
       b.closed_at, b.closed_status, b.human_reopened, b.management_ended
FROM own_bug b JOIN snapshot s ON s.hash = b.condition_hash;

CREATE TABLE own_bug_task (
    id INTEGER PRIMARY KEY,
    own_bug_id INTEGER NOT NULL REFERENCES own_bug_new(id),
    package TEXT NOT NULL,
    -- Launchpad gives a task no id: its API link (target and bug) is it.
    task_link TEXT NOT NULL,
    -- The blockage start of the package the task is for; NULL for a task
    -- that blocks nothing.
    blockage_start TEXT,
    -- The intent that added it: the filing, or a later update-own.
    intent_id INTEGER NOT NULL REFERENCES intent(id),
    added_at TEXT NOT NULL,
    UNIQUE (own_bug_id, package)
);
INSERT INTO own_bug_task (own_bug_id, package, task_link, blockage_start, intent_id, added_at)
    SELECT id, source, task_link, blockage_start, intent_id, filed_at FROM own_bug;
-- A MIR bug's dependency task, from its recorded step: Launchpad links a
-- task by its target, so it is the filed task's link with the package
-- changed.
INSERT INTO own_bug_task (own_bug_id, package, task_link, blockage_start, intent_id, added_at)
    SELECT b.id, json_extract(s.payload, '$.dependency_source'),
           replace(b.task_link, '/+source/' || b.source || '/+bug/',
                   '/+source/' || json_extract(s.payload, '$.dependency_source') || '/+bug/'),
           NULL, b.intent_id, b.filed_at
    FROM own_bug b JOIN snapshot s ON s.hash = b.condition_hash
    WHERE b.case_name = 'mir-requirement' AND EXISTS (
        SELECT 1 FROM intent_step st WHERE st.intent_id = b.intent_id
          AND st.step = 'add-task:' || json_extract(s.payload, '$.dependency_source')
    );

DROP INDEX own_bug_open_key;
DROP TABLE own_bug;
ALTER TABLE own_bug_new RENAME TO own_bug;
CREATE UNIQUE INDEX own_bug_open_key ON own_bug(own_key) WHERE closed_at IS NULL;

-- A filing intent carries the key it is filed for; an update-other has none.
ALTER TABLE intent ADD COLUMN own_key TEXT
    CHECK (own_key IS NULL OR (json_valid(own_key) AND json_type(own_key) = 'array'));
UPDATE intent SET own_key = (
    SELECT CASE WHEN intent.case_name = 'mir-requirement'
                THEN json_array('shared', intent.case_name,
                                json_extract(s.payload, '$.dependency_source'))
                ELSE json_array('package', intent.case_name, intent.source,
                                intent.blockage_start) END
    FROM snapshot s WHERE s.hash = intent.condition_hash
) WHERE kind = 'file';
CREATE INDEX intent_own_key ON intent(own_key, state);

-- Each run's read-back of an own bug's tasks, one row per task on record:
-- its status, NULL if the bug has no such task any more. Nothing is
-- recorded for a failed read. The bug-level row keeps the tags and the
-- sticky flag; its single task status moves here, on the filed task.
CREATE TABLE own_bug_task_observation (
    run_id INTEGER NOT NULL REFERENCES run(id),
    own_bug_task_id INTEGER NOT NULL REFERENCES own_bug_task(id),
    status TEXT,
    PRIMARY KEY (run_id, own_bug_task_id)
);
INSERT INTO own_bug_task_observation (run_id, own_bug_task_id, status)
    SELECT o.run_id, t.id, o.task_status
    FROM own_bug_observation o
    JOIN own_bug b ON b.id = o.own_bug_id
    JOIN own_bug_task t ON t.own_bug_id = b.id AND t.package = b.source
    WHERE o.read_failed = 0;

CREATE TABLE own_bug_observation_new (
    run_id INTEGER NOT NULL REFERENCES run(id),
    own_bug_id INTEGER NOT NULL REFERENCES own_bug(id),
    read_failed INTEGER NOT NULL CHECK (read_failed IN (0, 1)),
    -- The bug's tags, as a JSON list.
    tags TEXT CHECK (tags IS NULL OR (json_valid(tags) AND json_type(tags) = 'array')),
    management_ended INTEGER NOT NULL DEFAULT 0 CHECK (management_ended IN (0, 1)),
    CHECK (read_failed = 0 OR tags IS NULL),
    CHECK (read_failed = 1 OR tags IS NOT NULL),
    PRIMARY KEY (run_id, own_bug_id)
);
INSERT INTO own_bug_observation_new (run_id, own_bug_id, read_failed, tags, management_ended)
    SELECT run_id, own_bug_id, read_failed, tags, management_ended FROM own_bug_observation;
DROP TABLE own_bug_observation;
ALTER TABLE own_bug_observation_new RENAME TO own_bug_observation;

-- What a case evaluation is about when its case gives a package several
-- results (Condition.shared_key: a MIR's dependency source); NULL for one
-- result per package. "Still pending" compares it, so a second MIR
-- proposed later is new beside the first.
ALTER TABLE case_evaluation ADD COLUMN subject TEXT;
UPDATE case_evaluation SET subject = (
    SELECT json_extract(s.payload, '$.dependency_source') FROM snapshot s
    WHERE s.hash = case_evaluation.condition_hash
) WHERE case_name = 'mir-requirement' AND condition_hash IS NOT NULL;
