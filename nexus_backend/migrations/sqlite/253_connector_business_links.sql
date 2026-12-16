-- compatibility: incremental
-- P2 C2–C4: extend connector channels to 出管 (contract / receivable / receipt /
-- settlement / payment ledger), bank statement / receipt and 泛微 OA (paid list /
-- approval); bind import tasks to a book and to daily-incremental / month-end-full
-- sync modes; record business-engine linkage (connector_record_links) and exact
-- bank receipt matches (connector_bank_matches).
-- Historical migrations 252/346 stay byte-for-byte untouched; this forward
-- migration rebuilds the connector tables only to widen the channel CHECK and add
-- new columns, then restores every guard trigger with its original meaning.

DROP TRIGGER IF EXISTS connector_channels_no_delete;
DROP TRIGGER IF EXISTS connector_templates_no_update;
DROP TRIGGER IF EXISTS connector_templates_no_delete;
DROP TRIGGER IF EXISTS connector_imports_insert_guard;
DROP TRIGGER IF EXISTS connector_imports_identity_guard;
DROP TRIGGER IF EXISTS connector_imports_no_delete;
DROP TRIGGER IF EXISTS connector_import_rows_insert_guard;
DROP TRIGGER IF EXISTS connector_import_rows_identity_guard;
DROP TRIGGER IF EXISTS connector_import_rows_no_delete;
DROP TRIGGER IF EXISTS connector_records_insert_guard;
DROP TRIGGER IF EXISTS connector_records_no_update;
DROP TRIGGER IF EXISTS connector_records_no_delete;
DROP TRIGGER IF EXISTS connector_errors_insert_guard;
DROP TRIGGER IF EXISTS connector_errors_identity_guard;
DROP TRIGGER IF EXISTS connector_errors_no_delete;
DROP TRIGGER IF EXISTS connector_audit_events_no_update;
DROP TRIGGER IF EXISTS connector_audit_events_no_delete;

