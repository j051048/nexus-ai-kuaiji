-- compatibility: incremental
-- P2 C1: connector foundation and template/registration channels.
-- Channels are company-scoped configurations; templates are immutable
-- versions; import tasks are idempotent with per-row receipts; accepted
-- records are deduplicated by (company, channel, external_key) and can never
-- be updated or deleted; row errors live in an audited error pool that can
-- only be resolved with an explicit resolution code and note.

CREATE TABLE IF NOT EXISTS connector_channels (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    channel TEXT NOT NULL CHECK (channel IN ('tax_invoice_list','tplus_opening')),
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    schedule_minutes INTEGER CHECK (schedule_minutes IS NULL OR schedule_minutes BETWEEN 5 AND 1440),
    next_run_at TEXT,
    last_run_at TEXT,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL REFERENCES users(id),
    updated_at TEXT NOT NULL,
    UNIQUE (firm_id, company_id, channel)
);

CREATE TABLE IF NOT EXISTS connector_templates (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    channel TEXT NOT NULL CHECK (channel IN ('tax_invoice_list','tplus_opening')),
    version INTEGER NOT NULL CHECK (version >= 1),
    name TEXT NOT NULL CHECK (length(trim(name)) BETWEEN 1 AND 80),
    mapping_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(mapping_json)),
    options_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(options_json)),
    builtin INTEGER NOT NULL DEFAULT 0 CHECK (builtin IN (0, 1)),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 500),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    UNIQUE (firm_id, company_id, channel, version)
);
CREATE INDEX IF NOT EXISTS idx_connector_templates_scope
    ON connector_templates (firm_id, company_id, channel, version);

CREATE TABLE IF NOT EXISTS connector_imports (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    channel TEXT NOT NULL CHECK (channel IN ('tax_invoice_list','tplus_opening')),
    template_id TEXT NOT NULL REFERENCES connector_templates(id),
    template_version INTEGER NOT NULL CHECK (template_version >= 1),
    filename TEXT NOT NULL CHECK (length(filename) BETWEEN 1 AND 150),
    file_sha256 TEXT NOT NULL CHECK (length(file_sha256) = 64),
    file_size INTEGER NOT NULL CHECK (file_size > 0),
    content_text TEXT NOT NULL,
    idempotency_key TEXT NOT NULL CHECK (length(trim(idempotency_key)) BETWEEN 1 AND 160),
    trigger_source TEXT NOT NULL DEFAULT 'manual' CHECK (trigger_source IN ('manual','scheduler')),
    state TEXT NOT NULL DEFAULT 'queued' CHECK (state IN ('queued','completed','partial','failed')),
    total_rows INTEGER NOT NULL DEFAULT 0 CHECK (total_rows >= 0),
    accepted_rows INTEGER NOT NULL DEFAULT 0 CHECK (accepted_rows >= 0),
    duplicate_rows INTEGER NOT NULL DEFAULT 0 CHECK (duplicate_rows >= 0),
    rejected_rows INTEGER NOT NULL DEFAULT 0 CHECK (rejected_rows >= 0),
    error_message TEXT NOT NULL DEFAULT '' CHECK (length(error_message) <= 500),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    finished_at TEXT,
    UNIQUE (firm_id, company_id, channel, idempotency_key),
    CHECK (state = 'queued' OR finished_at IS NOT NULL),
    CHECK (total_rows = accepted_rows + duplicate_rows + rejected_rows OR state = 'failed')
);
CREATE INDEX IF NOT EXISTS idx_connector_imports_scope
    ON connector_imports (firm_id, company_id, channel, created_at);

CREATE TABLE IF NOT EXISTS connector_import_rows (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    import_id TEXT NOT NULL REFERENCES connector_imports(id),
    row_number INTEGER NOT NULL CHECK (row_number >= 1),
    external_key TEXT NOT NULL DEFAULT '' CHECK (length(external_key) <= 200),
    state TEXT NOT NULL CHECK (state IN ('accepted','duplicate','rejected')),
    code TEXT NOT NULL DEFAULT '' CHECK (length(code) <= 60),
    message TEXT NOT NULL DEFAULT '' CHECK (length(message) <= 500),
    raw_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(raw_json)),
    record_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(record_json)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (import_id, row_number)
);
CREATE INDEX IF NOT EXISTS idx_connector_import_rows_import
    ON connector_import_rows (import_id, row_number);
CREATE INDEX IF NOT EXISTS idx_connector_import_rows_state
    ON connector_import_rows (firm_id, company_id, state);

