-- compatibility: incremental
-- P2 C2–C4: extend connector channels to 出管 (contract / receivable / receipt /
-- settlement / payment ledger), bank statement / receipt and 泛微 OA (paid list /
-- approval); bind import tasks to a book and to daily-incremental / month-end-full
-- sync modes; record business-engine linkage (connector_record_links) and exact
-- bank receipt matches (connector_bank_matches). Mirrors SQLite 253.
SET LOCAL search_path=accounting,pg_catalog;

-- Widen channel CHECK constraints on existing connector tables ---------------
ALTER TABLE accounting.connector_channels DROP CONSTRAINT IF EXISTS connector_channels_channel_check;
ALTER TABLE accounting.connector_channels ADD CONSTRAINT connector_channels_channel_check CHECK (channel IN (
    'tax_invoice_list','tplus_opening','chuguan_contract','chuguan_receivable',
    'chuguan_receipt','chuguan_settlement','chuguan_payment','bank_statement',
    'bank_receipt','weaver_oa_paid','weaver_oa_approval'
));

ALTER TABLE accounting.connector_templates DROP CONSTRAINT IF EXISTS connector_templates_channel_check;
ALTER TABLE accounting.connector_templates ADD CONSTRAINT connector_templates_channel_check CHECK (channel IN (
    'tax_invoice_list','tplus_opening','chuguan_contract','chuguan_receivable',
    'chuguan_receipt','chuguan_settlement','chuguan_payment','bank_statement',
    'bank_receipt','weaver_oa_paid','weaver_oa_approval'
));

ALTER TABLE accounting.connector_imports DROP CONSTRAINT IF EXISTS connector_imports_channel_check;
ALTER TABLE accounting.connector_imports ADD CONSTRAINT connector_imports_channel_check CHECK (channel IN (
    'tax_invoice_list','tplus_opening','chuguan_contract','chuguan_receivable',
    'chuguan_receipt','chuguan_settlement','chuguan_payment','bank_statement',
    'bank_receipt','weaver_oa_paid','weaver_oa_approval'
));

ALTER TABLE accounting.connector_records DROP CONSTRAINT IF EXISTS connector_records_channel_check;
ALTER TABLE accounting.connector_records ADD CONSTRAINT connector_records_channel_check CHECK (channel IN (
    'tax_invoice_list','tplus_opening','chuguan_contract','chuguan_receivable',
    'chuguan_receipt','chuguan_settlement','chuguan_payment','bank_statement',
    'bank_receipt','weaver_oa_paid','weaver_oa_approval'
));

ALTER TABLE accounting.connector_errors DROP CONSTRAINT IF EXISTS connector_errors_channel_check;
ALTER TABLE accounting.connector_errors ADD CONSTRAINT connector_errors_channel_check CHECK (channel IN (
    'tax_invoice_list','tplus_opening','chuguan_contract','chuguan_receivable',
    'chuguan_receipt','chuguan_settlement','chuguan_payment','bank_statement',
    'bank_receipt','weaver_oa_paid','weaver_oa_approval'
));

ALTER TABLE accounting.connector_audit_events DROP CONSTRAINT IF EXISTS connector_audit_events_channel_check;
ALTER TABLE accounting.connector_audit_events ADD CONSTRAINT connector_audit_events_channel_check CHECK (
    channel IS NULL OR channel IN (
        'tax_invoice_list','tplus_opening','chuguan_contract','chuguan_receivable',
        'chuguan_receipt','chuguan_settlement','chuguan_payment','bank_statement',
        'bank_receipt','weaver_oa_paid','weaver_oa_approval'
    )
);

-- Import tasks: book binding and sync mode -------------------------------------
ALTER TABLE accounting.connector_imports
    ADD COLUMN IF NOT EXISTS book_id TEXT REFERENCES accounting.books(id);
ALTER TABLE accounting.connector_imports
    ADD COLUMN IF NOT EXISTS sync_mode TEXT NOT NULL DEFAULT 'incremental';
ALTER TABLE accounting.connector_imports
    ADD COLUMN IF NOT EXISTS summary_json TEXT NOT NULL DEFAULT '{}';
