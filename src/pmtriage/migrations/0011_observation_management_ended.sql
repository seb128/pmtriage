-- Slice 6 review (tickets 03, 04): the sticky "management ended" flag as
-- it stood after each read-back, so a run's summary says what that run
-- knew, and a tag put back later does not clear it.
ALTER TABLE own_bug_observation ADD COLUMN management_ended INTEGER NOT NULL DEFAULT 0
    CHECK (management_ended IN (0, 1));

-- Rows from before this step: ended if this read or any earlier read of
-- the same bug that succeeded lacked the case tag. The case tag is the
-- case name, as tags.CASE_TAG maps every case when this step was written.
UPDATE own_bug_observation AS o SET management_ended = EXISTS (
    SELECT 1 FROM own_bug_observation p JOIN own_bug b ON b.id = p.own_bug_id
    WHERE p.own_bug_id = o.own_bug_id AND p.run_id <= o.run_id AND p.read_failed = 0
      AND NOT EXISTS (SELECT 1 FROM json_each(p.tags) WHERE value = b.case_name)
);
