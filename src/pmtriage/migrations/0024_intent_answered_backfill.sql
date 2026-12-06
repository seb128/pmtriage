-- Review (2026-12-06, Kimi): 0023's backfill, added after 0023 had
-- already landed, never ran on a store that had already applied it (a
-- migration is forward-only, chosen by PRAGMA user_version alone). A
-- migration of its own, so every store reaches it regardless of when it
-- upgraded past 0023.
--
-- Every intent committed in an interactive run already was that `yes`
-- (nothing commits an intent on `n`): backfilled the same way migration
-- 0017 backfilled case_evaluation.answered for runs before that step.
UPDATE intent SET answered = 'yes'
WHERE answered IS NULL AND run_id IN (SELECT id FROM run WHERE mode = 'interactive');