-- Channels ---------------------------------------------------------------------
CREATE TABLE connector_channels_v2 (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    channel TEXT NOT NULL CHECK (channel IN (
        'tax_invoice_list','tplus_opening','chuguan_contract','chuguan_receivable',
        'chuguan_receipt','chuguan_settlement','chuguan_payment','bank_statement',
        'bank_receipt','weaver_oa_paid','weaver_oa_approval'
    )),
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
INSERT INTO connector_channels_v2 (
    id, firm_id, company_id, channel, enabled, schedule_minutes, next_run_at,
    last_run_at, version, created_by, created_at, updated_by, updated_at
)
SELECT
    id, firm_id, company_id, channel, enabled, schedule_minutes, next_run_at,
    last_run_at, version, created_by, created_at, updated_by, updated_at
FROM connector_channels;
DROP TABLE connector_channels;
ALTER TABLE connector_channels_v2 RENAME TO connector_channels;

-- Templates --------------------------------------------------------------------
CREATE TABLE connector_templates_v2 (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    channel TEXT NOT NULL CHECK (channel IN (
        'tax_invoice_list','tplus_opening','chuguan_contract','chuguan_receivable',
        'chuguan_receipt','chuguan_settlement','chuguan_payment','bank_statement',
        'bank_receipt','weaver_oa_paid','weaver_oa_approval'
    )),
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
INSERT INTO connector_templates_v2 (
    id, firm_id, company_id, channel, version, name, mapping_json, options_json,
    builtin, note, created_by, created_at
)
SELECT
    id, firm_id, company_id, channel, version, name, mapping_json, options_json,
    builtin, note, created_by, created_at
FROM connector_templates;
DROP TABLE connector_templates;
ALTER TABLE connector_templates_v2 RENAME TO connector_templates;
CREATE INDEX IF NOT EXISTS idx_connector_templates_scope
    ON connector_templates (firm_id, company_id, channel, version);

-- Import tasks -----------------------------------------------------------------
CREATE TABLE connector_imports_v2 (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    channel TEXT NOT NULL CHECK (channel IN (
        'tax_invoice_list','tplus_opening','chuguan_contract','chuguan_receivable',
        'chuguan_receipt','chuguan_settlement','chuguan_payment','bank_statement',
        'bank_receipt','weaver_oa_paid','weaver_oa_approval'
    )),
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
    book_id TEXT REFERENCES books(id),
    sync_mode TEXT NOT NULL DEFAULT 'incremental' CHECK (sync_mode IN ('incremental','full')),
    summary_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(summary_json)),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    finished_at TEXT,
    UNIQUE (firm_id, company_id, channel, idempotency_key),
    CHECK (state = 'queued' OR finished_at IS NOT NULL),
    CHECK (total_rows = accepted_rows + duplicate_rows + rejected_rows OR state = 'failed')
);
INSERT INTO connector_imports_v2 (
    id, firm_id, company_id, channel, template_id, template_version, filename,
    file_sha256, file_size, content_text, idempotency_key, trigger_source, state,
    total_rows, accepted_rows, duplicate_rows, rejected_rows, error_message,
    created_by, created_at, finished_at
)
SELECT
    id, firm_id, company_id, channel, template_id, template_version, filename,
    file_sha256, file_size, content_text, idempotency_key, trigger_source, state,
    total_rows, accepted_rows, duplicate_rows, rejected_rows, error_message,
    created_by, created_at, finished_at
FROM connector_imports;
DROP TABLE connector_imports;
ALTER TABLE connector_imports_v2 RENAME TO connector_imports;
CREATE INDEX IF NOT EXISTS idx_connector_imports_scope
    ON connector_imports (firm_id, company_id, channel, created_at);

-- Records ----------------------------------------------------------------------
CREATE TABLE connector_records_v2 (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    channel TEXT NOT NULL CHECK (channel IN (
        'tax_invoice_list','tplus_opening','chuguan_contract','chuguan_receivable',
        'chuguan_receipt','chuguan_settlement','chuguan_payment','bank_statement',
        'bank_receipt','weaver_oa_paid','weaver_oa_approval'
    )),
    external_key TEXT NOT NULL CHECK (length(trim(external_key)) BETWEEN 1 AND 200),
    record_json TEXT NOT NULL CHECK (json_valid(record_json)),
    first_import_id TEXT NOT NULL REFERENCES connector_imports(id),
    first_row_id TEXT NOT NULL REFERENCES connector_import_rows(id),
    created_at TEXT NOT NULL,
    UNIQUE (firm_id, company_id, channel, external_key)
);
INSERT INTO connector_records_v2 (
    id, firm_id, company_id, channel, external_key, record_json, first_import_id,
    first_row_id, created_at
)
SELECT
    id, firm_id, company_id, channel, external_key, record_json, first_import_id,
    first_row_id, created_at
FROM connector_records;
DROP TABLE connector_records;
ALTER TABLE connector_records_v2 RENAME TO connector_records;

-- Errors -----------------------------------------------------------------------
CREATE TABLE connector_errors_v2 (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    channel TEXT NOT NULL CHECK (channel IN (
        'tax_invoice_list','tplus_opening','chuguan_contract','chuguan_receivable',
        'chuguan_receipt','chuguan_settlement','chuguan_payment','bank_statement',
        'bank_receipt','weaver_oa_paid','weaver_oa_approval'
    )),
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
    exception_item_id TEXT REFERENCES exception_pool_items(id),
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
INSERT INTO connector_errors_v2 (
    id, firm_id, company_id, channel, import_id, row_id, row_number, external_key,
    code, message, raw_json, attempts, state, assignee_id, resolution_code,
    resolution_note, resolved_by, resolved_at, version, created_by, created_at,
    updated_at
)
SELECT
    id, firm_id, company_id, channel, import_id, row_id, row_number, external_key,
    code, message, raw_json, attempts, state, assignee_id, resolution_code,
    resolution_note, resolved_by, resolved_at, version, created_by, created_at,
    updated_at
FROM connector_errors;
DROP TABLE connector_errors;
ALTER TABLE connector_errors_v2 RENAME TO connector_errors;
CREATE INDEX IF NOT EXISTS idx_connector_errors_scope
    ON connector_errors (firm_id, company_id, channel, state);
CREATE INDEX IF NOT EXISTS idx_connector_errors_import
    ON connector_errors (import_id, row_number);

-- Audit trail ------------------------------------------------------------------
CREATE TABLE connector_audit_events_v2 (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    channel TEXT CHECK (channel IS NULL OR channel IN (
        'tax_invoice_list','tplus_opening','chuguan_contract','chuguan_receivable',
        'chuguan_receipt','chuguan_settlement','chuguan_payment','bank_statement',
        'bank_receipt','weaver_oa_paid','weaver_oa_approval'
    )),
    action TEXT NOT NULL CHECK (length(action) BETWEEN 1 AND 60),
    object_type TEXT NOT NULL CHECK (length(object_type) BETWEEN 1 AND 40),
    object_id TEXT NOT NULL CHECK (length(object_id) BETWEEN 1 AND 100),
    actor_id TEXT NOT NULL REFERENCES users(id),
    detail_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(detail_json)),
    created_at TEXT NOT NULL
);
INSERT INTO connector_audit_events_v2 (
    id, firm_id, company_id, channel, action, object_type, object_id, actor_id,
    detail_json, created_at
)
SELECT
    id, firm_id, company_id, channel, action, object_type, object_id, actor_id,
    detail_json, created_at
FROM connector_audit_events;
DROP TABLE connector_audit_events;
ALTER TABLE connector_audit_events_v2 RENAME TO connector_audit_events;
CREATE INDEX IF NOT EXISTS idx_connector_audit_scope
    ON connector_audit_events (firm_id, company_id, created_at);

-- Business-engine linkage ------------------------------------------------------
CREATE TABLE IF NOT EXISTS connector_record_links (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    channel TEXT NOT NULL CHECK (channel IN (
        'tax_invoice_list','tplus_opening','chuguan_contract','chuguan_receivable',
        'chuguan_receipt','chuguan_settlement','chuguan_payment','bank_statement',
        'bank_receipt','weaver_oa_paid','weaver_oa_approval'
    )),
    book_id TEXT REFERENCES books(id),
    record_id TEXT NOT NULL REFERENCES connector_records(id),
    engine TEXT NOT NULL CHECK (engine IN (
        'payment_ledger','bank_statement','bank_receipt_match','subledger',
        'contract_register','receivable_register','oa_approval'
    )),
    entity_type TEXT NOT NULL CHECK (length(entity_type) BETWEEN 1 AND 60),
    entity_id TEXT NOT NULL DEFAULT '' CHECK (length(entity_id) <= 100),
    status TEXT NOT NULL CHECK (status IN (
        'linked','unlinked','exception','manual','matched','registered'
    )),
    detail_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(detail_json)),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_connector_record_links_scope
    ON connector_record_links (firm_id, company_id, channel, created_at);
CREATE INDEX IF NOT EXISTS idx_connector_record_links_record
    ON connector_record_links (record_id, created_at, id);

-- Bank receipt matching (exact five-field, unique candidate only) ---------------
CREATE TABLE IF NOT EXISTS connector_bank_matches (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    receipt_record_id TEXT NOT NULL REFERENCES connector_records(id),
    receipt_external_key TEXT NOT NULL CHECK (length(trim(receipt_external_key)) BETWEEN 1 AND 200),
    statement_record_id TEXT REFERENCES connector_records(id),
    statement_line_id TEXT REFERENCES bank_statement_lines(id),
    status TEXT NOT NULL CHECK (status IN ('matched','manual')),
    reason TEXT NOT NULL DEFAULT '' CHECK (length(reason) <= 60),
    detail_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(detail_json)),
    exception_item_id TEXT REFERENCES exception_pool_items(id),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL REFERENCES users(id),
    updated_at TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    UNIQUE (firm_id, company_id, book_id, receipt_record_id),
    CHECK (status <> 'matched' OR (statement_line_id IS NOT NULL AND reason = '')),
    CHECK (status <> 'manual' OR (statement_line_id IS NULL AND reason <> ''))
);
CREATE INDEX IF NOT EXISTS idx_connector_bank_matches_scope
    ON connector_bank_matches (firm_id, company_id, book_id, status);
