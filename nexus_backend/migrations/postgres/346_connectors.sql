-- compatibility: incremental
-- P2 C1: connector foundation and template/registration channels
-- (tax invoice list and T+ opening balances). Mirrors SQLite 252:
-- company-scoped channel configuration, immutable template versions,
-- idempotent import tasks with per-row receipts, append-only deduplicated
-- records, an audited error pool and an append-only audit trail.
SET LOCAL search_path=accounting,pg_catalog;

CREATE TABLE IF NOT EXISTS accounting.connector_channels (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    channel TEXT NOT NULL CHECK (channel IN ('tax_invoice_list','tplus_opening')),
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    schedule_minutes INTEGER CHECK (schedule_minutes IS NULL OR schedule_minutes BETWEEN 5 AND 1440),
    next_run_at TEXT,
    last_run_at TEXT,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL REFERENCES accounting.users(id),
    updated_at TEXT NOT NULL,
    UNIQUE (firm_id, company_id, channel)
);

CREATE TABLE IF NOT EXISTS accounting.connector_templates (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    channel TEXT NOT NULL CHECK (channel IN ('tax_invoice_list','tplus_opening')),
    version INTEGER NOT NULL CHECK (version >= 1),
    name TEXT NOT NULL CHECK (char_length(btrim(name)) BETWEEN 1 AND 80),
    mapping_json TEXT NOT NULL DEFAULT '{}',
    options_json TEXT NOT NULL DEFAULT '{}',
    builtin INTEGER NOT NULL DEFAULT 0 CHECK (builtin IN (0, 1)),
    note TEXT NOT NULL DEFAULT '' CHECK (char_length(note) <= 500),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    UNIQUE (firm_id, company_id, channel, version)
);
CREATE INDEX IF NOT EXISTS idx_connector_templates_scope
    ON accounting.connector_templates (firm_id, company_id, channel, version);

CREATE TABLE IF NOT EXISTS accounting.connector_imports (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    channel TEXT NOT NULL CHECK (channel IN ('tax_invoice_list','tplus_opening')),
    template_id TEXT NOT NULL REFERENCES accounting.connector_templates(id),
    template_version INTEGER NOT NULL CHECK (template_version >= 1),
    filename TEXT NOT NULL CHECK (char_length(filename) BETWEEN 1 AND 150),
    file_sha256 TEXT NOT NULL CHECK (char_length(file_sha256) = 64),
    file_size INTEGER NOT NULL CHECK (file_size > 0),
    content_text TEXT NOT NULL,
    idempotency_key TEXT NOT NULL CHECK (char_length(btrim(idempotency_key)) BETWEEN 1 AND 160),
    trigger_source TEXT NOT NULL DEFAULT 'manual' CHECK (trigger_source IN ('manual','scheduler')),
    state TEXT NOT NULL DEFAULT 'queued' CHECK (state IN ('queued','completed','partial','failed')),
    total_rows INTEGER NOT NULL DEFAULT 0 CHECK (total_rows >= 0),
    accepted_rows INTEGER NOT NULL DEFAULT 0 CHECK (accepted_rows >= 0),
    duplicate_rows INTEGER NOT NULL DEFAULT 0 CHECK (duplicate_rows >= 0),
    rejected_rows INTEGER NOT NULL DEFAULT 0 CHECK (rejected_rows >= 0),
    error_message TEXT NOT NULL DEFAULT '' CHECK (char_length(error_message) <= 500),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    finished_at TEXT,
    UNIQUE (firm_id, company_id, channel, idempotency_key),
    CHECK (state = 'queued' OR finished_at IS NOT NULL),
    CHECK (total_rows = accepted_rows + duplicate_rows + rejected_rows OR state = 'failed')
);
CREATE INDEX IF NOT EXISTS idx_connector_imports_scope
    ON accounting.connector_imports (firm_id, company_id, channel, created_at);

CREATE TABLE IF NOT EXISTS accounting.connector_import_rows (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    import_id TEXT NOT NULL REFERENCES accounting.connector_imports(id),
    row_number INTEGER NOT NULL CHECK (row_number >= 1),
    external_key TEXT NOT NULL DEFAULT '' CHECK (char_length(external_key) <= 200),
    state TEXT NOT NULL CHECK (state IN ('accepted','duplicate','rejected')),
    code TEXT NOT NULL DEFAULT '' CHECK (char_length(code) <= 60),
    message TEXT NOT NULL DEFAULT '' CHECK (char_length(message) <= 500),
    raw_json TEXT NOT NULL DEFAULT '{}',
    record_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (import_id, row_number)
);
CREATE INDEX IF NOT EXISTS idx_connector_import_rows_import
    ON accounting.connector_import_rows (import_id, row_number);
CREATE INDEX IF NOT EXISTS idx_connector_import_rows_state
    ON accounting.connector_import_rows (firm_id, company_id, state);