CREATE TABLE IF NOT EXISTS connector_records (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    channel TEXT NOT NULL CHECK (channel IN ('tax_invoice_list','tplus_opening')),
    external_key TEXT NOT NULL CHECK (length(trim(external_key)) BETWEEN 1 AND 200),
    record_json TEXT NOT NULL CHECK (json_valid(record_json)),
    first_import_id TEXT NOT NULL REFERENCES connector_imports(id),
    first_row_id TEXT NOT NULL REFERENCES connector_import_rows(id),
    created_at TEXT NOT NULL,
    UNIQUE (firm_id, company_id, channel, external_key)
);

CREATE TABLE IF NOT EXISTS connector_errors (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    channel TEXT NOT NULL CHECK (channel IN ('tax_invoice_list','tplus_opening')),
    import_id TEXT NOT NULL REFERENCES connector_imports(id),
    row_id TEXT NOT NULL REFERENCES connector_import_rows(id),
    row_number INTEGER NOT NULL CHECK (row_number >= 1),
    external_key TEXT NOT NULL DEFAULT '' CHECK (length(external_key) <= 200),
    code TEXT NOT NULL CHECK (length(code) BETWEEN 1 AND 60),
    message TEXT NOT NULL CHECK (length(message) BETWEEN 1 AND 500),
    raw_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(raw_json)),
    attempts INTEGER NOT NULL DEFAULT 1 CHECK (attempts >= 1),
    state TEXT NOT NULL DEFAULT 'open' CHECK (state IN ('open','taken_over','resolved')),
    assignee_id TEXT REFERENCES users(id),
    resolution_code TEXT CHECK (resolution_code IS NULL OR resolution_code IN ('corrected','duplicate','ignored')),
    resolution_note TEXT,
    resolved_by TEXT REFERENCES users(id),
    resolved_at TEXT,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (import_id, row_id),
    CHECK (state <> 'resolved' OR (
        resolved_by IS NOT NULL AND resolved_at IS NOT NULL
        AND resolution_code IS NOT NULL
        AND resolution_note IS NOT NULL AND length(trim(resolution_note)) >= 2
    ))
);
CREATE INDEX IF NOT EXISTS idx_connector_errors_scope
    ON connector_errors (firm_id, company_id, channel, state);
CREATE INDEX IF NOT EXISTS idx_connector_errors_import
    ON connector_errors (import_id, row_number);

CREATE TABLE IF NOT EXISTS connector_audit_events (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    channel TEXT CHECK (channel IS NULL OR channel IN ('tax_invoice_list','tplus_opening')),
    action TEXT NOT NULL CHECK (length(action) BETWEEN 1 AND 60),
    object_type TEXT NOT NULL CHECK (length(object_type) BETWEEN 1 AND 40),
    object_id TEXT NOT NULL CHECK (length(object_id) BETWEEN 1 AND 100),
    actor_id TEXT NOT NULL REFERENCES users(id),
    detail_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(detail_json)),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_connector_audit_scope
    ON connector_audit_events (firm_id, company_id, created_at);

-- Channel configuration guards ----------------------------------------------
CREATE TRIGGER IF NOT EXISTS connector_channels_no_delete
BEFORE DELETE ON connector_channels
BEGIN
    SELECT RAISE(ABORT, 'connector channels are configuration records and cannot be deleted');
END;

-- Immutable template versions ------------------------------------------------
CREATE TRIGGER IF NOT EXISTS connector_templates_no_update
BEFORE UPDATE ON connector_templates
BEGIN
    SELECT RAISE(ABORT, 'connector template versions are immutable');
END;

CREATE TRIGGER IF NOT EXISTS connector_templates_no_delete
BEFORE DELETE ON connector_templates
BEGIN
    SELECT RAISE(ABORT, 'connector template versions are immutable');
END;

-- Import task guards ----------------------------------------------------------
CREATE TRIGGER IF NOT EXISTS connector_imports_insert_guard
BEFORE INSERT ON connector_imports
WHEN NOT EXISTS (
    SELECT 1 FROM connector_templates t
    WHERE t.id = NEW.template_id
      AND t.firm_id = NEW.firm_id
      AND t.company_id = NEW.company_id
      AND t.channel = NEW.channel
)
BEGIN
    SELECT RAISE(ABORT, 'connector import template must belong to the same company and channel');
END;

CREATE TRIGGER IF NOT EXISTS connector_imports_identity_guard
BEFORE UPDATE ON connector_imports
WHEN NEW.id <> OLD.id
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
BEGIN
    SELECT RAISE(ABORT, 'connector import identity is immutable');
END;

