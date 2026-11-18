-- Slice 2 review: INSERT OR REPLACE deletes the conflicting row without
-- firing delete triggers (recursive_triggers is off), so 0002's triggers
-- did not keep stored payloads and annotations from being replaced.

-- A snapshot already stored under a hash is kept: the new insert is
-- skipped, whatever its conflict clause.
CREATE TRIGGER snapshot_no_replace BEFORE INSERT ON snapshot
WHEN EXISTS (SELECT 1 FROM snapshot WHERE hash = NEW.hash)
BEGIN SELECT RAISE(IGNORE); END;

CREATE TRIGGER annotation_no_replace BEFORE INSERT ON annotation
WHEN NEW.id IS NOT NULL AND EXISTS (SELECT 1 FROM annotation WHERE id = NEW.id)
BEGIN SELECT RAISE(ABORT, 'annotations are append-only'); END;
