-- compatibility: incremental
CREATE TABLE IF NOT EXISTS writeoff_proxy_checks(
 id TEXT PRIMARY KEY,
 firm_id TEXT NOT NULL,
 company_id TEXT NOT NULL,
 book_id TEXT NOT NULL REFERENCES books(id),
 receipt_id TEXT NOT NULL REFERENCES writeoff_receipts(id),
 item_id TEXT NOT NULL REFERENCES subledger_items(id),
 document_id TEXT NOT NULL REFERENCES accounting_documents(id),
 version INTEGER NOT NULL CHECK(version>0),
 attachment_id TEXT NOT NULL REFERENCES accounting_document_attachments(id),
 sha256 TEXT NOT NULL CHECK(length(sha256)=64),
 amount_cents BIGINT NOT NULL CHECK(amount_cents>0),
 confirmed_by TEXT NOT NULL REFERENCES users(id),
 granted_at TEXT NOT NULL,
 reason TEXT NOT NULL CHECK(length(trim(reason)) BETWEEN 4 AND 300),
 created_at TEXT NOT NULL,
 UNIQUE(book_id,receipt_id,confirmed_by,granted_at,attachment_id,version)
);
CREATE INDEX IF NOT EXISTS wo_proxy_proof ON writeoff_proxy_checks(book_id,sha256);
CREATE TRIGGER IF NOT EXISTS wo_proxy_no_update BEFORE UPDATE ON writeoff_proxy_checks BEGIN SELECT RAISE(ABORT,'immutable proxy check'); END;
CREATE TRIGGER IF NOT EXISTS wo_proxy_no_delete BEFORE DELETE ON writeoff_proxy_checks BEGIN SELECT RAISE(ABORT,'immutable proxy check'); END;