CREATE TRIGGER IF NOT EXISTS connector_imports_no_delete
BEFORE DELETE ON connector_imports
BEGIN
    SELECT RAISE(ABORT, 'connector imports cannot be deleted');
END;

-- Row receipt guards ----------------------------------------------------------
CREATE TRIGGER IF NOT EXISTS connector_import_rows_insert_guard
BEFORE INSERT ON connector_import_rows
WHEN NOT EXISTS (
    SELECT 1 FROM connector_imports i
    WHERE i.id = NEW.import_id
      AND i.firm_id = NEW.firm_id
      AND i.company_id = NEW.company_id
)
BEGIN
    SELECT RAISE(ABORT, 'connector row must reference an import in the same company');
END;

CREATE TRIGGER IF NOT EXISTS connector_import_rows_identity_guard
BEFORE UPDATE ON connector_import_rows
WHEN NEW.id <> OLD.id
    OR NEW.firm_id <> OLD.firm_id
    OR NEW.company_id <> OLD.company_id
    OR NEW.import_id <> OLD.import_id
    OR NEW.row_number <> OLD.row_number
    OR NEW.created_at <> OLD.created_at
BEGIN
    SELECT RAISE(ABORT, 'connector row receipt identity is immutable');
END;

CREATE TRIGGER IF NOT EXISTS connector_import_rows_no_delete
BEFORE DELETE ON connector_import_rows
BEGIN
    SELECT RAISE(ABORT, 'connector row receipts cannot be deleted');
END;

-- Append-only deduplicated records --------------------------------------------
CREATE TRIGGER IF NOT EXISTS connector_records_insert_guard
BEFORE INSERT ON connector_records
WHEN NOT EXISTS (
    SELECT 1 FROM connector_imports i
    JOIN connector_import_rows r ON r.id = NEW.first_row_id
    WHERE i.id = NEW.first_import_id
      AND i.firm_id = NEW.firm_id
      AND i.company_id = NEW.company_id
      AND i.channel = NEW.channel
      AND r.import_id = i.id
      AND r.firm_id = NEW.firm_id
      AND r.company_id = NEW.company_id
)
BEGIN
    SELECT RAISE(ABORT, 'connector record must reference an import row in the same company');
END;

CREATE TRIGGER IF NOT EXISTS connector_records_no_update
BEFORE UPDATE ON connector_records
BEGIN
    SELECT RAISE(ABORT, 'connector records are append-only');
END;

CREATE TRIGGER IF NOT EXISTS connector_records_no_delete
BEFORE DELETE ON connector_records
BEGIN
    SELECT RAISE(ABORT, 'connector records are append-only');
END;

-- Error pool guards ------------------------------------------------------------
CREATE TRIGGER IF NOT EXISTS connector_errors_insert_guard
BEFORE INSERT ON connector_errors
WHEN NOT EXISTS (
    SELECT 1 FROM connector_imports i
    JOIN connector_import_rows r ON r.id = NEW.row_id
    WHERE i.id = NEW.import_id
      AND i.firm_id = NEW.firm_id
      AND i.company_id = NEW.company_id
      AND i.channel = NEW.channel
      AND r.import_id = i.id
      AND r.row_number = NEW.row_number
)
BEGIN
    SELECT RAISE(ABORT, 'connector error must reference an import row in the same company');
END;

CREATE TRIGGER IF NOT EXISTS connector_errors_identity_guard
BEFORE UPDATE ON connector_errors
WHEN NEW.id <> OLD.id
    OR NEW.firm_id <> OLD.firm_id
    OR NEW.company_id <> OLD.company_id
    OR NEW.channel <> OLD.channel
    OR NEW.import_id <> OLD.import_id
    OR NEW.row_id <> OLD.row_id
    OR NEW.row_number <> OLD.row_number
    OR NEW.created_by <> OLD.created_by
    OR NEW.created_at <> OLD.created_at
BEGIN
    SELECT RAISE(ABORT, 'connector error identity is immutable');
END;

CREATE TRIGGER IF NOT EXISTS connector_errors_no_delete
BEFORE DELETE ON connector_errors
BEGIN
    SELECT RAISE(ABORT, 'connector errors cannot be deleted');
END;

-- Append-only audit trail ------------------------------------------------------
CREATE TRIGGER IF NOT EXISTS connector_audit_events_no_update
BEFORE UPDATE ON connector_audit_events
BEGIN
    SELECT RAISE(ABORT, 'connector audit events are append-only');
END;

CREATE TRIGGER IF NOT EXISTS connector_audit_events_no_delete
BEFORE DELETE ON connector_audit_events
BEGIN
    SELECT RAISE(ABORT, 'connector audit events are append-only');
END;
