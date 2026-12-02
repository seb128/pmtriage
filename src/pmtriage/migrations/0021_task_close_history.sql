-- Slice 18a (review): each close pmtriage made on an own-bug task, kept
-- when a later blockage reopens the task, so an earlier run's read-back
-- still tells pmtriage's close from a person's. own_bug_task's close
-- columns are the task's current state; this table is their history.
CREATE TABLE own_bug_task_close (
    id INTEGER PRIMARY KEY,
    own_bug_task_id INTEGER NOT NULL REFERENCES own_bug_task(id),
    closed_in_run INTEGER NOT NULL REFERENCES run(id),
    closed_at TEXT NOT NULL,
    closed_status TEXT NOT NULL CHECK (closed_status IN ('Fix Released', 'Invalid')),
    -- The run whose update-own reopened the task for a later blockage.
    reopened_in_run INTEGER REFERENCES run(id)
);
CREATE INDEX own_bug_task_close_task ON own_bug_task_close(own_bug_task_id);
INSERT INTO own_bug_task_close (own_bug_task_id, closed_in_run, closed_at, closed_status)
    SELECT id, closed_in_run, closed_at, closed_status FROM own_bug_task
    WHERE closed_in_run IS NOT NULL;
