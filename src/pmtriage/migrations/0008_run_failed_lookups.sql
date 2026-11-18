-- Slice 4 review (ticket 05): lookups made once per run (the team
-- mapping) whose failure must be counted even when no case needed them.
-- A JSON list of lookup names; NULL when none failed.
ALTER TABLE run ADD COLUMN failed_lookups TEXT
    CHECK (failed_lookups IS NULL OR (
        json_valid(failed_lookups) AND json_type(failed_lookups) = 'array'
        AND json_array_length(failed_lookups) > 0
    ));
