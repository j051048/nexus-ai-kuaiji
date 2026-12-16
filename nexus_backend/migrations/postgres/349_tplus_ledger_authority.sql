-- compatibility: incremental
-- P2 D1/D3: company-level ledger authority (ours default / external) with
-- controlled switching and append-only events, plus T+ standard export batches
-- (vouchers / trial balance), versioned content, receipts and per-item
-- differences. Also widens the exception pool source_type CHECK to accept
-- 'tplus_export' (receipt differences escalate to the pool; nothing auto-pushes
-- or auto-closes them). Historical migrations 254/348 stay byte-for-byte
-- untouched.
SET LOCAL search_path=accounting,pg_catalog;

-- Widen exception pool source types ------------------------------------------
ALTER TABLE accounting.exception_pool_items
    DROP CONSTRAINT IF EXISTS exception_pool_items_source_type_check;
ALTER TABLE accounting.exception_pool_items
    ADD CONSTRAINT exception_pool_items_source_type_check CHECK (source_type IN (
        'document','document_voucher','case','intelligence','manual','automation','tplus_export'
    ));
ALTER TABLE accounting.exception_pool_sources
    DROP CONSTRAINT IF EXISTS exception_pool_sources_source_type_check;
ALTER TABLE accounting.exception_pool_sources
    ADD CONSTRAINT exception_pool_sources_source_type_check CHECK (source_type IN (
        'document','document_voucher','case','intelligence','manual','automation','tplus_export'
    ));

-- D1: company ledger authority (default ours when no row exists) ------------
CREATE TABLE IF NOT EXISTS accounting.ledger_authority_settings (
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    authority TEXT NOT NULL CHECK (authority IN ('ours','external')),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    reason TEXT NOT NULL CHECK (char_length(btrim(reason)) BETWEEN 2 AND 500),
    updated_by TEXT NOT NULL REFERENCES accounting.users(id),
    updated_at TEXT NOT NULL,
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    PRIMARY KEY (firm_id, company_id)
);

CREATE TABLE IF NOT EXISTS accounting.ledger_authority_events (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    action TEXT NOT NULL CHECK (action IN ('switch_to_ours','switch_to_external')),
    from_authority TEXT NOT NULL CHECK (from_authority IN ('ours','external')),
    to_authority TEXT NOT NULL CHECK (to_authority IN ('ours','external')),
    actor_id TEXT NOT NULL REFERENCES accounting.users(id),
    reason TEXT NOT NULL CHECK (char_length(btrim(reason)) BETWEEN 2 AND 500),
    checks_json TEXT NOT NULL DEFAULT '{}' CHECK (char_length(checks_json) <= 4000),
    created_at TEXT NOT NULL,
    CHECK (from_authority <> to_authority)
);
CREATE INDEX IF NOT EXISTS idx_ledger_authority_events_company
    ON accounting.ledger_authority_events (firm_id, company_id, created_at, id);

-- D3: T+ standard export batches, versions, items, receipts and per-item results
CREATE TABLE IF NOT EXISTS accounting.tplus_export_batches (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    period TEXT NOT NULL CHECK (period ~ '^[0-9]{4}-[0-9]{2}$'),
    dataset TEXT NOT NULL CHECK (dataset IN ('vouchers','trial_balance')),
    format_version TEXT NOT NULL DEFAULT 'tplus-standard-v1'
        CHECK (format_version = 'tplus-standard-v1'),
    idempotency_key TEXT NOT NULL CHECK (char_length(btrim(idempotency_key)) BETWEEN 1 AND 120),
    request_fingerprint TEXT NOT NULL CHECK (char_length(request_fingerprint) = 64),
    current_version INTEGER NOT NULL DEFAULT 1 CHECK (current_version >= 1),
    status TEXT NOT NULL DEFAULT 'exported'
        CHECK (status IN ('exported','receipt_diff','receipt_matched')),
    content_sha256 TEXT NOT NULL CHECK (char_length(content_sha256) = 64),
    filename TEXT NOT NULL CHECK (char_length(btrim(filename)) BETWEEN 4 AND 200),
    row_count INTEGER NOT NULL CHECK (row_count >= 0),
    total_debit_cents BIGINT NOT NULL CHECK (total_debit_cents >= 0),
    total_credit_cents BIGINT NOT NULL CHECK (total_credit_cents >= 0),
    authority_mode TEXT NOT NULL CHECK (authority_mode IN ('ours','external')),
    note TEXT NOT NULL DEFAULT '' CHECK (char_length(note) <= 500),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL REFERENCES accounting.users(id),
    updated_at TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    UNIQUE (firm_id, company_id, book_id, idempotency_key)
);
CREATE INDEX IF NOT EXISTS idx_tplus_export_batches_book
    ON accounting.tplus_export_batches (firm_id, company_id, book_id, created_at, id);
