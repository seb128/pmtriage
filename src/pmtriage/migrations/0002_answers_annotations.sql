-- Slice 2 (ticket 03): interpretation answers, annotations, new-snapshot
-- counts on the run, and stored payloads made immutable.

ALTER TABLE run ADD COLUMN new_snapshots INTEGER;

-- One row per interpretation-point answer (filled from slice 3).
CREATE TABLE answer (
    id INTEGER PRIMARY KEY,
    case_evaluation_id INTEGER NOT NULL REFERENCES case_evaluation(id),
    point TEXT NOT NULL,
    input_hash TEXT NOT NULL REFERENCES snapshot(hash),
    answerer_kind TEXT NOT NULL CHECK (answerer_kind IN ('heuristic', 'model', 'human')),
    answerer_version TEXT NOT NULL,
    answer_hash TEXT REFERENCES snapshot(hash),
    -- Set only when the answer is unsure: the answerer declined, or its
    -- answer failed a check.
    unsure_source TEXT CHECK (unsure_source IN ('declined', 'check-failed')),
    -- For a failed check: JSON list of [type, loc] pairs.
    validation_errors TEXT,
    created_at TEXT NOT NULL,
    CHECK (unsure_source IS NOT NULL OR answer_hash IS NOT NULL),
    CHECK (validation_errors IS NULL OR unsure_source IS 'check-failed')
);
CREATE INDEX answer_case_evaluation ON answer(case_evaluation_id);
CREATE INDEX answer_input ON answer(point, input_hash);

-- Append-only judgements on an answer or a case evaluation; a correction
-- is a new row (filled from slice 7).
CREATE TABLE annotation (
    id INTEGER PRIMARY KEY,
    answer_id INTEGER REFERENCES answer(id),
    case_evaluation_id INTEGER REFERENCES case_evaluation(id),
    verdict TEXT NOT NULL CHECK (verdict IN ('right', 'wrong')),
    correct_answer_hash TEXT REFERENCES snapshot(hash),
    source TEXT NOT NULL,
    who TEXT NOT NULL,
    created_at TEXT NOT NULL,
    note TEXT,
    CHECK ((answer_id IS NULL) != (case_evaluation_id IS NULL))
);
CREATE INDEX annotation_answer ON annotation(answer_id);
CREATE INDEX annotation_case_evaluation ON annotation(case_evaluation_id);

CREATE TRIGGER annotation_no_update BEFORE UPDATE ON annotation
BEGIN SELECT RAISE(ABORT, 'annotations are append-only'); END;
CREATE TRIGGER annotation_no_delete BEFORE DELETE ON annotation
BEGIN SELECT RAISE(ABORT, 'annotations are append-only'); END;

CREATE TRIGGER snapshot_no_update BEFORE UPDATE ON snapshot
BEGIN SELECT RAISE(ABORT, 'stored payloads are never rewritten'); END;
CREATE TRIGGER snapshot_no_delete BEFORE DELETE ON snapshot
BEGIN SELECT RAISE(ABORT, 'stored payloads are never rewritten'); END;
