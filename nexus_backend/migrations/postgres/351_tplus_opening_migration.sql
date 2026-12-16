-- compatibility: incremental
-- P2 D2: T+ opening migration batches (accounts, opening balances, open items,
-- assets, contracts/leases) with immutable raw uploads, versioned normalized
-- snapshots, per-item verification differences, independent freeze receipts
-- (fingerprint + hash) and append-only events. Historical migrations are not
-- modified; nothing here touches current ledger balances or vouchers.
CREATE TABLE IF NOT EXISTS accounting.tplus_opening_batches (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    ledger_id TEXT NOT NULL REFERENCES accounting.ledgers(id),
    cutover_period TEXT NOT NULL CHECK (cutover_period ~ '^20[0-9]{2}-(0[1-9]|1[0-2])$'),
    source_system_key TEXT NOT NULL CHECK (char_length(btrim(source_system_key)) BETWEEN 1 AND 100),
    external_book_id TEXT NOT NULL CHECK (char_length(btrim(external_book_id)) BETWEEN 1 AND 100),
    status TEXT NOT NULL DEFAULT 'collecting' CHECK (
        status IN ('collecting', 'ready', 'blocked', 'frozen')
    ),
    latest_version INTEGER NOT NULL DEFAULT 0 CHECK (latest_version >= 0),
    frozen_version INTEGER CHECK (frozen_version IS NULL OR frozen_version >= 1),
    frozen_fingerprint TEXT CHECK (
        frozen_fingerprint IS NULL OR char_length(frozen_fingerprint) = 64
    ),
    create_key TEXT NOT NULL CHECK (char_length(btrim(create_key)) BETWEEN 8 AND 120),
    create_fingerprint TEXT NOT NULL CHECK (char_length(create_fingerprint) = 64),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL REFERENCES accounting.users(id),
    updated_at TEXT NOT NULL,
    UNIQUE (book_id, create_key),
    CHECK (
        status <> 'frozen'
        OR (
            frozen_version IS NOT NULL
            AND frozen_fingerprint IS NOT NULL
            AND frozen_version = latest_version
        )
    )
);
CREATE INDEX IF NOT EXISTS idx_tplus_opening_batches_book
    ON accounting.tplus_opening_batches (book_id, created_at);

CREATE TABLE IF NOT EXISTS accounting.tplus_opening_uploads (
    id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES accounting.tplus_opening_batches(id),
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    category TEXT NOT NULL CHECK (
        category IN ('accounts', 'balances', 'open_items', 'assets', 'contracts_leases')
    ),
    filename TEXT NOT NULL CHECK (char_length(btrim(filename)) BETWEEN 1 AND 150),
    storage_key TEXT NOT NULL,
    sha256 TEXT NOT NULL CHECK (char_length(sha256) = 64),
    size_bytes INTEGER NOT NULL CHECK (size_bytes > 0 AND size_bytes <= 10485760),
    media_type TEXT NOT NULL,
    upload_key TEXT NOT NULL CHECK (char_length(btrim(upload_key)) BETWEEN 8 AND 120),
    uploaded_by TEXT NOT NULL REFERENCES accounting.users(id),
    uploaded_at TEXT NOT NULL,
    UNIQUE (batch_id, upload_key)
);
CREATE INDEX IF NOT EXISTS idx_tplus_opening_uploads_batch
    ON accounting.tplus_opening_uploads (batch_id, category, uploaded_at);

CREATE TABLE IF NOT EXISTS accounting.tplus_opening_files (
    batch_id TEXT NOT NULL REFERENCES accounting.tplus_opening_batches(id),
    category TEXT NOT NULL CHECK (
        category IN ('accounts', 'balances', 'open_items', 'assets', 'contracts_leases')
    ),
    upload_id TEXT NOT NULL REFERENCES accounting.tplus_opening_uploads(id),
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    updated_by TEXT NOT NULL REFERENCES accounting.users(id),
    updated_at TEXT NOT NULL,
    PRIMARY KEY (batch_id, category)
);