CREATE INDEX IF NOT EXISTS idx_tplus_export_batches_company
    ON accounting.tplus_export_batches (firm_id, company_id, status);

CREATE TABLE IF NOT EXISTS accounting.tplus_export_versions (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    batch_id TEXT NOT NULL REFERENCES accounting.tplus_export_batches(id),
    version INTEGER NOT NULL CHECK (version >= 1),
    content_text TEXT NOT NULL CHECK (char_length(content_text) BETWEEN 1 AND 4000000),
    content_sha256 TEXT NOT NULL CHECK (char_length(content_sha256) = 64),
    filename TEXT NOT NULL CHECK (char_length(btrim(filename)) BETWEEN 4 AND 200),
    row_count INTEGER NOT NULL CHECK (row_count >= 0),
    total_debit_cents BIGINT NOT NULL CHECK (total_debit_cents >= 0),
    total_credit_cents BIGINT NOT NULL CHECK (total_credit_cents >= 0),
    reason TEXT NOT NULL DEFAULT '' CHECK (char_length(reason) <= 500),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    UNIQUE (batch_id, version)
);
CREATE INDEX IF NOT EXISTS idx_tplus_export_versions_batch
    ON accounting.tplus_export_versions (batch_id, version);

CREATE TABLE IF NOT EXISTS accounting.tplus_export_items (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    batch_id TEXT NOT NULL REFERENCES accounting.tplus_export_batches(id),
    batch_version INTEGER NOT NULL CHECK (batch_version >= 1),
    item_key TEXT NOT NULL CHECK (char_length(btrim(item_key)) BETWEEN 1 AND 200),
    row_no INTEGER NOT NULL CHECK (row_no >= 1),
    kind TEXT NOT NULL CHECK (kind IN ('voucher','account')),
    reference_id TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}' CHECK (char_length(payload_json) <= 20000),
    debit_cents BIGINT NOT NULL DEFAULT 0,
    credit_cents BIGINT NOT NULL DEFAULT 0,
    amount_cents BIGINT NOT NULL DEFAULT 0,
    content_hash TEXT NOT NULL CHECK (char_length(content_hash) = 64),
    created_at TEXT NOT NULL,
    UNIQUE (batch_id, batch_version, item_key)
);
CREATE INDEX IF NOT EXISTS idx_tplus_export_items_batch
    ON accounting.tplus_export_items (batch_id, batch_version, row_no);

CREATE TABLE IF NOT EXISTS accounting.tplus_export_receipts (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    batch_id TEXT NOT NULL REFERENCES accounting.tplus_export_batches(id),
    batch_version INTEGER NOT NULL CHECK (batch_version >= 1),
    receipt_ref TEXT NOT NULL CHECK (char_length(btrim(receipt_ref)) BETWEEN 2 AND 120),
    receipt_sha256 TEXT NOT NULL CHECK (char_length(receipt_sha256) = 64),
    content_text TEXT NOT NULL CHECK (char_length(content_text) BETWEEN 1 AND 4000000),
    result_status TEXT NOT NULL CHECK (result_status IN ('matched','diff')),
    matched_count INTEGER NOT NULL CHECK (matched_count >= 0),
    diff_count INTEGER NOT NULL CHECK (diff_count >= 0),
    item_count INTEGER NOT NULL CHECK (item_count >= 0),
    note TEXT NOT NULL DEFAULT '' CHECK (char_length(note) <= 500),
    received_by TEXT NOT NULL REFERENCES accounting.users(id),
    received_at TEXT NOT NULL,
    UNIQUE (batch_id, batch_version, receipt_sha256)
);
CREATE INDEX IF NOT EXISTS idx_tplus_export_receipts_batch
    ON accounting.tplus_export_receipts (batch_id, batch_version);

