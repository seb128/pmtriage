-- Slice 6 review (tickets 03, 04): the sticky "management ended" flag as
-- it stood after each read-back, so a run's summary says what that run
-- knew, and a tag put back later does not clear it. NULL on rows from
-- before this migration: read then from the row's own tags.
ALTER TABLE own_bug_observation ADD COLUMN management_ended INTEGER
    CHECK (management_ended IS NULL OR management_ended IN (0, 1));
