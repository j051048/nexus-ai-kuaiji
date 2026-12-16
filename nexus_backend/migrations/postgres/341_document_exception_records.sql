-- compatibility: incremental
-- P2 B4: append-only exception reason records for the document workbench.
SET LOCAL search_path=accounting,pg_catalog;

-- The append-only document event stream gains the 'exception_recorded' action.
ALTER TABLE accounting.accounting_document_events
    DROP CONSTRAINT IF EXISTS accounting_document_events_action_check;
ALTER TABLE accounting.accounting_document_events
    ADD CONSTRAINT accounting_document_events_action_check CHECK (action IN (
        'created','updated','submitted','approved','rejected','cancelled','reversed',
        'exception_recorded'
    ));

CREATE TABLE IF NOT EXISTS accounting.document_exception_records (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    document_id TEXT NOT NULL REFERENCES accounting.accounting_documents(id),
    category TEXT NOT NULL CHECK (category IN (
        'incomplete','amount_mismatch','source_missing','approval_missing','other'
    )),
    reason TEXT NOT NULL CHECK (char_length(btrim(reason)) BETWEEN 2 AND 1000),
    registered_by TEXT NOT NULL REFERENCES accounting.users(id),
    registered_at TEXT NOT NULL,
    UNIQUE (id, document_id)
);
CREATE INDEX IF NOT EXISTS idx_document_exception_document
    ON accounting.document_exception_records (document_id, registered_at, id);
CREATE INDEX IF NOT EXISTS idx_document_exception_scope
    ON accounting.document_exception_records (book_id, registered_at);

ALTER TABLE accounting.document_exception_records ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.document_exception_records FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS document_exception_records_tenant
    ON accounting.document_exception_records;
CREATE POLICY document_exception_records_tenant
    ON accounting.document_exception_records
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id, true));

REVOKE ALL ON accounting.document_exception_records
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.document_exception_records TO accounting_app;

CREATE OR REPLACE FUNCTION accounting.document_exception_records_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'document exception records are append-only'
            USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'document exception records are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.accounting_documents d
        WHERE d.id = NEW.document_id
          AND d.firm_id = NEW.firm_id
          AND d.company_id = NEW.company_id
          AND d.book_id = NEW.book_id
    ) THEN
        RAISE EXCEPTION 'document exception must belong to a document in the same book'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.document_exception_records_guard() FROM PUBLIC;

DROP TRIGGER IF EXISTS document_exception_records_guard_trg
    ON accounting.document_exception_records;
CREATE TRIGGER document_exception_records_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.document_exception_records
    FOR EACH ROW EXECUTE FUNCTION accounting.document_exception_records_guard();

DROP TRIGGER IF EXISTS document_exception_records_company_write
    ON accounting.document_exception_records;
CREATE TRIGGER document_exception_records_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.document_exception_records
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