CREATE TABLE IF NOT EXISTS accounting.tplus_export_receipt_items (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    receipt_id TEXT NOT NULL REFERENCES accounting.tplus_export_receipts(id),
    batch_id TEXT NOT NULL,
    batch_version INTEGER NOT NULL,
    item_key TEXT NOT NULL,
    external_ref TEXT NOT NULL DEFAULT '',
    reported_debit_cents BIGINT,
    reported_credit_cents BIGINT,
    reported_closing_cents BIGINT,
    receipt_status TEXT NOT NULL DEFAULT '' CHECK (receipt_status IN ('','成功','失败')),
    result TEXT NOT NULL CHECK (result IN ('matched','amount_diff','missing','extra','rejected')),
    note TEXT NOT NULL DEFAULT '' CHECK (char_length(note) <= 500),
    exception_item_id TEXT REFERENCES accounting.exception_pool_items(id),
    created_at TEXT NOT NULL,
    UNIQUE (receipt_id, item_key)
);
CREATE INDEX IF NOT EXISTS idx_tplus_export_receipt_items_receipt
    ON accounting.tplus_export_receipt_items (receipt_id, item_key);

-- Row level security ----------------------------------------------------------
ALTER TABLE accounting.ledger_authority_settings ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.ledger_authority_settings FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ledger_authority_settings_tenant ON accounting.ledger_authority_settings;
CREATE POLICY ledger_authority_settings_tenant
    ON accounting.ledger_authority_settings
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.ledger_authority_settings
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.ledger_authority_settings TO accounting_app;

ALTER TABLE accounting.ledger_authority_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.ledger_authority_events FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ledger_authority_events_tenant ON accounting.ledger_authority_events;
CREATE POLICY ledger_authority_events_tenant
    ON accounting.ledger_authority_events
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.ledger_authority_events
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.ledger_authority_events TO accounting_app;

ALTER TABLE accounting.tplus_export_batches ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.tplus_export_batches FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tplus_export_batches_tenant ON accounting.tplus_export_batches;
CREATE POLICY tplus_export_batches_tenant
    ON accounting.tplus_export_batches
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.tplus_export_batches
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.tplus_export_batches TO accounting_app;

ALTER TABLE accounting.tplus_export_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.tplus_export_versions FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tplus_export_versions_tenant ON accounting.tplus_export_versions;
CREATE POLICY tplus_export_versions_tenant
    ON accounting.tplus_export_versions
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.tplus_export_versions
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.tplus_export_versions TO accounting_app;

ALTER TABLE accounting.tplus_export_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.tplus_export_items FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tplus_export_items_tenant ON accounting.tplus_export_items;
CREATE POLICY tplus_export_items_tenant
    ON accounting.tplus_export_items
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.tplus_export_items
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.tplus_export_items TO accounting_app;

ALTER TABLE accounting.tplus_export_receipts ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.tplus_export_receipts FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tplus_export_receipts_tenant ON accounting.tplus_export_receipts;
CREATE POLICY tplus_export_receipts_tenant
    ON accounting.tplus_export_receipts
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.tplus_export_receipts
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.tplus_export_receipts TO accounting_app;

ALTER TABLE accounting.tplus_export_receipt_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.tplus_export_receipt_items FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tplus_export_receipt_items_tenant ON accounting.tplus_export_receipt_items;
CREATE POLICY tplus_export_receipt_items_tenant
    ON accounting.tplus_export_receipt_items
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.tplus_export_receipt_items
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.tplus_export_receipt_items TO accounting_app;