CREATE INDEX IF NOT EXISTS idx_connector_bank_matches_receipt
    ON connector_bank_matches (receipt_record_id, created_at);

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
OR (NEW.book_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id
      AND b.firm_id = NEW.firm_id
      AND b.company_id = NEW.company_id
))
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
    OR NEW.book_id IS NOT OLD.book_id
    OR NEW.sync_mode <> OLD.sync_mode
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
OR (NEW.exception_item_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM exception_pool_items e
    WHERE e.id = NEW.exception_item_id
      AND e.firm_id = NEW.firm_id
      AND e.company_id = NEW.company_id
))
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
    OR (OLD.exception_item_id IS NOT NULL AND NEW.exception_item_id IS NOT OLD.exception_item_id)
    OR (NEW.exception_item_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM exception_pool_items e
        WHERE e.id = NEW.exception_item_id
          AND e.firm_id = NEW.firm_id
          AND e.company_id = NEW.company_id
    ))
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

-- Linkage guards: same company / channel / book, append-only -------------------
CREATE TRIGGER IF NOT EXISTS connector_record_links_insert_guard
BEFORE INSERT ON connector_record_links
WHEN NOT EXISTS (
    SELECT 1 FROM connector_records r
    WHERE r.id = NEW.record_id
      AND r.firm_id = NEW.firm_id
      AND r.company_id = NEW.company_id
      AND r.channel = NEW.channel
)
OR (NEW.book_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id
      AND b.firm_id = NEW.firm_id
      AND b.company_id = NEW.company_id
))
BEGIN
    SELECT RAISE(ABORT, 'connector record link must reference a record in the same company and channel');
