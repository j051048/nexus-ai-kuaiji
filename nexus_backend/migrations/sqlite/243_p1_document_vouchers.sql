-- compatibility: incremental
-- P1 document chain follow-up: line side and document-to-voucher links.
ALTER TABLE accounting_document_lines
    ADD COLUMN direction TEXT NOT NULL DEFAULT 'debit'
    CHECK (direction IN ('debit','credit'));

CREATE TABLE IF NOT EXISTS accounting_document_vouchers (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    document_id TEXT NOT NULL REFERENCES accounting_documents(id),
    kind TEXT NOT NULL CHECK (kind IN ('generation','reversal')),
    attempt INTEGER NOT NULL CHECK (attempt >= 1),
    review_request_id TEXT NOT NULL UNIQUE REFERENCES manual_review_requests(id),
    voucher_id TEXT UNIQUE REFERENCES vouchers(id),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    UNIQUE (document_id, kind),
    UNIQUE (id, firm_id, company_id)
);

CREATE INDEX IF NOT EXISTS idx_accounting_document_vouchers_book
    ON accounting_document_vouchers (book_id, created_at DESC, id DESC);

CREATE TRIGGER IF NOT EXISTS accounting_document_vouchers_no_delete
BEFORE DELETE ON accounting_document_vouchers
BEGIN
    SELECT RAISE(ABORT, 'document voucher link cannot be deleted');
END;

CREATE TRIGGER IF NOT EXISTS accounting_document_vouchers_insert_guard
BEFORE INSERT ON accounting_document_vouchers
WHEN NEW.voucher_id IS NOT NULL OR NOT EXISTS (
    SELECT 1
    FROM accounting_documents d
    JOIN manual_review_requests r ON r.id = NEW.review_request_id
    WHERE d.id = NEW.document_id
      AND d.firm_id = NEW.firm_id
      AND d.company_id = NEW.company_id
      AND d.book_id = NEW.book_id
      AND r.book_id = NEW.book_id
)
BEGIN
    SELECT RAISE(ABORT, 'document voucher link must reference a same-book document and review request');
END;

CREATE TRIGGER IF NOT EXISTS accounting_document_vouchers_update_guard
BEFORE UPDATE ON accounting_document_vouchers
WHEN NEW.id <> OLD.id
    OR NEW.firm_id <> OLD.firm_id
    OR NEW.company_id <> OLD.company_id
    OR NEW.book_id <> OLD.book_id
    OR NEW.document_id <> OLD.document_id
    OR NEW.kind <> OLD.kind
    OR NEW.created_by <> OLD.created_by
    OR NEW.created_at <> OLD.created_at
    OR NEW.attempt < OLD.attempt
    OR (OLD.voucher_id IS NOT NULL AND NEW.voucher_id IS NOT OLD.voucher_id)
    OR NOT EXISTS (
        SELECT 1
        FROM accounting_documents d
        JOIN manual_review_requests r ON r.id = NEW.review_request_id
        WHERE d.id = NEW.document_id
          AND d.firm_id = NEW.firm_id
          AND d.company_id = NEW.company_id
          AND d.book_id = NEW.book_id
          AND r.book_id = NEW.book_id
    )
    OR (NEW.voucher_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM vouchers v WHERE v.id = NEW.voucher_id AND v.book_id = NEW.book_id
    ))
BEGIN
    SELECT RAISE(ABORT, 'document voucher link is guarded and must stay within its book');
END;
