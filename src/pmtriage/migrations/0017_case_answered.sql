-- Slice 16 (tickets 05, 10): what the person answered at an interactive
-- prompt for this case evaluation, `yes` or `no`, whatever then happened
-- to the write (held back by the stop file, a failed read, a bug re-read).
-- NULL when nobody was asked. The promotion report counts y/n from it.
ALTER TABLE case_evaluation ADD COLUMN answered TEXT CHECK (answered IN ('yes', 'no'));

-- Runs before this step: every prompted evaluation ended written, failed
-- to write, or declined (checked on the real store, runs 26 and 38).
UPDATE case_evaluation SET answered = CASE
    WHEN outcome IN ('filed', 'updated') OR reason = 'write-failed' THEN 'yes'
    WHEN reason = 'declined' AND outcome IN ('would-file', 'would-update') THEN 'no'
END
WHERE package_evaluation_id IN (
    SELECT p.id FROM package_evaluation p JOIN run r ON r.id = p.run_id
    WHERE r.mode = 'interactive'
);
