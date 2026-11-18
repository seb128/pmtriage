-- Slice 2, second review: a REPLACE aimed at a snapshot's implicit rowid
-- deleted the row without firing its triggers (0003 guards the hash only).
-- Rebuilt WITHOUT ROWID, the hash is the row's only identity, so the
-- hash guard covers every replacement. Rows are copied as they are.

CREATE TABLE snapshot_new (
    hash TEXT PRIMARY KEY,
    class_name TEXT NOT NULL,
    schema_version INTEGER NOT NULL,
    payload TEXT NOT NULL
) WITHOUT ROWID;
INSERT INTO snapshot_new SELECT hash, class_name, schema_version, payload FROM snapshot;
DROP TABLE snapshot;
ALTER TABLE snapshot_new RENAME TO snapshot;

CREATE TRIGGER snapshot_no_update BEFORE UPDATE ON snapshot
BEGIN SELECT RAISE(ABORT, 'stored payloads are never rewritten'); END;
CREATE TRIGGER snapshot_no_delete BEFORE DELETE ON snapshot
BEGIN SELECT RAISE(ABORT, 'stored payloads are never rewritten'); END;
CREATE TRIGGER snapshot_no_replace BEFORE INSERT ON snapshot
WHEN EXISTS (SELECT 1 FROM snapshot WHERE hash = NEW.hash)
BEGIN SELECT RAISE(IGNORE); END;