CREATE TABLE IF NOT EXISTS accounting.tplus_opening_versions (
    id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES accounting.tplus_opening_batches(id),
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    version INTEGER NOT NULL CHECK (version >= 1),
    source_fingerprint TEXT NOT NULL CHECK (char_length(source_fingerprint) = 64),
    snapshot_sha256 TEXT NOT NULL CHECK (char_length(snapshot_sha256) = 64),
    result TEXT NOT NULL CHECK (result IN ('ready', 'blocked')),
    blocking_count INTEGER NOT NULL CHECK (blocking_count >= 0),
    warning_count INTEGER NOT NULL CHECK (warning_count >= 0),
    record_count INTEGER NOT NULL CHECK (record_count >= 0),
    report_json TEXT NOT NULL,
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    UNIQUE (batch_id, version)
);
CREATE INDEX IF NOT EXISTS idx_tplus_opening_versions_batch
    ON accounting.tplus_opening_versions (batch_id, version);

CREATE TABLE IF NOT EXISTS accounting.tplus_opening_records (
    id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES accounting.tplus_opening_batches(id),
    version_id TEXT NOT NULL REFERENCES accounting.tplus_opening_versions(id),
    version INTEGER NOT NULL CHECK (version >= 1),
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    category TEXT NOT NULL CHECK (
        category IN ('accounts', 'balances', 'open_items', 'assets', 'contracts_leases')
    ),
    external_key TEXT NOT NULL CHECK (char_length(btrim(external_key)) BETWEEN 1 AND 200),
    fingerprint TEXT NOT NULL CHECK (char_length(fingerprint) = 64),
    payload_json TEXT NOT NULL,
    row_number INTEGER NOT NULL CHECK (row_number >= 1),
    created_at TEXT NOT NULL,
    UNIQUE (version_id, category, external_key)
);
CREATE INDEX IF NOT EXISTS idx_tplus_opening_records_version
    ON accounting.tplus_opening_records (version_id, category, external_key);

