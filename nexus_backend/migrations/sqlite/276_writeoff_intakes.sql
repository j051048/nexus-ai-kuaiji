-- compatibility: incremental
-- Immutable cashier handoff. Registration is derived from the original bank file.
CREATE TABLE IF NOT EXISTS writeoff_intakes (
 id TEXT PRIMARY KEY,
 firm_id TEXT NOT NULL REFERENCES firms(id),
 company_id TEXT NOT NULL REFERENCES companies(id),
 book_id TEXT NOT NULL REFERENCES books(id),
 period TEXT NOT NULL,
 kind TEXT NOT NULL CHECK (kind IN ('bank_statement','bank_receipt')),
 bank TEXT NOT NULL CHECK (bank IN ('chengdu_bank','icbc')),
 filename TEXT NOT NULL,
 content TEXT NOT NULL,
 bank_account_id TEXT REFERENCES bank_accounts(id),
 account TEXT NOT NULL,
 fingerprint TEXT NOT NULL,
 sha256 TEXT NOT NULL,
 created_by TEXT NOT NULL REFERENCES users(id),
 created_at TEXT NOT NULL,
 UNIQUE(book_id,kind,sha256)
);

CREATE TRIGGER IF NOT EXISTS intake_immutable_update BEFORE UPDATE ON writeoff_intakes
BEGIN SELECT RAISE(ABORT, 'immutable bank intake'); END;
CREATE TRIGGER IF NOT EXISTS intake_immutable_delete BEFORE DELETE ON writeoff_intakes
BEGIN SELECT RAISE(ABORT, 'immutable bank intake'); END;