-- Guard functions -------------------------------------------------------------
CREATE OR REPLACE FUNCTION accounting.ledger_authority_settings_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'ledger authority settings cannot be deleted'
            USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NOT EXISTS (
            SELECT 1 FROM accounting.firm_clients fc
            JOIN accounting.companies c ON c.id = fc.company_id
            WHERE fc.firm_id = NEW.firm_id
              AND fc.company_id = NEW.company_id
              AND fc.status = 'active'
              AND c.status = 'active'
        ) THEN
            RAISE EXCEPTION 'ledger authority company must belong to an active firm client'
                USING ERRCODE='55000';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.firm_id <> OLD.firm_id
        OR NEW.company_id <> OLD.company_id
        OR NEW.created_by <> OLD.created_by
        OR NEW.created_at <> OLD.created_at
        OR NEW.version <= OLD.version
        OR NEW.authority = OLD.authority
    THEN
        RAISE EXCEPTION 'ledger authority identity is immutable and every update must switch mode'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.ledger_authority_settings_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS ledger_authority_settings_guard_trg ON accounting.ledger_authority_settings;
CREATE TRIGGER ledger_authority_settings_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.ledger_authority_settings
    FOR EACH ROW EXECUTE FUNCTION accounting.ledger_authority_settings_guard();

CREATE OR REPLACE FUNCTION accounting.ledger_authority_events_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'ledger authority events are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.ledger_authority_settings s
        WHERE s.firm_id = NEW.firm_id
          AND s.company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'ledger authority event must reference an existing setting in the same company'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.ledger_authority_events_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS ledger_authority_events_guard_trg ON accounting.ledger_authority_events;
CREATE TRIGGER ledger_authority_events_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.ledger_authority_events
    FOR EACH ROW EXECUTE FUNCTION accounting.ledger_authority_events_guard();

CREATE OR REPLACE FUNCTION accounting.tplus_export_batches_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'tplus export batches cannot be deleted'
            USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NOT EXISTS (
            SELECT 1 FROM accounting.books b
            WHERE b.id = NEW.book_id
              AND b.firm_id = NEW.firm_id
              AND b.company_id = NEW.company_id
              AND b.period = NEW.period
        ) THEN
            RAISE EXCEPTION 'tplus export batch must reference a book in the same company and period'
                USING ERRCODE='55000';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id <> OLD.id
        OR NEW.firm_id <> OLD.firm_id
        OR NEW.company_id <> OLD.company_id
        OR NEW.book_id <> OLD.book_id
        OR NEW.period <> OLD.period
        OR NEW.dataset <> OLD.dataset
        OR NEW.format_version <> OLD.format_version
        OR NEW.idempotency_key <> OLD.idempotency_key
        OR NEW.request_fingerprint <> OLD.request_fingerprint
        OR NEW.authority_mode <> OLD.authority_mode
        OR NEW.created_by <> OLD.created_by
        OR NEW.created_at <> OLD.created_at
        OR NEW.version <= OLD.version
        OR NEW.current_version NOT IN (OLD.current_version, OLD.current_version + 1)
        OR (NEW.current_version = OLD.current_version + 1 AND NEW.status <> 'exported')
        OR (OLD.status = 'receipt_matched' AND (
            NEW.status <> 'receipt_matched'
            OR NEW.current_version <> OLD.current_version
        ))
        OR ((NEW.content_sha256 <> OLD.content_sha256
            OR NEW.filename <> OLD.filename
            OR NEW.row_count <> OLD.row_count
            OR NEW.total_debit_cents <> OLD.total_debit_cents
            OR NEW.total_credit_cents <> OLD.total_credit_cents)
            AND NEW.current_version = OLD.current_version)
    THEN
        RAISE EXCEPTION 'tplus export batch update violates versioned export rules'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.tplus_export_batches_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS tplus_export_batches_guard_trg ON accounting.tplus_export_batches;
CREATE TRIGGER tplus_export_batches_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_export_batches
    FOR EACH ROW EXECUTE FUNCTION accounting.tplus_export_batches_guard();

