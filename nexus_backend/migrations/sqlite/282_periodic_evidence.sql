-- compatibility: incremental
CREATE TABLE IF NOT EXISTS periodic_evidence (
 id TEXT PRIMARY KEY,
 firm_id TEXT NOT NULL REFERENCES firms(id),
 company_id TEXT NOT NULL REFERENCES companies(id),
 ledger_id TEXT NOT NULL,
 book_id TEXT NOT NULL REFERENCES books(id),
 period TEXT NOT NULL,
 stream TEXT NOT NULL,
 revision INTEGER NOT NULL CHECK(revision>0),
 step TEXT NOT NULL CHECK(step IN ('submit','approve','reject')),
 actor_id TEXT NOT NULL REFERENCES users(id),
 asset_id TEXT REFERENCES periodic_assets(id),
 digest TEXT NOT NULL CHECK(length(digest)=64),
 payload_json TEXT NOT NULL,
 created_at TEXT NOT NULL,
 UNIQUE(ledger_id,stream,revision)
);
CREATE INDEX IF NOT EXISTS periodic_evidence_scope ON periodic_evidence(book_id,step,asset_id);
CREATE UNIQUE INDEX IF NOT EXISTS periodic_asset_origin ON periodic_evidence(asset_id) WHERE step='approve' AND revision=2 AND asset_id IS NOT NULL;

CREATE TRIGGER IF NOT EXISTS pe_update BEFORE UPDATE ON periodic_evidence BEGIN SELECT RAISE(ABORT,'immutable'); END;
CREATE TRIGGER IF NOT EXISTS pe_delete BEFORE DELETE ON periodic_evidence BEGIN SELECT RAISE(ABORT,'immutable'); END;