CREATE TABLE IF NOT EXISTS accounting.tplus_opening_differences (
    id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES accounting.tplus_opening_batches(id),
    version_id TEXT NOT NULL REFERENCES accounting.tplus_opening_versions(id),
    version INTEGER NOT NULL CHECK (version >= 1),
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    category TEXT NOT NULL DEFAULT '',
    external_key TEXT NOT NULL DEFAULT '',
    check_code TEXT NOT NULL CHECK (char_length(btrim(check_code)) BETWEEN 1 AND 60),
    severity TEXT NOT NULL CHECK (severity IN ('blocking', 'warning')),
    message TEXT NOT NULL CHECK (char_length(btrim(message)) BETWEEN 1 AND 500),
    row_number INTEGER NOT NULL DEFAULT 0 CHECK (row_number >= 0),
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tplus_opening_differences_version
    ON accounting.tplus_opening_differences (version_id, check_code);

CREATE TABLE IF NOT EXISTS accounting.tplus_opening_receipts (
    id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL UNIQUE REFERENCES accounting.tplus_opening_batches(id),
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    version INTEGER NOT NULL CHECK (version >= 1),
    snapshot_sha256 TEXT NOT NULL CHECK (char_length(snapshot_sha256) = 64),
    receipt_sha256 TEXT NOT NULL CHECK (char_length(receipt_sha256) = 64),
    frozen_by TEXT NOT NULL REFERENCES accounting.users(id),
    frozen_at TEXT NOT NULL,
    reason TEXT NOT NULL CHECK (char_length(btrim(reason)) BETWEEN 1 AND 1000),
    note TEXT NOT NULL DEFAULT '' CHECK (char_length(note) <= 500)
);

CREATE TABLE IF NOT EXISTS accounting.tplus_opening_events (
    id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES accounting.tplus_opening_batches(id),
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    action TEXT NOT NULL CHECK (char_length(btrim(action)) BETWEEN 1 AND 80),
    actor_id TEXT NOT NULL REFERENCES accounting.users(id),
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tplus_opening_events_batch
    ON accounting.tplus_opening_events (batch_id, created_at);

-- Row level security ----------------------------------------------------------
ALTER TABLE accounting.tplus_opening_batches ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.tplus_opening_batches FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tplus_opening_batches_tenant ON accounting.tplus_opening_batches;
CREATE POLICY tplus_opening_batches_tenant
    ON accounting.tplus_opening_batches
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.tplus_opening_batches
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.tplus_opening_batches TO accounting_app;

ALTER TABLE accounting.tplus_opening_uploads ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.tplus_opening_uploads FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tplus_opening_uploads_tenant ON accounting.tplus_opening_uploads;
CREATE POLICY tplus_opening_uploads_tenant
    ON accounting.tplus_opening_uploads
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.tplus_opening_uploads
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.tplus_opening_uploads TO accounting_app;

ALTER TABLE accounting.tplus_opening_files ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.tplus_opening_files FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tplus_opening_files_tenant ON accounting.tplus_opening_files;
CREATE POLICY tplus_opening_files_tenant
    ON accounting.tplus_opening_files
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.tplus_opening_files
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.tplus_opening_files TO accounting_app;

ALTER TABLE accounting.tplus_opening_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.tplus_opening_versions FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tplus_opening_versions_tenant ON accounting.tplus_opening_versions;
CREATE POLICY tplus_opening_versions_tenant
    ON accounting.tplus_opening_versions
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.tplus_opening_versions
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.tplus_opening_versions TO accounting_app;

ALTER TABLE accounting.tplus_opening_records ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.tplus_opening_records FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tplus_opening_records_tenant ON accounting.tplus_opening_records;
CREATE POLICY tplus_opening_records_tenant
    ON accounting.tplus_opening_records
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.tplus_opening_records
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.tplus_opening_records TO accounting_app;

ALTER TABLE accounting.tplus_opening_differences ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.tplus_opening_differences FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tplus_opening_differences_tenant ON accounting.tplus_opening_differences;
CREATE POLICY tplus_opening_differences_tenant
    ON accounting.tplus_opening_differences
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.tplus_opening_differences
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.tplus_opening_differences TO accounting_app;

ALTER TABLE accounting.tplus_opening_receipts ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.tplus_opening_receipts FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tplus_opening_receipts_tenant ON accounting.tplus_opening_receipts;
CREATE POLICY tplus_opening_receipts_tenant
    ON accounting.tplus_opening_receipts
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.tplus_opening_receipts
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.tplus_opening_receipts TO accounting_app;

ALTER TABLE accounting.tplus_opening_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.tplus_opening_events FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tplus_opening_events_tenant ON accounting.tplus_opening_events;
CREATE POLICY tplus_opening_events_tenant
    ON accounting.tplus_opening_events
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.tplus_opening_events
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.tplus_opening_events TO accounting_app;

-- Guard functions -------------------------------------------------------------
CREATE OR REPLACE FUNCTION accounting.tplus_opening_batches_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'tplus opening batches are never deleted'
            USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'UPDATE' THEN
        IF OLD.status = 'frozen' THEN
            RAISE EXCEPTION 'frozen tplus opening batch is immutable'
                USING ERRCODE='55000';
        END IF;
        IF NEW.firm_id IS DISTINCT FROM OLD.firm_id
            OR NEW.company_id IS DISTINCT FROM OLD.company_id
            OR NEW.book_id IS DISTINCT FROM OLD.book_id
            OR NEW.ledger_id IS DISTINCT FROM OLD.ledger_id
            OR NEW.cutover_period IS DISTINCT FROM OLD.cutover_period
            OR NEW.source_system_key IS DISTINCT FROM OLD.source_system_key
            OR NEW.external_book_id IS DISTINCT FROM OLD.external_book_id
            OR NEW.create_key IS DISTINCT FROM OLD.create_key
            OR NEW.create_fingerprint IS DISTINCT FROM OLD.create_fingerprint
            OR NEW.created_by IS DISTINCT FROM OLD.created_by
            OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
            RAISE EXCEPTION 'tplus opening batch identity is immutable'
                USING ERRCODE='55000';
        END IF;
        IF NEW.version < OLD.version
            OR NEW.latest_version < OLD.latest_version
            OR (OLD.frozen_version IS NOT NULL
                AND NEW.frozen_version IS DISTINCT FROM OLD.frozen_version)
            OR (OLD.frozen_fingerprint IS NOT NULL
                AND NEW.frozen_fingerprint IS DISTINCT FROM OLD.frozen_fingerprint) THEN
            RAISE EXCEPTION 'tplus opening batch versions are monotonic'
                USING ERRCODE='55000';
        END IF;
        IF NEW.status = 'frozen' AND OLD.status <> 'frozen' THEN
            IF NEW.frozen_version IS NULL
                OR NEW.frozen_version <> NEW.latest_version
                OR NEW.frozen_fingerprint IS NULL
                OR NOT EXISTS (
                    SELECT 1 FROM accounting.tplus_opening_versions v
                    WHERE v.batch_id = NEW.id AND v.version = NEW.frozen_version
                      AND v.result = 'ready' AND v.snapshot_sha256 = NEW.frozen_fingerprint
                )
                OR NOT EXISTS (
                    SELECT 1 FROM accounting.tplus_opening_receipts r
                    WHERE r.batch_id = NEW.id AND r.version = NEW.frozen_version
                      AND r.snapshot_sha256 = NEW.frozen_fingerprint
                ) THEN
                RAISE EXCEPTION 'tplus opening freeze requires a ready verified version and receipt'
                    USING ERRCODE='55000';
            END IF;
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.tplus_opening_batches_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS tplus_opening_batches_guard_trg ON accounting.tplus_opening_batches;
CREATE TRIGGER tplus_opening_batches_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_opening_batches
    FOR EACH ROW EXECUTE FUNCTION accounting.tplus_opening_batches_guard();

CREATE OR REPLACE FUNCTION accounting.tplus_opening_uploads_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'tplus opening uploads are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.tplus_opening_batches b
        WHERE b.id = NEW.batch_id AND b.firm_id = NEW.firm_id
          AND b.company_id = NEW.company_id AND b.status <> 'frozen'
    ) THEN
        RAISE EXCEPTION 'tplus opening upload rejected: batch frozen or scope mismatch'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.tplus_opening_uploads_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS tplus_opening_uploads_guard_trg ON accounting.tplus_opening_uploads;
CREATE TRIGGER tplus_opening_uploads_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_opening_uploads
    FOR EACH ROW EXECUTE FUNCTION accounting.tplus_opening_uploads_guard();

CREATE OR REPLACE FUNCTION accounting.tplus_opening_files_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'tplus opening file links are never deleted'
            USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'UPDATE' THEN
        IF NEW.batch_id IS DISTINCT FROM OLD.batch_id
            OR NEW.category IS DISTINCT FROM OLD.category
            OR NEW.firm_id IS DISTINCT FROM OLD.firm_id
            OR NEW.company_id IS DISTINCT FROM OLD.company_id THEN
            RAISE EXCEPTION 'tplus opening file link identity is immutable'
                USING ERRCODE='55000';
        END IF;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.tplus_opening_batches b
        WHERE b.id = NEW.batch_id AND b.firm_id = NEW.firm_id
          AND b.company_id = NEW.company_id AND b.status <> 'frozen'
    ) THEN
        RAISE EXCEPTION 'tplus opening file link rejected: batch frozen or scope mismatch'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.tplus_opening_uploads u
        WHERE u.id = NEW.upload_id AND u.batch_id = NEW.batch_id
          AND u.category = NEW.category AND u.firm_id = NEW.firm_id
          AND u.company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'tplus opening file link must reference an upload of the same batch/category'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.tplus_opening_files_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS tplus_opening_files_guard_trg ON accounting.tplus_opening_files;