CREATE TABLE IF NOT EXISTS accounting.connector_records (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    channel TEXT NOT NULL CHECK (channel IN ('tax_invoice_list','tplus_opening')),
    external_key TEXT NOT NULL CHECK (char_length(btrim(external_key)) BETWEEN 1 AND 200),
    record_json TEXT NOT NULL,
    first_import_id TEXT NOT NULL REFERENCES accounting.connector_imports(id),
    first_row_id TEXT NOT NULL REFERENCES accounting.connector_import_rows(id),
    created_at TEXT NOT NULL,
    UNIQUE (firm_id, company_id, channel, external_key)
);

CREATE TABLE IF NOT EXISTS accounting.connector_errors (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    channel TEXT NOT NULL CHECK (channel IN ('tax_invoice_list','tplus_opening')),
    import_id TEXT NOT NULL REFERENCES accounting.connector_imports(id),
    row_id TEXT NOT NULL REFERENCES accounting.connector_import_rows(id),
    row_number INTEGER NOT NULL CHECK (row_number >= 1),
    external_key TEXT NOT NULL DEFAULT '' CHECK (char_length(external_key) <= 200),
    code TEXT NOT NULL CHECK (char_length(code) BETWEEN 1 AND 60),
    message TEXT NOT NULL CHECK (char_length(message) BETWEEN 1 AND 500),
    raw_json TEXT NOT NULL DEFAULT '{}',
    attempts INTEGER NOT NULL DEFAULT 1 CHECK (attempts >= 1),
    state TEXT NOT NULL DEFAULT 'open' CHECK (state IN ('open','taken_over','resolved')),
    assignee_id TEXT REFERENCES accounting.users(id),
    resolution_code TEXT CHECK (resolution_code IS NULL OR resolution_code IN ('corrected','duplicate','ignored')),
    resolution_note TEXT,
    resolved_by TEXT REFERENCES accounting.users(id),
    resolved_at TEXT,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (import_id, row_id),
    CHECK (state <> 'resolved' OR (
        resolved_by IS NOT NULL AND resolved_at IS NOT NULL
        AND resolution_code IS NOT NULL
        AND resolution_note IS NOT NULL AND char_length(btrim(resolution_note)) >= 2
    ))
);
CREATE INDEX IF NOT EXISTS idx_connector_errors_scope
    ON accounting.connector_errors (firm_id, company_id, channel, state);
CREATE INDEX IF NOT EXISTS idx_connector_errors_import
    ON accounting.connector_errors (import_id, row_number);