END;

CREATE TRIGGER IF NOT EXISTS connector_record_links_no_update
BEFORE UPDATE ON connector_record_links
BEGIN
    SELECT RAISE(ABORT, 'connector record links are append-only');
END;

CREATE TRIGGER IF NOT EXISTS connector_record_links_no_delete
BEFORE DELETE ON connector_record_links
BEGIN
    SELECT RAISE(ABORT, 'connector record links are append-only');
END;

CREATE TRIGGER IF NOT EXISTS connector_bank_matches_insert_guard
BEFORE INSERT ON connector_bank_matches
WHEN NOT EXISTS (
    SELECT 1 FROM connector_records r
    WHERE r.id = NEW.receipt_record_id
      AND r.firm_id = NEW.firm_id
      AND r.company_id = NEW.company_id
      AND r.channel = 'bank_receipt'
)
OR NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id
      AND b.firm_id = NEW.firm_id
      AND b.company_id = NEW.company_id
)
OR (NEW.statement_record_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM connector_records r
    WHERE r.id = NEW.statement_record_id
      AND r.firm_id = NEW.firm_id
      AND r.company_id = NEW.company_id
      AND r.channel = 'bank_statement'
))
OR (NEW.statement_line_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM bank_statement_lines l
    WHERE l.id = NEW.statement_line_id
      AND l.book_id = NEW.book_id
))
OR (NEW.exception_item_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM exception_pool_items e
    WHERE e.id = NEW.exception_item_id
      AND e.firm_id = NEW.firm_id
      AND e.company_id = NEW.company_id
))
BEGIN
    SELECT RAISE(ABORT, 'connector bank match must reference a receipt and line in the same company and book');
END;

CREATE TRIGGER IF NOT EXISTS connector_bank_matches_update_guard
BEFORE UPDATE ON connector_bank_matches
WHEN NEW.id <> OLD.id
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
        OR NEW.statement_line_id IS NOT OLD.statement_line_id
        OR NEW.statement_record_id IS NOT OLD.statement_record_id
        OR NEW.reason <> OLD.reason
        OR NEW.detail_json <> OLD.detail_json
    ))
    OR (NEW.statement_line_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM bank_statement_lines l
        WHERE l.id = NEW.statement_line_id
          AND l.book_id = NEW.book_id
    ))
    OR (NEW.exception_item_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM exception_pool_items e
        WHERE e.id = NEW.exception_item_id
          AND e.firm_id = NEW.firm_id
          AND e.company_id = NEW.company_id
    ))
BEGIN
    SELECT RAISE(ABORT, 'connector bank match update violates append-only linkage rules');
END;

CREATE TRIGGER IF NOT EXISTS connector_bank_matches_no_delete
BEFORE DELETE ON connector_bank_matches
BEGIN
    SELECT RAISE(ABORT, 'connector bank matches cannot be deleted');
END;