CREATE TRIGGER tplus_opening_files_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_opening_files
    FOR EACH ROW EXECUTE FUNCTION accounting.tplus_opening_files_guard();

CREATE OR REPLACE FUNCTION accounting.tplus_opening_versions_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'tplus opening versions are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.tplus_opening_batches b
        WHERE b.id = NEW.batch_id AND b.firm_id = NEW.firm_id
          AND b.company_id = NEW.company_id AND b.status <> 'frozen'
          AND NEW.version = b.latest_version + 1
    ) THEN
        RAISE EXCEPTION 'tplus opening version must be the next version of an unfrozen batch'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.tplus_opening_versions_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS tplus_opening_versions_guard_trg ON accounting.tplus_opening_versions;
CREATE TRIGGER tplus_opening_versions_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_opening_versions
    FOR EACH ROW EXECUTE FUNCTION accounting.tplus_opening_versions_guard();

CREATE OR REPLACE FUNCTION accounting.tplus_opening_records_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'tplus opening records are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.tplus_opening_versions v
        JOIN accounting.tplus_opening_batches b ON b.id = v.batch_id
        WHERE v.id = NEW.version_id AND v.batch_id = NEW.batch_id
          AND v.version = NEW.version AND v.firm_id = NEW.firm_id
          AND v.company_id = NEW.company_id AND b.firm_id = NEW.firm_id
          AND b.company_id = NEW.company_id AND b.status <> 'frozen'
    ) THEN
        RAISE EXCEPTION 'tplus opening record must belong to an unfrozen version'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.tplus_opening_records_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS tplus_opening_records_guard_trg ON accounting.tplus_opening_records;