CREATE TABLE IF NOT EXISTS accounting.connector_audit_events (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    channel TEXT CHECK (channel IS NULL OR channel IN ('tax_invoice_list','tplus_opening')),
    action TEXT NOT NULL CHECK (char_length(action) BETWEEN 1 AND 60),
    object_type TEXT NOT NULL CHECK (char_length(object_type) BETWEEN 1 AND 40),
    object_id TEXT NOT NULL CHECK (char_length(object_id) BETWEEN 1 AND 100),
    actor_id TEXT NOT NULL REFERENCES accounting.users(id),
    detail_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_connector_audit_scope
    ON accounting.connector_audit_events (firm_id, company_id, created_at);

-- Row level security ----------------------------------------------------------
ALTER TABLE accounting.connector_channels ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.connector_channels FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS connector_channels_tenant ON accounting.connector_channels;
CREATE POLICY connector_channels_tenant
    ON accounting.connector_channels
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.connector_channels
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.connector_channels TO accounting_app;

ALTER TABLE accounting.connector_templates ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.connector_templates FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS connector_templates_tenant ON accounting.connector_templates;
CREATE POLICY connector_templates_tenant
    ON accounting.connector_templates
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.connector_templates
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.connector_templates TO accounting_app;

ALTER TABLE accounting.connector_imports ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.connector_imports FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS connector_imports_tenant ON accounting.connector_imports;
CREATE POLICY connector_imports_tenant
    ON accounting.connector_imports
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.connector_imports
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.connector_imports TO accounting_app;

ALTER TABLE accounting.connector_import_rows ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.connector_import_rows FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS connector_import_rows_tenant ON accounting.connector_import_rows;
CREATE POLICY connector_import_rows_tenant
    ON accounting.connector_import_rows
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.connector_import_rows
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.connector_import_rows TO accounting_app;

ALTER TABLE accounting.connector_records ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.connector_records FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS connector_records_tenant ON accounting.connector_records;
CREATE POLICY connector_records_tenant
    ON accounting.connector_records
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.connector_records
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.connector_records TO accounting_app;

ALTER TABLE accounting.connector_errors ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.connector_errors FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS connector_errors_tenant ON accounting.connector_errors;
CREATE POLICY connector_errors_tenant
    ON accounting.connector_errors
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.connector_errors
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.connector_errors TO accounting_app;

ALTER TABLE accounting.connector_audit_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.connector_audit_events FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS connector_audit_events_tenant ON accounting.connector_audit_events;
CREATE POLICY connector_audit_events_tenant
    ON accounting.connector_audit_events
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.connector_audit_events
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.connector_audit_events TO accounting_app;

-- Guard functions --------------------------------------------------------------
CREATE OR REPLACE FUNCTION accounting.connector_channels_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'connector channels are configuration records and cannot be deleted'
            USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'UPDATE' AND (
        NEW.id <> OLD.id
        OR NEW.firm_id <> OLD.firm_id
        OR NEW.company_id <> OLD.company_id
        OR NEW.channel <> OLD.channel
        OR NEW.created_by <> OLD.created_by
        OR NEW.created_at <> OLD.created_at
    ) THEN
        RAISE EXCEPTION 'connector channel identity is immutable'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.connector_channels_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS connector_channels_guard_trg ON accounting.connector_channels;
CREATE TRIGGER connector_channels_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.connector_channels
    FOR EACH ROW EXECUTE FUNCTION accounting.connector_channels_guard();

CREATE OR REPLACE FUNCTION accounting.connector_templates_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    RAISE EXCEPTION 'connector template versions are immutable'
        USING ERRCODE='55000';
END;
$$;
REVOKE ALL ON FUNCTION accounting.connector_templates_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS connector_templates_guard_trg ON accounting.connector_templates;
CREATE TRIGGER connector_templates_guard_trg
    BEFORE UPDATE OR DELETE ON accounting.connector_templates
    FOR EACH ROW EXECUTE FUNCTION accounting.connector_templates_guard();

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
DROP TRIGGER IF EXISTS connector_imports_guard_trg ON accounting.connector_imports;
CREATE TRIGGER connector_imports_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.connector_imports
    FOR EACH ROW EXECUTE FUNCTION accounting.connector_imports_guard();

CREATE OR REPLACE FUNCTION accounting.connector_import_rows_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'connector row receipts cannot be deleted'
            USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NOT EXISTS (
            SELECT 1 FROM accounting.connector_imports i
            WHERE i.id = NEW.import_id
              AND i.firm_id = NEW.firm_id
              AND i.company_id = NEW.company_id
        ) THEN
            RAISE EXCEPTION 'connector row must reference an import in the same company'
                USING ERRCODE='55000';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id <> OLD.id
        OR NEW.firm_id <> OLD.firm_id
        OR NEW.company_id <> OLD.company_id
        OR NEW.import_id <> OLD.import_id
        OR NEW.row_number <> OLD.row_number
        OR NEW.created_at <> OLD.created_at
    THEN
        RAISE EXCEPTION 'connector row receipt identity is immutable'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.connector_import_rows_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS connector_import_rows_guard_trg ON accounting.connector_import_rows;
CREATE TRIGGER connector_import_rows_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.connector_import_rows
    FOR EACH ROW EXECUTE FUNCTION accounting.connector_import_rows_guard();

CREATE OR REPLACE FUNCTION accounting.connector_records_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'connector records are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.connector_imports i
        JOIN accounting.connector_import_rows r ON r.id = NEW.first_row_id
        WHERE i.id = NEW.first_import_id
          AND i.firm_id = NEW.firm_id
          AND i.company_id = NEW.company_id
          AND i.channel = NEW.channel
          AND r.import_id = i.id
          AND r.firm_id = NEW.firm_id
          AND r.company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'connector record must reference an import row in the same company'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.connector_records_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS connector_records_guard_trg ON accounting.connector_records;
CREATE TRIGGER connector_records_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.connector_records
    FOR EACH ROW EXECUTE FUNCTION accounting.connector_records_guard();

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
    THEN
        RAISE EXCEPTION 'connector error identity is immutable'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.connector_errors_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS connector_errors_guard_trg ON accounting.connector_errors;
CREATE TRIGGER connector_errors_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.connector_errors
    FOR EACH ROW EXECUTE FUNCTION accounting.connector_errors_guard();

CREATE OR REPLACE FUNCTION accounting.connector_audit_events_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    RAISE EXCEPTION 'connector audit events are append-only'
        USING ERRCODE='55000';
END;
$$;
REVOKE ALL ON FUNCTION accounting.connector_audit_events_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS connector_audit_events_guard_trg ON accounting.connector_audit_events;
CREATE TRIGGER connector_audit_events_guard_trg
    BEFORE UPDATE OR DELETE ON accounting.connector_audit_events
    FOR EACH ROW EXECUTE FUNCTION accounting.connector_audit_events_guard();

-- Company write gate triggers -------------------------------------------------
DROP TRIGGER IF EXISTS connector_channels_company_write ON accounting.connector_channels;
CREATE TRIGGER connector_channels_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.connector_channels
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS connector_templates_company_write ON accounting.connector_templates;
CREATE TRIGGER connector_templates_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.connector_templates
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS connector_imports_company_write ON accounting.connector_imports;
CREATE TRIGGER connector_imports_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.connector_imports
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS connector_import_rows_company_write ON accounting.connector_import_rows;
CREATE TRIGGER connector_import_rows_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.connector_import_rows
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS connector_records_company_write ON accounting.connector_records;
CREATE TRIGGER connector_records_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.connector_records
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS connector_errors_company_write ON accounting.connector_errors;
CREATE TRIGGER connector_errors_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.connector_errors
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS connector_audit_events_company_write ON accounting.connector_audit_events;
CREATE TRIGGER connector_audit_events_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.connector_audit_events
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