CREATE OR REPLACE FUNCTION accounting.tplus_export_versions_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'tplus export versions are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.tplus_export_batches b
        WHERE b.id = NEW.batch_id
          AND b.firm_id = NEW.firm_id
          AND b.company_id = NEW.company_id
          AND NEW.version BETWEEN 1 AND b.current_version + 1
    ) THEN
        RAISE EXCEPTION 'tplus export version must reference its batch in the same company'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.tplus_export_versions_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS tplus_export_versions_guard_trg ON accounting.tplus_export_versions;
CREATE TRIGGER tplus_export_versions_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_export_versions
    FOR EACH ROW EXECUTE FUNCTION accounting.tplus_export_versions_guard();

CREATE OR REPLACE FUNCTION accounting.tplus_export_items_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'tplus export items are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.tplus_export_versions v
        WHERE v.batch_id = NEW.batch_id
          AND v.version = NEW.batch_version
          AND v.firm_id = NEW.firm_id
          AND v.company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'tplus export item must reference a version in the same company'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.tplus_export_items_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS tplus_export_items_guard_trg ON accounting.tplus_export_items;
CREATE TRIGGER tplus_export_items_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_export_items
    FOR EACH ROW EXECUTE FUNCTION accounting.tplus_export_items_guard();

CREATE OR REPLACE FUNCTION accounting.tplus_export_receipts_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'tplus export receipts are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.tplus_export_batches b
        JOIN accounting.tplus_export_versions v
          ON v.batch_id = b.id AND v.version = NEW.batch_version
        WHERE b.id = NEW.batch_id
          AND b.firm_id = NEW.firm_id
          AND b.company_id = NEW.company_id
          AND b.current_version = NEW.batch_version
          AND v.firm_id = NEW.firm_id
          AND v.company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'tplus export receipt must reference the current version of its batch'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.tplus_export_receipts_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS tplus_export_receipts_guard_trg ON accounting.tplus_export_receipts;
CREATE TRIGGER tplus_export_receipts_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_export_receipts
    FOR EACH ROW EXECUTE FUNCTION accounting.tplus_export_receipts_guard();

CREATE OR REPLACE FUNCTION accounting.tplus_export_receipt_items_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'tplus export receipt items are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.tplus_export_receipts r
        WHERE r.id = NEW.receipt_id
          AND r.firm_id = NEW.firm_id
          AND r.company_id = NEW.company_id
          AND r.batch_id = NEW.batch_id
          AND r.batch_version = NEW.batch_version
    ) THEN
        RAISE EXCEPTION 'tplus export receipt item must reference a receipt in the same company'
            USING ERRCODE='55000';
    END IF;
    IF NEW.exception_item_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM accounting.exception_pool_items e
        WHERE e.id = NEW.exception_item_id
          AND e.firm_id = NEW.firm_id
          AND e.company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'tplus export receipt item must reference an exception item in the same company'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.tplus_export_receipt_items_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS tplus_export_receipt_items_guard_trg ON accounting.tplus_export_receipt_items;
CREATE TRIGGER tplus_export_receipt_items_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_export_receipt_items
    FOR EACH ROW EXECUTE FUNCTION accounting.tplus_export_receipt_items_guard();

-- Company write gate triggers -------------------------------------------------
DROP TRIGGER IF EXISTS ledger_authority_settings_company_write ON accounting.ledger_authority_settings;
CREATE TRIGGER ledger_authority_settings_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.ledger_authority_settings
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS ledger_authority_events_company_write ON accounting.ledger_authority_events;
CREATE TRIGGER ledger_authority_events_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.ledger_authority_events
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS tplus_export_batches_company_write ON accounting.tplus_export_batches;
CREATE TRIGGER tplus_export_batches_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_export_batches
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS tplus_export_versions_company_write ON accounting.tplus_export_versions;
CREATE TRIGGER tplus_export_versions_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_export_versions
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS tplus_export_items_company_write ON accounting.tplus_export_items;
CREATE TRIGGER tplus_export_items_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_export_items
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS tplus_export_receipts_company_write ON accounting.tplus_export_receipts;
CREATE TRIGGER tplus_export_receipts_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_export_receipts
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS tplus_export_receipt_items_company_write ON accounting.tplus_export_receipt_items;
CREATE TRIGGER tplus_export_receipt_items_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_export_receipt_items
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
