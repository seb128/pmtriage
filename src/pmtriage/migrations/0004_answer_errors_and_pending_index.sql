-- Slice 2 review: a check-failed answer must carry its validation errors,
-- as a non-empty JSON list of [type, loc] pairs (ticket 03); and the
-- "still pending" lookup must not scan every earlier case evaluation.

-- Rebuilt to change its CHECKs; any rows are copied and must meet them.
CREATE TABLE answer_new (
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
    -- Present exactly for a failed check: JSON list of [type, loc] pairs,
    -- type a string, loc a list of strings and integers (see the triggers).
    validation_errors TEXT,
    created_at TEXT NOT NULL,
    CHECK (unsure_source IS NOT NULL OR answer_hash IS NOT NULL),
    CHECK ((unsure_source IS 'check-failed') = (validation_errors IS NOT NULL)),
    CHECK (
        validation_errors IS NULL
        OR (
            json_valid(validation_errors)
            AND json_type(validation_errors) = 'array'
            AND json_array_length(validation_errors) > 0
        )
    )
);
-- CHECK cannot read json_each, so the pair shape is checked by triggers,
-- installed before the copy so copied rows are checked too. They follow
-- the table through the rename.
CREATE TRIGGER answer_errors_shape_insert BEFORE INSERT ON answer_new
WHEN NEW.validation_errors IS NOT NULL AND json_valid(NEW.validation_errors) AND (
    EXISTS (
        SELECT 1 FROM json_each(NEW.validation_errors) AS e
        WHERE e.type != 'array'
           OR json_array_length(e.value) != 2
           OR json_type(e.value, '$[0]') != 'text'
           OR json_type(e.value, '$[1]') != 'array'
    )
    OR EXISTS (
        SELECT 1 FROM json_each(NEW.validation_errors) AS e, json_each(e.value, '$[1]') AS l
        WHERE e.type = 'array' AND json_type(e.value, '$[1]') = 'array'
          AND l.type NOT IN ('text', 'integer')
    )
)
BEGIN SELECT RAISE(ABORT, 'validation_errors must be [type, loc] pairs'); END;

CREATE TRIGGER answer_errors_shape_update BEFORE UPDATE OF validation_errors ON answer_new
WHEN NEW.validation_errors IS NOT NULL AND json_valid(NEW.validation_errors) AND (
    EXISTS (
        SELECT 1 FROM json_each(NEW.validation_errors) AS e
        WHERE e.type != 'array'
           OR json_array_length(e.value) != 2
           OR json_type(e.value, '$[0]') != 'text'
           OR json_type(e.value, '$[1]') != 'array'
    )
    OR EXISTS (
        SELECT 1 FROM json_each(NEW.validation_errors) AS e, json_each(e.value, '$[1]') AS l
        WHERE e.type = 'array' AND json_type(e.value, '$[1]') = 'array'
          AND l.type NOT IN ('text', 'integer')
    )
)
BEGIN SELECT RAISE(ABORT, 'validation_errors must be [type, loc] pairs'); END;

-- Runs with foreign keys off (store.py), so dropping the old table keeps
-- annotations that link to its rows; the runner checks every foreign key
-- before committing.
INSERT INTO answer_new SELECT * FROM answer;
DROP TABLE answer;
ALTER TABLE answer_new RENAME TO answer;
CREATE INDEX answer_case_evaluation ON answer(case_evaluation_id);
CREATE INDEX answer_input ON answer(point, input_hash);

-- The pending lookup: earlier would-files for one (source, case).
CREATE INDEX package_evaluation_source_run ON package_evaluation(source, run_id);
CREATE INDEX case_evaluation_package_case_outcome
    ON case_evaluation(package_evaluation_id, case_name, outcome);
