-- Slice 4 (ticket 05): whether the STOP-WRITES file was seen during the
-- run, so the summary can flag it at the top. NULL for runs before this
-- step and for runs that did not finish.
ALTER TABLE run ADD COLUMN writes_stopped INTEGER CHECK (writes_stopped IN (0, 1));