ALTER TABLE accounting.connector_imports DROP CONSTRAINT IF EXISTS connector_imports_sync_mode_check;
ALTER TABLE accounting.connector_imports ADD CONSTRAINT connector_imports_sync_mode_check
    CHECK (sync_mode IN ('incremental','full'));

-- Errors: linked exception-pool item --------------------------------------------
ALTER TABLE accounting.connector_errors
    ADD COLUMN IF NOT EXISTS exception_item_id TEXT REFERENCES accounting.exception_pool_items(id);

-- Business-engine linkage --------------------------------------------------------
CREATE TABLE IF NOT EXISTS accounting.connector_record_links (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    channel TEXT NOT NULL CHECK (channel IN (
        'tax_invoice_list','tplus_opening','chuguan_contract','chuguan_receivable',
        'chuguan_receipt','chuguan_settlement','chuguan_payment','bank_statement',
        'bank_receipt','weaver_oa_paid','weaver_oa_approval'
    )),
    book_id TEXT REFERENCES accounting.books(id),
    record_id TEXT NOT NULL REFERENCES accounting.connector_records(id),
    engine TEXT NOT NULL CHECK (engine IN (
        'payment_ledger','bank_statement','bank_receipt_match','subledger',
        'contract_register','receivable_register','oa_approval'
    )),
    entity_type TEXT NOT NULL CHECK (char_length(entity_type) BETWEEN 1 AND 60),
    entity_id TEXT NOT NULL DEFAULT '' CHECK (char_length(entity_id) <= 100),
    status TEXT NOT NULL CHECK (status IN (
        'linked','unlinked','exception','manual','matched','registered'
    )),
    detail_json TEXT NOT NULL DEFAULT '{}',
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_connector_record_links_scope
    ON accounting.connector_record_links (firm_id, company_id, channel, created_at);
CREATE INDEX IF NOT EXISTS idx_connector_record_links_record
    ON accounting.connector_record_links (record_id, created_at, id);

-- Bank receipt matching (exact five-field, unique candidate only) ----------------
CREATE TABLE IF NOT EXISTS accounting.connector_bank_matches (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    receipt_record_id TEXT NOT NULL REFERENCES accounting.connector_records(id),
    receipt_external_key TEXT NOT NULL CHECK (char_length(btrim(receipt_external_key)) BETWEEN 1 AND 200),
    statement_record_id TEXT REFERENCES accounting.connector_records(id),
    statement_line_id TEXT REFERENCES accounting.bank_statement_lines(id),
    status TEXT NOT NULL CHECK (status IN ('matched','manual')),
    reason TEXT NOT NULL DEFAULT '' CHECK (char_length(reason) <= 60),
    detail_json TEXT NOT NULL DEFAULT '{}',
    exception_item_id TEXT REFERENCES accounting.exception_pool_items(id),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL REFERENCES accounting.users(id),
    updated_at TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    UNIQUE (firm_id, company_id, book_id, receipt_record_id),
    CHECK (status <> 'matched' OR (statement_line_id IS NOT NULL AND reason = '')),
    CHECK (status <> 'manual' OR (statement_line_id IS NULL AND reason <> ''))
);
CREATE INDEX IF NOT EXISTS idx_connector_bank_matches_scope
    ON accounting.connector_bank_matches (firm_id, company_id, book_id, status);
CREATE INDEX IF NOT EXISTS idx_connector_bank_matches_receipt
    ON accounting.connector_bank_matches (receipt_record_id, created_at);

-- Row level security ------------------------------------------------------------
ALTER TABLE accounting.connector_record_links ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.connector_record_links FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS connector_record_links_tenant ON accounting.connector_record_links;
CREATE POLICY connector_record_links_tenant
    ON accounting.connector_record_links
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.connector_record_links
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.connector_record_links TO accounting_app;

ALTER TABLE accounting.connector_bank_matches ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.connector_bank_matches FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS connector_bank_matches_tenant ON accounting.connector_bank_matches;
CREATE POLICY connector_bank_matches_tenant
    ON accounting.connector_bank_matches
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.connector_bank_matches
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.connector_bank_matches TO accounting_app;

-- Guard functions ----------------------------------------------------------------
CREATE OR REPLACE FUNCTION accounting.connector_imports_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'connector imports cannot be deleted'
            USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NOT EXISTS (
            SELECT 1 FROM accounting.connector_templates t
            WHERE t.id = NEW.template_id
              AND t.firm_id = NEW.firm_id
              AND t.company_id = NEW.company_id
              AND t.channel = NEW.channel
        ) THEN
            RAISE EXCEPTION 'connector import template must belong to the same company and channel'
                USING ERRCODE='55000';
        END IF;
        IF NEW.book_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM accounting.books b
            WHERE b.id = NEW.book_id
              AND b.firm_id = NEW.firm_id
              AND b.company_id = NEW.company_id
        ) THEN
            RAISE EXCEPTION 'connector import book must belong to the same company'
                USING ERRCODE='55000';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id <> OLD.id
        OR NEW.firm_id <> OLD.firm_id
        OR NEW.company_id <> OLD.company_id
        OR NEW.channel <> OLD.channel
        OR NEW.template_id <> OLD.template_id
        OR NEW.filename <> OLD.filename
        OR NEW.file_sha256 <> OLD.file_sha256
        OR NEW.idempotency_key <> OLD.idempotency_key
        OR NEW.book_id IS DISTINCT FROM OLD.book_id
        OR NEW.sync_mode <> OLD.sync_mode
        OR NEW.created_by <> OLD.created_by
        OR NEW.created_at <> OLD.created_at
        OR (OLD.state <> 'queued' AND (
            NEW.content_text <> OLD.content_text OR NEW.file_size <> OLD.file_size
        ))
    THEN
        RAISE EXCEPTION 'connector import identity is immutable'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.connector_imports_guard() FROM PUBLIC;

