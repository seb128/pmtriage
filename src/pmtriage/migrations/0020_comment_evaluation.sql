-- Slice 18 (tickets 03, 04, 05): update comments on pmtriage's own bugs.
-- One row per own-bug task whose condition changed materially since it
-- was last described (a new version in the same blockage, a changed
-- architecture set): what the run did about it. outcome:
--   'commented', 'would-comment'  the comment, written or not (reason says
--                                 why not: dry-run, cap-exceeded, stopped,
--                                 declined);
--   'report-only'                 no comment may be made (reason:
--                                 builds-pending, no-policy-row,
--                                 management-ended, intent-pending, ...);
--   'lookup-failed'               a read the comment needs failed.
-- human_closed: the task is closed and pmtriage did not close it ("human
-- said fixed, still failing"); the comment leaves its status alone.
CREATE TABLE comment_evaluation (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES run(id),
    own_bug_task_id INTEGER NOT NULL REFERENCES own_bug_task(id),
    outcome TEXT NOT NULL CHECK (outcome IN (
        'commented', 'would-comment', 'report-only', 'lookup-failed'
    )),
    reason TEXT,
    comment TEXT NOT NULL,
    human_closed INTEGER NOT NULL CHECK (human_closed IN (0, 1)),
    failed_lookups TEXT CHECK (failed_lookups IS NULL OR (
        json_valid(failed_lookups) AND json_type(failed_lookups) = 'array'
    )),
    answered TEXT CHECK (answered IN ('yes', 'no')),
    note TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX comment_evaluation_run ON comment_evaluation(run_id);
