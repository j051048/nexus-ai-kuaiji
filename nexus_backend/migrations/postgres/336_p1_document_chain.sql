-- compatibility: incremental
-- P1 document chain skeleton: document headers, lines, append-only events and
-- monthly document numbers.  This is a new working-document chain; it does not
-- touch the statutory ledger or any historical voucher.
SET LOCAL search_path=accounting,pg_catalog;

CREATE TABLE IF NOT EXISTS accounting.accounting_documents (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    document_type TEXT NOT NULL CHECK (document_type IN (
        'income_confirmation','receipt_settlement','accrual_amortization'
    )),
    document_no TEXT NOT NULL,
    period TEXT NOT NULL CHECK (period ~ '^20[0-9]{2}-(0[1-9]|1[0-2])$'),
    document_date TEXT NOT NULL CHECK (
        document_date ~ '^20[0-9]{2}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$'
    ),
    summary TEXT NOT NULL CHECK (length(btrim(summary)) BETWEEN 1 AND 200),
    counterparty TEXT NOT NULL DEFAULT '' CHECK (length(counterparty) <= 120),
    currency TEXT NOT NULL DEFAULT 'CNY' CHECK (currency = 'CNY'),
    total_amount_cents BIGINT NOT NULL CHECK (total_amount_cents > 0),
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN (
        'draft','submitted','approved','rejected','cancelled','reversed'
    )),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    reversal_of_id TEXT REFERENCES accounting.accounting_documents(id),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    updated_by TEXT REFERENCES accounting.users(id),
    updated_at TEXT NOT NULL,
    submitted_by TEXT REFERENCES accounting.users(id),
    submitted_at TEXT,
    reviewed_by TEXT REFERENCES accounting.users(id),
    reviewed_at TEXT,
    review_note TEXT NOT NULL DEFAULT '' CHECK (length(review_note) <= 1000),
    cancelled_by TEXT REFERENCES accounting.users(id),
    cancelled_at TEXT,
    cancel_reason TEXT NOT NULL DEFAULT '' CHECK (length(cancel_reason) <= 1000),
    CHECK (document_no ~ '^记-[0-9]{6}-[0-9]{4,}$'),
    CHECK (substring(document_no, 3, 6) = replace(period, '-', '')),
    CHECK (substr(document_date, 1, 7) = period),
    CHECK (reversal_of_id IS NULL OR reversal_of_id <> id),
    CHECK (status NOT IN ('submitted','approved','rejected','reversed')
        OR (submitted_by IS NOT NULL AND submitted_at IS NOT NULL)),
    CHECK (status NOT IN ('approved','rejected','reversed')
        OR (reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL)),
    CHECK (reviewed_by IS NULL OR reviewed_by <> created_by),
    CHECK (status <> 'cancelled'
        OR (cancelled_by IS NOT NULL AND cancelled_at IS NOT NULL)),
    UNIQUE (firm_id, company_id, document_no),
    UNIQUE (id, firm_id, company_id)
);

CREATE INDEX IF NOT EXISTS idx_accounting_documents_book
    ON accounting.accounting_documents (book_id, created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_accounting_documents_scope
    ON accounting.accounting_documents (firm_id, company_id, period, status);
CREATE INDEX IF NOT EXISTS idx_accounting_documents_status
    ON accounting.accounting_documents (book_id, status, document_date);

CREATE TABLE IF NOT EXISTS accounting.accounting_document_lines (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    document_id TEXT NOT NULL REFERENCES accounting.accounting_documents(id),
    line_no INTEGER NOT NULL CHECK (line_no BETWEEN 1 AND 200),
    summary TEXT NOT NULL CHECK (length(btrim(summary)) BETWEEN 1 AND 200),
    account_code TEXT NOT NULL DEFAULT '' CHECK (length(account_code) <= 40),
    amount_cents BIGINT NOT NULL CHECK (amount_cents > 0),
    payload_json TEXT NOT NULL DEFAULT '{}' CHECK (length(payload_json) <= 4096),
    UNIQUE (document_id, line_no),
    UNIQUE (id, firm_id, company_id)
);

CREATE INDEX IF NOT EXISTS idx_accounting_document_lines_document
    ON accounting.accounting_document_lines (document_id, line_no);

CREATE TABLE IF NOT EXISTS accounting.accounting_document_events (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    document_id TEXT NOT NULL REFERENCES accounting.accounting_documents(id),
    sequence INTEGER NOT NULL CHECK (sequence >= 1),
    action TEXT NOT NULL CHECK (action IN (
        'created','updated','submitted','approved','rejected','cancelled','reversed'
    )),
    from_status TEXT CHECK (from_status IS NULL OR from_status IN (
        'draft','submitted','approved','rejected','cancelled','reversed'
    )),
    to_status TEXT NOT NULL CHECK (to_status IN (
        'draft','submitted','approved','rejected','cancelled','reversed'
    )),
    actor_id TEXT NOT NULL REFERENCES accounting.users(id),
    actor_firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 1000),
    created_at TEXT NOT NULL,
    CHECK ((action = 'created' AND from_status IS NULL)
        OR (action <> 'created' AND from_status IS NOT NULL)),
    UNIQUE (document_id, sequence)
);