CREATE OR REPLACE FUNCTION accounting.connector_errors_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'connector errors cannot be deleted'
            USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NOT EXISTS (
            SELECT 1 FROM accounting.connector_imports i
            JOIN accounting.connector_import_rows r ON r.id = NEW.row_id
            WHERE i.id = NEW.import_id
              AND i.firm_id = NEW.firm_id
              AND i.company_id = NEW.company_id
              AND i.channel = NEW.channel
              AND r.import_id = i.id
              AND r.row_number = NEW.row_number
        ) THEN
            RAISE EXCEPTION 'connector error must reference an import row in the same company'
                USING ERRCODE='55000';
        END IF;
        IF NEW.exception_item_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM accounting.exception_pool_items e
            WHERE e.id = NEW.exception_item_id
              AND e.firm_id = NEW.firm_id
              AND e.company_id = NEW.company_id
        ) THEN
            RAISE EXCEPTION 'connector error exception item must belong to the same company'
                USING ERRCODE='55000';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id <> OLD.id
        OR NEW.firm_id <> OLD.firm_id
        OR NEW.company_id <> OLD.company_id
        OR NEW.channel <> OLD.channel
        OR NEW.import_id <> OLD.import_id
        OR NEW.row_id <> OLD.row_id
        OR NEW.row_number <> OLD.row_number
        OR NEW.created_by <> OLD.created_by
        OR NEW.created_at <> OLD.created_at
        OR (OLD.exception_item_id IS NOT NULL AND NEW.exception_item_id IS DISTINCT FROM OLD.exception_item_id)
    THEN
        RAISE EXCEPTION 'connector error identity is immutable'
            USING ERRCODE='55000';
    END IF;
    IF NEW.exception_item_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM accounting.exception_pool_items e
        WHERE e.id = NEW.exception_item_id
          AND e.firm_id = NEW.firm_id
          AND e.company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'connector error exception item must belong to the same company'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.connector_errors_guard() FROM PUBLIC;

CREATE OR REPLACE FUNCTION accounting.connector_record_links_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'connector record links are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.connector_records r
        WHERE r.id = NEW.record_id
          AND r.firm_id = NEW.firm_id
          AND r.company_id = NEW.company_id
          AND r.channel = NEW.channel
    ) THEN
        RAISE EXCEPTION 'connector record link must reference a record in the same company and channel'
            USING ERRCODE='55000';
    END IF;
    IF NEW.book_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM accounting.books b
        WHERE b.id = NEW.book_id
          AND b.firm_id = NEW.firm_id
          AND b.company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'connector record link book must belong to the same company'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.connector_record_links_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS connector_record_links_guard_trg ON accounting.connector_record_links;
