-- Slice 17 review (Kimi, Gemini): the reason a person gave for an
-- interactive "n" on a close, kept on the close check.
ALTER TABLE close_evaluation ADD COLUMN note TEXT;

-- A bug a person reopened after pmtriage closed it is open again: an own
-- bug for its key, as for joining (ticket 13), unless another open own bug
-- holds the key by now.
UPDATE own_bug SET closed_at = NULL, closed_status = NULL
WHERE human_reopened = 1 AND closed_at IS NOT NULL
  AND NOT EXISTS (
      SELECT 1 FROM own_bug o WHERE o.own_key = own_bug.own_key AND o.closed_at IS NULL
  );
