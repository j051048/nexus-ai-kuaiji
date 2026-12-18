-- compatibility: incremental
-- External handovers are independent of personal online acknowledgements.
CREATE TABLE IF NOT EXISTS monthly_external_transfers (
 id TEXT PRIMARY KEY,
 firm_id TEXT NOT NULL,
 company_id TEXT NOT NULL,
 book_id TEXT NOT NULL REFERENCES books(id),
 report_id TEXT NOT NULL REFERENCES report_runs(id),
 report_version INTEGER NOT NULL CHECK(report_version>0),
 revision INTEGER NOT NULL CHECK(revision>0),
 stage TEXT NOT NULL CHECK(stage IN ('archive','unknown','handover','receipt','verify')),
 actor_id TEXT NOT NULL REFERENCES users(id),
 created_at TEXT NOT NULL,
 payload_json TEXT NOT NULL,
 original_b64 TEXT NOT NULL,
 UNIQUE(book_id,report_id,revision)
);

CREATE TRIGGER IF NOT EXISTS transfer_no_update BEFORE UPDATE ON monthly_external_transfers
 BEGIN SELECT RAISE(ABORT,'External transfer records are immutable'); END;
CREATE TRIGGER IF NOT EXISTS transfer_no_delete BEFORE DELETE ON monthly_external_transfers
 BEGIN SELECT RAISE(ABORT,'External transfer records are immutable'); END;
