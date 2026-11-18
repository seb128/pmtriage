-- Slice 3 (tickets 03, 04): what "is it already reported" read for a
-- case evaluation.

-- When the package's current blockage began; part of the would-file key.
ALTER TABLE case_evaluation ADD COLUMN blockage_start TEXT;
-- The Coverage payload: candidate bugs, measure-only hits, failed lookups.
ALTER TABLE case_evaluation ADD COLUMN coverage_hash TEXT REFERENCES snapshot(hash);
-- Every lookup that failed for this case (rule and dedupe), as a JSON list
-- of lookup names; NULL when none failed.
ALTER TABLE case_evaluation ADD COLUMN failed_lookups TEXT
    CHECK (failed_lookups IS NULL OR (
        json_valid(failed_lookups) AND json_type(failed_lookups) = 'array'
        AND json_array_length(failed_lookups) > 0
    ));
-- The bug behind the outcome: the covering bug for 'covered', the first
-- unsure candidate for a report-only 'unsure'.
ALTER TABLE case_evaluation ADD COLUMN bug INTEGER;
