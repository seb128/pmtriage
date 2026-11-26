-- Slice 15 (ticket 10): `pmtriage review` judges a blocked package that no
-- case matched as a whole, so an annotation may be on a package evaluation.
-- SQLite cannot change a CHECK in place: the table is rebuilt with its rows
-- copied as they are, then its indexes and append-only triggers.

CREATE TABLE annotation_new (
    id INTEGER PRIMARY KEY,
    answer_id INTEGER REFERENCES answer(id),
    case_evaluation_id INTEGER REFERENCES case_evaluation(id),
    package_evaluation_id INTEGER REFERENCES package_evaluation(id),
    verdict TEXT NOT NULL CHECK (verdict IN ('right', 'wrong')),
    correct_answer_hash TEXT REFERENCES snapshot(hash),
    source TEXT NOT NULL,
    who TEXT NOT NULL,
    created_at TEXT NOT NULL,
    note TEXT,
    part TEXT CHECK (part IN ('case', 'coverage', 'excerpt', 'label', 'other')),
    CHECK ((answer_id IS NOT NULL) + (case_evaluation_id IS NOT NULL)
           + (package_evaluation_id IS NOT NULL) = 1)
);
INSERT INTO annotation_new (id, answer_id, case_evaluation_id, verdict, correct_answer_hash,
    source, who, created_at, note, part)
SELECT id, answer_id, case_evaluation_id, verdict, correct_answer_hash,
    source, who, created_at, note, part FROM annotation;
DROP TABLE annotation;
ALTER TABLE annotation_new RENAME TO annotation;

CREATE INDEX annotation_answer ON annotation(answer_id);
CREATE INDEX annotation_case_evaluation ON annotation(case_evaluation_id);
CREATE INDEX annotation_package_evaluation ON annotation(package_evaluation_id);

CREATE TRIGGER annotation_no_update BEFORE UPDATE ON annotation
BEGIN SELECT RAISE(ABORT, 'annotations are append-only'); END;
CREATE TRIGGER annotation_no_delete BEFORE DELETE ON annotation
BEGIN SELECT RAISE(ABORT, 'annotations are append-only'); END;
CREATE TRIGGER annotation_no_replace BEFORE INSERT ON annotation
WHEN NEW.id IS NOT NULL AND EXISTS (SELECT 1 FROM annotation WHERE id = NEW.id)
BEGIN SELECT RAISE(ABORT, 'annotations are append-only'); END;
