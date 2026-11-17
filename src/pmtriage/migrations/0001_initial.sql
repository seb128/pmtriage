-- Slice 1: runs, package and case evaluations, payload snapshots (ticket 03).

CREATE TABLE run (
    id INTEGER PRIMARY KEY,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    mode TEXT NOT NULL,
    excuses_generated TEXT NOT NULL,
    devel_series TEXT NOT NULL,
    pipeline_commit TEXT NOT NULL,
    config_hash TEXT NOT NULL,
    partial INTEGER NOT NULL,
    packages_evaluated INTEGER,
    launchpad_writes INTEGER
);

-- Payloads (facts, conditions, proposals) by content hash, never rewritten.
CREATE TABLE snapshot (
    hash TEXT PRIMARY KEY,
    class_name TEXT NOT NULL,
    schema_version INTEGER NOT NULL,
    payload TEXT NOT NULL
);

CREATE TABLE package_evaluation (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES run(id),
    source TEXT NOT NULL,
    new_version TEXT NOT NULL,
    facts_hash TEXT NOT NULL REFERENCES snapshot(hash)
);
CREATE INDEX package_evaluation_run ON package_evaluation(run_id);

CREATE TABLE case_evaluation (
    id INTEGER PRIMARY KEY,
    package_evaluation_id INTEGER NOT NULL REFERENCES package_evaluation(id),
    case_name TEXT NOT NULL,
    outcome TEXT NOT NULL,
    reason TEXT,
    detail TEXT,
    condition_hash TEXT REFERENCES snapshot(hash),
    proposal_hash TEXT REFERENCES snapshot(hash)
);
CREATE INDEX case_evaluation_package ON case_evaluation(package_evaluation_id);