CREATE TRIGGER tplus_opening_records_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_opening_records
    FOR EACH ROW EXECUTE FUNCTION accounting.tplus_opening_records_guard();

CREATE OR REPLACE FUNCTION accounting.tplus_opening_differences_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'tplus opening differences are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.tplus_opening_versions v
        JOIN accounting.tplus_opening_batches b ON b.id = v.batch_id
        WHERE v.id = NEW.version_id AND v.batch_id = NEW.batch_id
          AND v.version = NEW.version AND v.firm_id = NEW.firm_id
          AND v.company_id = NEW.company_id AND b.firm_id = NEW.firm_id
          AND b.company_id = NEW.company_id AND b.status <> 'frozen'
    ) THEN
        RAISE EXCEPTION 'tplus opening difference must belong to an unfrozen version'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.tplus_opening_differences_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS tplus_opening_differences_guard_trg ON accounting.tplus_opening_differences;
CREATE TRIGGER tplus_opening_differences_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_opening_differences
    FOR EACH ROW EXECUTE FUNCTION accounting.tplus_opening_differences_guard();

CREATE OR REPLACE FUNCTION accounting.tplus_opening_receipts_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'tplus opening receipts are immutable'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.tplus_opening_batches b
        JOIN accounting.tplus_opening_versions v
          ON v.batch_id = b.id AND v.version = NEW.version
        WHERE b.id = NEW.batch_id AND b.firm_id = NEW.firm_id
          AND b.company_id = NEW.company_id AND b.status = 'ready'
          AND b.latest_version = NEW.version AND b.frozen_version IS NULL
          AND v.result = 'ready' AND v.snapshot_sha256 = NEW.snapshot_sha256
    ) THEN
        RAISE EXCEPTION 'tplus opening receipt requires the ready latest version of an unfrozen batch'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.tplus_opening_receipts_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS tplus_opening_receipts_guard_trg ON accounting.tplus_opening_receipts;
CREATE TRIGGER tplus_opening_receipts_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_opening_receipts
    FOR EACH ROW EXECUTE FUNCTION accounting.tplus_opening_receipts_guard();

CREATE OR REPLACE FUNCTION accounting.tplus_opening_events_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'tplus opening events are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.tplus_opening_batches b
        WHERE b.id = NEW.batch_id AND b.firm_id = NEW.firm_id
          AND b.company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'tplus opening event must reference its batch'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.tplus_opening_events_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS tplus_opening_events_guard_trg ON accounting.tplus_opening_events;
CREATE TRIGGER tplus_opening_events_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_opening_events
    FOR EACH ROW EXECUTE FUNCTION accounting.tplus_opening_events_guard();

-- Company write gate triggers -------------------------------------------------
DROP TRIGGER IF EXISTS tplus_opening_batches_company_write ON accounting.tplus_opening_batches;
CREATE TRIGGER tplus_opening_batches_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_opening_batches
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS tplus_opening_uploads_company_write ON accounting.tplus_opening_uploads;
CREATE TRIGGER tplus_opening_uploads_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_opening_uploads
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS tplus_opening_files_company_write ON accounting.tplus_opening_files;
CREATE TRIGGER tplus_opening_files_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_opening_files
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS tplus_opening_versions_company_write ON accounting.tplus_opening_versions;
CREATE TRIGGER tplus_opening_versions_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_opening_versions
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS tplus_opening_records_company_write ON accounting.tplus_opening_records;
CREATE TRIGGER tplus_opening_records_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_opening_records
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS tplus_opening_differences_company_write ON accounting.tplus_opening_differences;
CREATE TRIGGER tplus_opening_differences_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_opening_differences
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS tplus_opening_receipts_company_write ON accounting.tplus_opening_receipts;
CREATE TRIGGER tplus_opening_receipts_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_opening_receipts
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS tplus_opening_events_company_write ON accounting.tplus_opening_events;
CREATE TRIGGER tplus_opening_events_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_opening_events
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
