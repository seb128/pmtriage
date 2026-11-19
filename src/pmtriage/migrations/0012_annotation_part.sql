-- Slice 7 (ticket 10): which part of a proposal a `wrong` annotation says
-- was wrong, as the interactive `n` key chose it, so that `c` (case) and
-- `o` (other) on the same case evaluation, or `e` (excerpt) and `l` (label)
-- on the same failure-extraction answer, are counted apart. NULL on a
-- `right` annotation.
ALTER TABLE annotation ADD COLUMN part TEXT
    CHECK (part IN ('case', 'coverage', 'excerpt', 'label', 'other'));
