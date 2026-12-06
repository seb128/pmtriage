-- Backlog "Filings a crash left without a case evaluation" (slice 16
-- review; Ctrl-C review of b008c4a). The case evaluation that records an
-- interactive answer is written only after the writer returns, so a crash
-- or interrupt after the person's `y` or `n` (before the bug is created,
-- during its follow-up writes, or during a close's or update's writes)
-- never records it. Stored on the intent instead, before any write, it
-- survives a crash or Ctrl-C the same way the intent's steps do.
ALTER TABLE intent ADD COLUMN answered TEXT CHECK (answered IN ('yes', 'no'));