CREATE INDEX IF NOT EXISTS idx_accounting_document_events_document
    ON accounting.accounting_document_events (document_id, sequence);

CREATE TABLE IF NOT EXISTS accounting.document_number_sequences (
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    period TEXT NOT NULL CHECK (period ~ '^20[0-9]{2}-(0[1-9]|1[0-2])$'),
    last_number INTEGER NOT NULL CHECK (last_number >= 1),
    PRIMARY KEY (firm_id, company_id, period)
);

ALTER TABLE accounting.accounting_documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.accounting_documents FORCE ROW LEVEL SECURITY;
ALTER TABLE accounting.accounting_document_lines ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.accounting_document_lines FORCE ROW LEVEL SECURITY;
ALTER TABLE accounting.accounting_document_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.accounting_document_events FORCE ROW LEVEL SECURITY;
ALTER TABLE accounting.document_number_sequences ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.document_number_sequences FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS accounting_documents_tenant ON accounting.accounting_documents;
CREATE POLICY accounting_documents_tenant ON accounting.accounting_documents
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));

DROP POLICY IF EXISTS accounting_document_lines_tenant ON accounting.accounting_document_lines;
CREATE POLICY accounting_document_lines_tenant ON accounting.accounting_document_lines
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));

DROP POLICY IF EXISTS accounting_document_events_read ON accounting.accounting_document_events;
CREATE POLICY accounting_document_events_read ON accounting.accounting_document_events
    FOR SELECT TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));

DROP POLICY IF EXISTS accounting_document_events_insert ON accounting.accounting_document_events;
CREATE POLICY accounting_document_events_insert ON accounting.accounting_document_events
    FOR INSERT TO accounting_app
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));

DROP POLICY IF EXISTS document_number_sequences_tenant ON accounting.document_number_sequences;
CREATE POLICY document_number_sequences_tenant ON accounting.document_number_sequences
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));

REVOKE ALL ON accounting.accounting_documents FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
REVOKE ALL ON accounting.accounting_document_lines FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
REVOKE ALL ON accounting.accounting_document_events FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
REVOKE ALL ON accounting.document_number_sequences FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.accounting_documents TO accounting_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON accounting.accounting_document_lines TO accounting_app;
GRANT SELECT, INSERT ON accounting.accounting_document_events TO accounting_app;
GRANT SELECT, INSERT, UPDATE ON accounting.document_number_sequences TO accounting_app;

