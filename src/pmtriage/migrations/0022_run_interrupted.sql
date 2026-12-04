-- Journal #35: when a run was interrupted (Ctrl-C, or end of input at a
-- prompt), with finished_at left NULL so that sources it never reached are
-- not called absent from -proposed. Both NULL: the run crashed or is going.
ALTER TABLE run ADD COLUMN interrupted_at TEXT;
