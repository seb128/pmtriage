-- Slice 8: the sources a --package run asked for, so that a summary read
-- later can say which of them were not in -proposed. A JSON list of names;
-- NULL for a run over all of -proposed, and for runs recorded before.
ALTER TABLE run ADD COLUMN packages TEXT
    CHECK (packages IS NULL OR (
        json_valid(packages) AND json_type(packages) = 'array'
        AND json_array_length(packages) > 0
    ));
