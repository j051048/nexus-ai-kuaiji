-- compatibility: incremental
-- Append-only inputs and decisions. One stream per book and evidence kind.
CREATE TABLE IF NOT EXISTS month_end_evidence (
 id TEXT PRIMARY KEY,
 firm_id TEXT NOT NULL REFERENCES firms(id),
 company_id TEXT NOT NULL REFERENCES companies(id),
 book_id TEXT NOT NULL REFERENCES books(id),
 period TEXT NOT NULL,
 kind TEXT NOT NULL CHECK(kind IN ('paid','workbook','external','adjustment')),
 revision INTEGER NOT NULL CHECK(revision>0),
 step TEXT NOT NULL CHECK(step IN ('upload','sign')),
 actor_id TEXT NOT NULL REFERENCES users(id),
 created_at TEXT NOT NULL,
 digest TEXT NOT NULL CHECK(length(digest)=64),
 source_b64 TEXT NOT NULL,
 result_json TEXT NOT NULL,
 UNIQUE(book_id,kind,revision)
);

CREATE TRIGGER IF NOT EXISTS month_end_no_change BEFORE UPDATE ON month_end_evidence
 BEGIN SELECT RAISE(ABORT,'immutable month evidence'); END;
CREATE TRIGGER IF NOT EXISTS month_end_no_delete BEFORE DELETE ON month_end_evidence
 BEGIN SELECT RAISE(ABORT,'immutable month evidence'); END;
