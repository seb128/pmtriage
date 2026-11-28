-- Slice 17 (tickets 03, 04, 05, 13): pmtriage closes its own bugs, one
-- task at a time (ticket 04, amended 2026-11-23: close targets are per
-- task). own_bug.closed_at is set once every task on record is closed.

-- The close pmtriage made on a task, and the sticky flag a person
-- reopening it sets: a task pmtriage closed and a person reopened is never
-- closed again (ticket 04).
ALTER TABLE own_bug_task ADD COLUMN closed_at TEXT;
ALTER TABLE own_bug_task ADD COLUMN closed_in_run INTEGER REFERENCES run(id);
ALTER TABLE own_bug_task ADD COLUMN closed_status TEXT
    CHECK (closed_status IS NULL OR closed_status IN ('Fix Released', 'Invalid'));
ALTER TABLE own_bug_task ADD COLUMN human_reopened INTEGER NOT NULL DEFAULT 0
    CHECK (human_reopened IN (0, 1));

-- One row per own-bug task the run checked for a close: what it found and
-- what it did. outcome:
--   'closed', 'would-close'  fix evidence, written or not (reason says why
--                            not: dry-run, cap-exceeded, stopped, declined);
--   'report-only'            evidence, but no close may be made (reason:
--                            no-policy-row, human-reopened, intent-pending,
--                            write-failed, ...);
--   'still-holds'            no evidence, the case still matches;
--   'condition-gone'         no evidence, and the case no longer matches;
--   'lookup-failed'          a read the evidence needs failed.
CREATE TABLE close_evaluation (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES run(id),
    own_bug_task_id INTEGER NOT NULL REFERENCES own_bug_task(id),
    outcome TEXT NOT NULL CHECK (outcome IN (
        'closed', 'would-close', 'report-only', 'still-holds', 'condition-gone', 'lookup-failed'
    )),
    reason TEXT,
    -- The status and the evidence comment, when there is evidence.
    status TEXT CHECK (status IS NULL OR status IN ('Fix Released', 'Invalid')),
    comment TEXT,
    failed_lookups TEXT CHECK (failed_lookups IS NULL OR (
        json_valid(failed_lookups) AND json_type(failed_lookups) = 'array'
    )),
    answered TEXT CHECK (answered IN ('yes', 'no')),
    created_at TEXT NOT NULL,
    CHECK ((status IS NULL) = (comment IS NULL))
);
CREATE INDEX close_evaluation_run ON close_evaluation(run_id);