CREATE OR REPLACE FUNCTION accounting.accounting_documents_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'accounting document cannot be deleted' USING ERRCODE='55000';
    END IF;
    IF NEW.id <> OLD.id
        OR NEW.firm_id <> OLD.firm_id
        OR NEW.company_id <> OLD.company_id
        OR NEW.book_id <> OLD.book_id
        OR NEW.document_type <> OLD.document_type
        OR NEW.document_no <> OLD.document_no
        OR NEW.period <> OLD.period
        OR NEW.created_by <> OLD.created_by
        OR NEW.created_at <> OLD.created_at
        OR NEW.reversal_of_id IS DISTINCT FROM OLD.reversal_of_id THEN
        RAISE EXCEPTION 'accounting document identity is frozen' USING ERRCODE='55000';
    END IF;
    IF NEW.version <= OLD.version THEN
        RAISE EXCEPTION 'accounting document version must increase' USING ERRCODE='55000';
    END IF;
    IF OLD.status IN ('cancelled','reversed') THEN
        RAISE EXCEPTION 'cancelled or reversed accounting document is immutable' USING ERRCODE='55000';
    END IF;
    IF NEW.status <> OLD.status THEN
        IF NOT (
            (OLD.status = 'draft' AND NEW.status IN ('submitted','cancelled'))
            OR (OLD.status = 'submitted' AND NEW.status IN ('approved','rejected','cancelled'))
            OR (OLD.status = 'rejected' AND NEW.status IN ('submitted','cancelled'))
            OR (OLD.status = 'approved' AND NEW.status = 'reversed')
        ) THEN
            RAISE EXCEPTION 'invalid accounting document status transition: % -> %',
                OLD.status, NEW.status USING ERRCODE='55000';
        END IF;
    ELSIF OLD.status <> 'draft' THEN
        RAISE EXCEPTION 'only draft accounting documents may be edited without a state change'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION accounting.accounting_document_lines_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
DECLARE
    target_id TEXT;
    parent_status TEXT;
BEGIN
    IF TG_OP = 'DELETE' THEN
        target_id := OLD.document_id;
    ELSE
        target_id := NEW.document_id;
    END IF;
    SELECT d.status INTO parent_status
      FROM accounting.accounting_documents d WHERE d.id = target_id;
    IF parent_status IS NULL OR parent_status <> 'draft' THEN
        RAISE EXCEPTION 'accounting document lines may only change while the document is draft'
            USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'UPDATE' AND (
        NEW.id <> OLD.id
        OR NEW.firm_id <> OLD.firm_id
        OR NEW.company_id <> OLD.company_id
        OR NEW.document_id <> OLD.document_id
        OR NEW.line_no <> OLD.line_no
    ) THEN
        RAISE EXCEPTION 'accounting document line identity is frozen' USING ERRCODE='55000';
    END IF;
    IF TG_OP <> 'DELETE' AND NOT EXISTS (
        SELECT 1 FROM accounting.accounting_documents d
         WHERE d.id = NEW.document_id
           AND d.firm_id = NEW.firm_id
           AND d.company_id = NEW.company_id
           AND d.status = 'draft'
    ) THEN
        RAISE EXCEPTION 'accounting document line must match its draft document'
            USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION accounting.accounting_document_events_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    RAISE EXCEPTION 'accounting document events are append-only' USING ERRCODE='55000';
END;
$$;

REVOKE ALL ON FUNCTION accounting.accounting_documents_guard()
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
REVOKE ALL ON FUNCTION accounting.accounting_document_lines_guard()
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
REVOKE ALL ON FUNCTION accounting.accounting_document_events_guard()
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;

DROP TRIGGER IF EXISTS accounting_documents_guard ON accounting.accounting_documents;
CREATE TRIGGER accounting_documents_guard
    BEFORE UPDATE OR DELETE ON accounting.accounting_documents
    FOR EACH ROW EXECUTE FUNCTION accounting.accounting_documents_guard();

DROP TRIGGER IF EXISTS accounting_document_lines_guard ON accounting.accounting_document_lines;
CREATE TRIGGER accounting_document_lines_guard
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.accounting_document_lines
    FOR EACH ROW EXECUTE FUNCTION accounting.accounting_document_lines_guard();

DROP TRIGGER IF EXISTS accounting_document_events_guard ON accounting.accounting_document_events;
CREATE TRIGGER accounting_document_events_guard
    BEFORE UPDATE OR DELETE ON accounting.accounting_document_events
    FOR EACH ROW EXECUTE FUNCTION accounting.accounting_document_events_guard();

DROP TRIGGER IF EXISTS accounting_documents_company_write ON accounting.accounting_documents;
CREATE TRIGGER accounting_documents_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.accounting_documents
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS accounting_document_lines_company_write ON accounting.accounting_document_lines;
CREATE TRIGGER accounting_document_lines_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.accounting_document_lines
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS accounting_document_events_company_write ON accounting.accounting_document_events;
CREATE TRIGGER accounting_document_events_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.accounting_document_events
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS document_number_sequences_company_write ON accounting.document_number_sequences;
CREATE TRIGGER document_number_sequences_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.document_number_sequences
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