CREATE TRIGGER connector_record_links_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.connector_record_links
    FOR EACH ROW EXECUTE FUNCTION accounting.connector_record_links_guard();

CREATE OR REPLACE FUNCTION accounting.connector_bank_matches_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'connector bank matches cannot be deleted'
            USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NOT EXISTS (
            SELECT 1 FROM accounting.connector_records r
            WHERE r.id = NEW.receipt_record_id
              AND r.firm_id = NEW.firm_id
              AND r.company_id = NEW.company_id
              AND r.channel = 'bank_receipt'
        ) THEN
            RAISE EXCEPTION 'connector bank match must reference a bank receipt in the same company'
                USING ERRCODE='55000';
        END IF;
        IF NOT EXISTS (
            SELECT 1 FROM accounting.books b
            WHERE b.id = NEW.book_id
              AND b.firm_id = NEW.firm_id
              AND b.company_id = NEW.company_id
        ) THEN
            RAISE EXCEPTION 'connector bank match book must belong to the same company'
                USING ERRCODE='55000';
        END IF;
        IF NEW.statement_record_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM accounting.connector_records r
            WHERE r.id = NEW.statement_record_id
              AND r.firm_id = NEW.firm_id
              AND r.company_id = NEW.company_id
              AND r.channel = 'bank_statement'
        ) THEN
            RAISE EXCEPTION 'connector bank match statement record must be a bank statement in the same company'
                USING ERRCODE='55000';
        END IF;
        IF NEW.statement_line_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM accounting.bank_statement_lines l
            WHERE l.id = NEW.statement_line_id
              AND l.book_id = NEW.book_id
        ) THEN
            RAISE EXCEPTION 'connector bank match statement line must belong to the same book'
                USING ERRCODE='55000';
        END IF;
        IF NEW.exception_item_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM accounting.exception_pool_items e
            WHERE e.id = NEW.exception_item_id
              AND e.firm_id = NEW.firm_id
              AND e.company_id = NEW.company_id
        ) THEN
            RAISE EXCEPTION 'connector bank match exception item must belong to the same company'
                USING ERRCODE='55000';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id <> OLD.id
        OR NEW.firm_id <> OLD.firm_id
        OR NEW.company_id <> OLD.company_id
        OR NEW.book_id <> OLD.book_id
        OR NEW.receipt_record_id <> OLD.receipt_record_id
        OR NEW.receipt_external_key <> OLD.receipt_external_key
        OR NEW.created_by <> OLD.created_by
        OR NEW.created_at <> OLD.created_at
        OR NEW.version <= OLD.version
        OR (OLD.status = 'matched' AND (
            NEW.status <> OLD.status
            OR NEW.statement_line_id IS DISTINCT FROM OLD.statement_line_id
            OR NEW.statement_record_id IS DISTINCT FROM OLD.statement_record_id
            OR NEW.reason <> OLD.reason
            OR NEW.detail_json <> OLD.detail_json
        ))
    THEN
        RAISE EXCEPTION 'connector bank match update violates append-only linkage rules'
            USING ERRCODE='55000';
    END IF;
    IF NEW.statement_line_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM accounting.bank_statement_lines l
        WHERE l.id = NEW.statement_line_id
          AND l.book_id = NEW.book_id
    ) THEN
        RAISE EXCEPTION 'connector bank match statement line must belong to the same book'
            USING ERRCODE='55000';
    END IF;
    IF NEW.exception_item_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM accounting.exception_pool_items e
        WHERE e.id = NEW.exception_item_id
          AND e.firm_id = NEW.firm_id
          AND e.company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'connector bank match exception item must belong to the same company'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.connector_bank_matches_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS connector_bank_matches_guard_trg ON accounting.connector_bank_matches;
CREATE TRIGGER connector_bank_matches_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.connector_bank_matches
    FOR EACH ROW EXECUTE FUNCTION accounting.connector_bank_matches_guard();

-- Company write gate triggers ----------------------------------------------------
DROP TRIGGER IF EXISTS connector_record_links_company_write ON accounting.connector_record_links;
CREATE TRIGGER connector_record_links_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.connector_record_links
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS connector_bank_matches_company_write ON accounting.connector_bank_matches;
CREATE TRIGGER connector_bank_matches_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.connector_bank_matches
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
