-- compatibility: incremental
-- P1 document evidence attachments: immutable metadata linked to draft documents.

CREATE TABLE IF NOT EXISTS accounting_document_attachments (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    document_id TEXT NOT NULL REFERENCES accounting_documents(id),
    storage_key TEXT NOT NULL UNIQUE,
    filename TEXT NOT NULL CHECK(length(trim(filename)) BETWEEN 1 AND 150),
    media_type TEXT NOT NULL,
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    size_bytes INTEGER NOT NULL CHECK(size_bytes>0),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    UNIQUE(id, document_id, book_id)
);

CREATE INDEX IF NOT EXISTS idx_accounting_document_attachments_document
    ON accounting_document_attachments (document_id, created_at, id);

CREATE TRIGGER IF NOT EXISTS accounting_document_attachments_no_update
BEFORE UPDATE ON accounting_document_attachments
BEGIN
    SELECT RAISE(ABORT, 'document evidence attachments are immutable');
END;

CREATE TRIGGER IF NOT EXISTS accounting_document_attachments_no_delete
BEFORE DELETE ON accounting_document_attachments
BEGIN
    SELECT RAISE(ABORT, 'document evidence attachments cannot be deleted');
END;

CREATE TRIGGER IF NOT EXISTS accounting_document_attachments_insert_guard
BEFORE INSERT ON accounting_document_attachments
WHEN NOT EXISTS (
    SELECT 1 FROM accounting_documents d
    WHERE d.id = NEW.document_id
      AND d.firm_id = NEW.firm_id
      AND d.company_id = NEW.company_id
      AND d.book_id = NEW.book_id
      AND d.status = 'draft'
)
BEGIN
    SELECT RAISE(ABORT, 'document evidence attachments may only be added to a draft document');
END;
