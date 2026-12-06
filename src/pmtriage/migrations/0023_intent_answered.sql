-- Backlog "Filings a crash left without a case evaluation" (slice 16
-- review; Ctrl-C review of b008c4a). The case evaluation that records an
-- interactive answer is written only after the writer returns, so a crash
-- or interrupt after the person's `y` (before the bug is created, during
-- its follow-up writes, or during a close's or update's writes) never
-- records it: a person is never asked again once they say `n`, and no
-- intent is committed for it, so an intent's answer is always `yes`.
-- Stored on the intent instead, before any write, it survives a crash or
-- Ctrl-C the same way the intent's steps do.
ALTER TABLE intent ADD COLUMN answered TEXT CHECK (answered IN ('yes', 'no'));

-- Every intent committed in an interactive run already was that `yes`
-- (nothing commits an intent on `n`): backfilled the same way migration
-- 0017 backfilled case_evaluation.answered for runs before that step.
UPDATE intent SET answered = 'yes'
WHERE answered IS NULL AND run_id IN (SELECT id FROM run WHERE mode = 'interactive');
