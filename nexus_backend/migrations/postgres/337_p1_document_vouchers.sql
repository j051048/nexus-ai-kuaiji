-- compatibility: incremental
-- P1 document chain follow-up: line side and document-to-voucher links.
SET LOCAL search_path=accounting,pg_catalog;

ALTER TABLE accounting.accounting_document_lines
    ADD COLUMN IF NOT EXISTS direction TEXT NOT NULL DEFAULT 'debit'
    CHECK (direction IN ('debit','credit'));

CREATE TABLE IF NOT EXISTS accounting.accounting_document_vouchers (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    document_id TEXT NOT NULL REFERENCES accounting.accounting_documents(id),
    kind TEXT NOT NULL CHECK (kind IN ('generation','reversal')),
    attempt INTEGER NOT NULL CHECK (attempt >= 1),
    review_request_id TEXT NOT NULL UNIQUE REFERENCES accounting.manual_review_requests(id),
    voucher_id TEXT UNIQUE REFERENCES accounting.vouchers(id),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    UNIQUE (document_id, kind),
    UNIQUE (id, firm_id, company_id)
);

CREATE INDEX IF NOT EXISTS idx_accounting_document_vouchers_book
    ON accounting.accounting_document_vouchers (book_id, created_at DESC, id DESC);

ALTER TABLE accounting.accounting_document_vouchers ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.accounting_document_vouchers FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS accounting_document_vouchers_tenant ON accounting.accounting_document_vouchers;
CREATE POLICY accounting_document_vouchers_tenant ON accounting.accounting_document_vouchers
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));

REVOKE ALL ON accounting.accounting_document_vouchers FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.accounting_document_vouchers TO accounting_app;

CREATE OR REPLACE FUNCTION accounting.accounting_document_vouchers_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
DECLARE
    doc_book TEXT;
    req_book TEXT;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'document voucher link cannot be deleted' USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'UPDATE' THEN
        IF NEW.id <> OLD.id
            OR NEW.firm_id <> OLD.firm_id
            OR NEW.company_id <> OLD.company_id
            OR NEW.book_id <> OLD.book_id
            OR NEW.document_id <> OLD.document_id
            OR NEW.kind <> OLD.kind
            OR NEW.created_by <> OLD.created_by
            OR NEW.created_at <> OLD.created_at
            OR NEW.attempt < OLD.attempt
            OR (OLD.voucher_id IS NOT NULL AND NEW.voucher_id IS DISTINCT FROM OLD.voucher_id) THEN
            RAISE EXCEPTION 'document voucher link identity is guarded' USING ERRCODE='55000';
        END IF;
    ELSIF NEW.voucher_id IS NOT NULL THEN
        RAISE EXCEPTION 'document voucher link starts before posting' USING ERRCODE='55000';
    END IF;
    SELECT d.book_id INTO doc_book
      FROM accounting.accounting_documents d WHERE d.id = NEW.document_id;
    SELECT r.book_id INTO req_book
      FROM accounting.manual_review_requests r WHERE r.id = NEW.review_request_id;
    IF doc_book IS DISTINCT FROM NEW.book_id
        OR req_book IS DISTINCT FROM NEW.book_id
        OR NEW.firm_id IS DISTINCT FROM (SELECT firm_id FROM accounting.accounting_documents WHERE id = NEW.document_id)
        OR NEW.company_id IS DISTINCT FROM (SELECT company_id FROM accounting.accounting_documents WHERE id = NEW.document_id)
        OR (NEW.voucher_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM accounting.vouchers v
             WHERE v.id = NEW.voucher_id AND v.book_id = NEW.book_id
        )) THEN
        RAISE EXCEPTION 'document voucher link must stay within its book' USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;

REVOKE ALL ON FUNCTION accounting.accounting_document_vouchers_guard()
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;

DROP TRIGGER IF EXISTS accounting_document_vouchers_guard ON accounting.accounting_document_vouchers;
CREATE TRIGGER accounting_document_vouchers_guard
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.accounting_document_vouchers
    FOR EACH ROW EXECUTE FUNCTION accounting.accounting_document_vouchers_guard();

DROP TRIGGER IF EXISTS accounting_document_vouchers_company_write ON accounting.accounting_document_vouchers;
CREATE TRIGGER accounting_document_vouchers_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.accounting_document_vouchers
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
