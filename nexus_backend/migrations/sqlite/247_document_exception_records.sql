-- compatibility: incremental
-- P2 B4: append-only exception reason records for the document workbench.
-- Each record belongs to one existing document in the same firm/company/book
-- and can never be updated or deleted (audit trail is preserved).
-- The document event stream gains the 'exception_recorded' action so each
-- registered exception is also part of the append-only timeline.
DROP TRIGGER IF EXISTS accounting_document_events_no_update;
DROP TRIGGER IF EXISTS accounting_document_events_no_delete;
DROP INDEX IF EXISTS idx_accounting_document_events_document;

CREATE TABLE accounting_document_events_v2 (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    document_id TEXT NOT NULL REFERENCES accounting_documents(id),
    sequence INTEGER NOT NULL CHECK (sequence >= 1),
    action TEXT NOT NULL CHECK (action IN (
        'created','updated','submitted','approved','rejected','cancelled','reversed',
        'exception_recorded'
    )),
    from_status TEXT CHECK (from_status IS NULL OR from_status IN (
        'draft','submitted','approved','rejected','cancelled','reversed'
    )),
    to_status TEXT NOT NULL CHECK (to_status IN (
        'draft','submitted','approved','rejected','cancelled','reversed'
    )),
    actor_id TEXT NOT NULL REFERENCES users(id),
    actor_firm_id TEXT NOT NULL REFERENCES firms(id),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 1000),
    created_at TEXT NOT NULL,
    CHECK ((action = 'created' AND from_status IS NULL)
        OR (action <> 'created' AND from_status IS NOT NULL)),
    UNIQUE (document_id, sequence)
);

INSERT INTO accounting_document_events_v2 (
    id, firm_id, company_id, document_id, sequence, action, from_status,
    to_status, actor_id, actor_firm_id, note, created_at
)
SELECT
    id, firm_id, company_id, document_id, sequence, action, from_status,
    to_status, actor_id, actor_firm_id, note, created_at
FROM accounting_document_events;

DROP TABLE accounting_document_events;
ALTER TABLE accounting_document_events_v2 RENAME TO accounting_document_events;

CREATE INDEX IF NOT EXISTS idx_accounting_document_events_document
    ON accounting_document_events (document_id, sequence);

CREATE TRIGGER IF NOT EXISTS accounting_document_events_no_update
BEFORE UPDATE ON accounting_document_events
BEGIN
    SELECT RAISE(ABORT, 'accounting document events are append-only');
END;

CREATE TRIGGER IF NOT EXISTS accounting_document_events_no_delete
BEFORE DELETE ON accounting_document_events
BEGIN
    SELECT RAISE(ABORT, 'accounting document events are append-only');
END;

CREATE TABLE IF NOT EXISTS document_exception_records (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    document_id TEXT NOT NULL REFERENCES accounting_documents(id),
    category TEXT NOT NULL CHECK (category IN (
        'incomplete','amount_mismatch','source_missing','approval_missing','other'
    )),
    reason TEXT NOT NULL CHECK (length(trim(reason)) BETWEEN 2 AND 1000),
    registered_by TEXT NOT NULL REFERENCES users(id),
    registered_at TEXT NOT NULL,
    UNIQUE (id, document_id)
);
CREATE INDEX IF NOT EXISTS idx_document_exception_document
    ON document_exception_records (document_id, registered_at, id);
CREATE INDEX IF NOT EXISTS idx_document_exception_scope
    ON document_exception_records (book_id, registered_at);

CREATE TRIGGER IF NOT EXISTS document_exception_records_insert_guard
BEFORE INSERT ON document_exception_records
WHEN NOT EXISTS (
    SELECT 1 FROM accounting_documents d
    WHERE d.id = NEW.document_id
      AND d.firm_id = NEW.firm_id
      AND d.company_id = NEW.company_id
      AND d.book_id = NEW.book_id
)
BEGIN
    SELECT RAISE(ABORT, 'document exception must belong to a document in the same book');
END;

CREATE TRIGGER IF NOT EXISTS document_exception_records_no_update
BEFORE UPDATE ON document_exception_records
BEGIN
    SELECT RAISE(ABORT, 'document exception records are append-only');
END;

CREATE TRIGGER IF NOT EXISTS document_exception_records_no_delete
BEFORE DELETE ON document_exception_records
BEGIN
    SELECT RAISE(ABORT, 'document exception records are append-only');
END;
