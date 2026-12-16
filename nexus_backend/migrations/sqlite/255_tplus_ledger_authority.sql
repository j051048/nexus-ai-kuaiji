-- compatibility: incremental
-- P2 D1/D3: company-level ledger authority (ours default / external) with
-- controlled switching and append-only events, plus T+ standard export batches
-- (vouchers / trial balance), versioned content, receipts and per-item
-- differences. Also widens the exception pool source_type CHECK to accept
-- 'tplus_export' (receipt differences escalate to the pool; nothing auto-pushes
-- or auto-closes them). Historical migrations 254/348 stay byte-for-byte
-- untouched; this forward migration rebuilds the pool item/source tables only
-- to widen the CHECK, preserving every column and guard trigger.
DROP TRIGGER IF EXISTS exception_pool_items_insert_guard;
DROP TRIGGER IF EXISTS exception_pool_items_identity_guard;
DROP TRIGGER IF EXISTS exception_pool_items_resolution_guard;
DROP TRIGGER IF EXISTS exception_pool_items_no_delete;
DROP TRIGGER IF EXISTS exception_pool_items_merge_guard;
DROP TRIGGER IF EXISTS exception_pool_sources_insert_guard;
DROP TRIGGER IF EXISTS exception_pool_sources_no_update;
DROP TRIGGER IF EXISTS exception_pool_sources_no_delete;
-- Triggers on other tables referencing exception_pool_items must be dropped
-- before the rebuild: SQLite re-parses every trigger when the renamed table
-- is swapped in, and a dangling reference to the dropped old table makes the
-- whole migration fail on a fresh database. They are recreated verbatim below.
DROP TRIGGER IF EXISTS exception_pool_events_insert_guard;
DROP TRIGGER IF EXISTS exception_pool_events_no_update;
DROP TRIGGER IF EXISTS exception_pool_events_no_delete;
DROP TRIGGER IF EXISTS connector_errors_insert_guard;
DROP TRIGGER IF EXISTS connector_errors_identity_guard;
DROP TRIGGER IF EXISTS connector_bank_matches_insert_guard;
DROP TRIGGER IF EXISTS connector_bank_matches_update_guard;
DROP TRIGGER IF EXISTS automation_suggestions_insert_guard;

CREATE TABLE exception_pool_items_v2 (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT REFERENCES books(id),
    dedup_key TEXT NOT NULL CHECK (length(trim(dedup_key)) BETWEEN 2 AND 200),
    source_type TEXT NOT NULL CHECK (source_type IN (
        'document','document_voucher','case','intelligence','manual','automation','tplus_export'
    )),
    source_id TEXT NOT NULL,
    source_ref TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL CHECK (length(trim(title)) BETWEEN 2 AND 200),
    category TEXT NOT NULL CHECK (category IN (
        'incomplete','amount_mismatch','source_missing','approval_missing',
        'other','case_overdue','intelligence'
    )),
    severity TEXT NOT NULL CHECK (severity IN ('warning','blocking')),
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN (
        'open','acknowledged','in_progress','resolved'
    )),
    priority TEXT NOT NULL DEFAULT 'normal' CHECK (priority IN ('normal','high','urgent')),
    assignee_id TEXT REFERENCES users(id),
    due_at TEXT,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    resolved_at TEXT,
    resolved_by TEXT REFERENCES users(id),
    resolution_code TEXT CHECK (resolution_code IS NULL OR resolution_code IN (
        'fixed','false_positive','duplicate','accepted'
    )),
    resolution_note TEXT,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL REFERENCES users(id),
    updated_at TEXT NOT NULL,
    merged_into TEXT REFERENCES exception_pool_items(id),
    merged_at TEXT,
    merged_by TEXT REFERENCES users(id),
    UNIQUE (firm_id, company_id, dedup_key),
    CHECK (status <> 'resolved' OR (
        resolved_at IS NOT NULL AND resolved_by IS NOT NULL
        AND resolution_code IS NOT NULL
        AND resolution_note IS NOT NULL AND length(trim(resolution_note)) >= 2
    ))
);
INSERT INTO exception_pool_items_v2 (
    id, firm_id, company_id, book_id, dedup_key, source_type, source_id,
    source_ref, title, category, severity, status, priority, assignee_id,
    due_at, first_seen_at, last_seen_at, resolved_at, resolved_by,
    resolution_code, resolution_note, version, created_by, created_at,
    updated_by, updated_at, merged_into, merged_at, merged_by
)
SELECT
    id, firm_id, company_id, book_id, dedup_key, source_type, source_id,
    source_ref, title, category, severity, status, priority, assignee_id,
    due_at, first_seen_at, last_seen_at, resolved_at, resolved_by,
    resolution_code, resolution_note, version, created_by, created_at,
    updated_by, updated_at, merged_into, merged_at, merged_by
FROM exception_pool_items;
DROP TABLE exception_pool_items;
ALTER TABLE exception_pool_items_v2 RENAME TO exception_pool_items;

CREATE INDEX IF NOT EXISTS idx_exception_pool_items_scope
    ON exception_pool_items (firm_id, company_id, status, due_at);
CREATE INDEX IF NOT EXISTS idx_exception_pool_items_assignee
    ON exception_pool_items (firm_id, company_id, assignee_id, status);
CREATE INDEX IF NOT EXISTS idx_exception_pool_items_merged_into
    ON exception_pool_items (merged_into);

CREATE TRIGGER exception_pool_items_insert_guard
BEFORE INSERT ON exception_pool_items
WHEN NEW.book_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id
      AND b.firm_id = NEW.firm_id
      AND b.company_id = NEW.company_id
)
BEGIN
    SELECT RAISE(ABORT, 'exception pool item book must belong to its company');
END;

CREATE TRIGGER exception_pool_items_identity_guard
BEFORE UPDATE ON exception_pool_items
WHEN NEW.id <> OLD.id
    OR NEW.firm_id <> OLD.firm_id
    OR NEW.company_id <> OLD.company_id
    OR NEW.dedup_key <> OLD.dedup_key
    OR NEW.source_type <> OLD.source_type
    OR NEW.source_id <> OLD.source_id
    OR NEW.category <> OLD.category
    OR NEW.created_by <> OLD.created_by
    OR NEW.created_at <> OLD.created_at
BEGIN
    SELECT RAISE(ABORT, 'exception pool item identity is immutable');
END;

CREATE TRIGGER exception_pool_items_resolution_guard
BEFORE UPDATE ON exception_pool_items
WHEN NEW.status = 'resolved' AND (
    NEW.resolved_at IS NULL
    OR NEW.resolved_by IS NULL
    OR NEW.resolution_code IS NULL
    OR NEW.resolution_note IS NULL
    OR length(trim(NEW.resolution_note)) < 2
)
BEGIN
    SELECT RAISE(ABORT, 'exception pool item requires resolution code and note to resolve');
END;

CREATE TRIGGER exception_pool_items_no_delete
BEFORE DELETE ON exception_pool_items
BEGIN
    SELECT RAISE(ABORT, 'exception pool items cannot be deleted');
END;

CREATE TRIGGER exception_pool_items_merge_guard
BEFORE UPDATE ON exception_pool_items
WHEN NEW.merged_into IS NOT OLD.merged_into
    OR NEW.merged_at IS NOT OLD.merged_at
    OR NEW.merged_by IS NOT OLD.merged_by
    OR (NEW.merged_into IS NOT NULL AND (
        NEW.merged_at IS NULL
        OR NEW.merged_by IS NULL
        OR NEW.status <> 'resolved'
        OR NEW.resolution_code IS NOT 'duplicate'
        OR NEW.resolution_note IS NULL
        OR length(trim(NEW.resolution_note)) < 2
    ))
BEGIN
    SELECT CASE
        WHEN NEW.merged_into IS NULL
            OR NEW.merged_into = NEW.id
            OR NEW.merged_at IS NULL
            OR NEW.merged_by IS NULL
            OR OLD.merged_into IS NOT NULL
        THEN RAISE(ABORT, 'exception pool merge link is immutable and requires target, time and actor')
        WHEN NEW.merged_into IS NOT NULL AND (
            NEW.status <> 'resolved'
            OR NEW.resolution_code IS NOT 'duplicate'
            OR NEW.resolution_note IS NULL
            OR length(trim(NEW.resolution_note)) < 2
        )
        THEN RAISE(ABORT, 'merged exception pool item must be resolved as duplicate with a note')
        WHEN NOT EXISTS (
            SELECT 1 FROM exception_pool_items t
            WHERE t.id = NEW.merged_into
              AND t.firm_id = NEW.firm_id
              AND t.company_id = NEW.company_id
              AND t.merged_into IS NULL
        )
        THEN RAISE(ABORT, 'exception pool merge target must be an unmerged item in the same company')
    END;
END;

CREATE TABLE exception_pool_sources_v2 (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    item_id TEXT NOT NULL REFERENCES exception_pool_items(id),
    source_type TEXT NOT NULL CHECK (source_type IN (
        'document','document_voucher','case','intelligence','manual','automation','tplus_export'
    )),
    source_id TEXT NOT NULL,
    source_ref TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '' CHECK (length(detail) <= 1000),
    linked_by TEXT NOT NULL REFERENCES users(id),
    linked_at TEXT NOT NULL,
    UNIQUE (firm_id, company_id, source_type, source_id)
);
INSERT INTO exception_pool_sources_v2 (
    id, firm_id, company_id, item_id, source_type, source_id, source_ref,
    detail, linked_by, linked_at
)
SELECT
    id, firm_id, company_id, item_id, source_type, source_id, source_ref,
    detail, linked_by, linked_at
FROM exception_pool_sources;
DROP TABLE exception_pool_sources;
ALTER TABLE exception_pool_sources_v2 RENAME TO exception_pool_sources;

CREATE INDEX IF NOT EXISTS idx_exception_pool_sources_item
    ON exception_pool_sources (item_id, linked_at, id);

CREATE TRIGGER exception_pool_sources_insert_guard
BEFORE INSERT ON exception_pool_sources
WHEN NOT EXISTS (
    SELECT 1 FROM exception_pool_items i
    WHERE i.id = NEW.item_id
      AND i.firm_id = NEW.firm_id
      AND i.company_id = NEW.company_id
)
BEGIN
    SELECT RAISE(ABORT, 'exception pool source must reference an item in the same company');
END;

CREATE TRIGGER exception_pool_sources_no_update
BEFORE UPDATE ON exception_pool_sources
BEGIN
    SELECT RAISE(ABORT, 'exception pool sources are append-only');
END;

CREATE TRIGGER exception_pool_sources_no_delete
BEFORE DELETE ON exception_pool_sources
BEGIN
    SELECT RAISE(ABORT, 'exception pool sources are append-only');
END;

-- Recreate the triggers dropped above, with their original definitions.
CREATE TRIGGER exception_pool_events_insert_guard
BEFORE INSERT ON exception_pool_events
WHEN NOT EXISTS (
    SELECT 1 FROM exception_pool_items i
    WHERE i.id = NEW.item_id
      AND i.firm_id = NEW.firm_id
      AND i.company_id = NEW.company_id
)
BEGIN
    SELECT RAISE(ABORT, 'exception pool event must reference an item in the same company');
END;

CREATE TRIGGER exception_pool_events_no_update
BEFORE UPDATE ON exception_pool_events
BEGIN
    SELECT RAISE(ABORT, 'exception pool events are append-only');
END;

CREATE TRIGGER exception_pool_events_no_delete
BEFORE DELETE ON exception_pool_events
BEGIN
    SELECT RAISE(ABORT, 'exception pool events are append-only');
END;

CREATE TRIGGER connector_errors_insert_guard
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

CREATE TRIGGER connector_errors_identity_guard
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

CREATE TRIGGER connector_bank_matches_insert_guard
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

CREATE TRIGGER connector_bank_matches_update_guard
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

CREATE TRIGGER automation_suggestions_insert_guard
BEFORE INSERT ON automation_suggestions
WHEN NOT EXISTS (
    SELECT 1 FROM automation_runs r
    WHERE r.id = NEW.run_id
      AND r.firm_id = NEW.firm_id
      AND r.company_id = NEW.company_id
      AND r.book_id = NEW.book_id
)
OR (NEW.exception_item_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM exception_pool_items i
    WHERE i.id = NEW.exception_item_id
      AND i.firm_id = NEW.firm_id
      AND i.company_id = NEW.company_id
))
BEGIN
    SELECT RAISE(ABORT, 'automation suggestion must reference run and exception item in the same company');
END;

-- D1: company ledger authority (default ours when no row exists) ------------
CREATE TABLE IF NOT EXISTS ledger_authority_settings (
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    authority TEXT NOT NULL CHECK (authority IN ('ours','external')),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    reason TEXT NOT NULL CHECK (length(trim(reason)) BETWEEN 2 AND 500),
    updated_by TEXT NOT NULL REFERENCES users(id),
    updated_at TEXT NOT NULL,
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    PRIMARY KEY (firm_id, company_id)
);

CREATE TRIGGER IF NOT EXISTS ledger_authority_settings_insert_guard
BEFORE INSERT ON ledger_authority_settings
WHEN NOT EXISTS (
    SELECT 1 FROM firm_clients fc
    JOIN companies c ON c.id = fc.company_id
    WHERE fc.firm_id = NEW.firm_id
      AND fc.company_id = NEW.company_id
      AND fc.status = 'active'
      AND c.status = 'active'
)
BEGIN
    SELECT RAISE(ABORT, 'ledger authority company must belong to an active firm client');
END;

CREATE TRIGGER IF NOT EXISTS ledger_authority_settings_identity_guard
BEFORE UPDATE ON ledger_authority_settings
WHEN NEW.firm_id <> OLD.firm_id
    OR NEW.company_id <> OLD.company_id
    OR NEW.created_by <> OLD.created_by
    OR NEW.created_at <> OLD.created_at
    OR NEW.version <= OLD.version
    OR NEW.authority = OLD.authority
BEGIN
    SELECT RAISE(ABORT, 'ledger authority identity is immutable and every update must switch mode');
END;

CREATE TRIGGER IF NOT EXISTS ledger_authority_settings_no_delete
BEFORE DELETE ON ledger_authority_settings
BEGIN
    SELECT RAISE(ABORT, 'ledger authority settings cannot be deleted');
END;

CREATE TABLE IF NOT EXISTS ledger_authority_events (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    action TEXT NOT NULL CHECK (action IN ('switch_to_ours','switch_to_external')),
    from_authority TEXT NOT NULL CHECK (from_authority IN ('ours','external')),
    to_authority TEXT NOT NULL CHECK (to_authority IN ('ours','external')),
    actor_id TEXT NOT NULL REFERENCES users(id),
    reason TEXT NOT NULL CHECK (length(trim(reason)) BETWEEN 2 AND 500),
    checks_json TEXT NOT NULL DEFAULT '{}' CHECK (length(checks_json) <= 4000),
    created_at TEXT NOT NULL,
    CHECK (from_authority <> to_authority)
);
CREATE INDEX IF NOT EXISTS idx_ledger_authority_events_company
    ON ledger_authority_events (firm_id, company_id, created_at, id);

CREATE TRIGGER IF NOT EXISTS ledger_authority_events_insert_guard
BEFORE INSERT ON ledger_authority_events
WHEN NOT EXISTS (
    SELECT 1 FROM ledger_authority_settings s
    WHERE s.firm_id = NEW.firm_id
      AND s.company_id = NEW.company_id
)
BEGIN
    SELECT RAISE(ABORT, 'ledger authority event must reference an existing setting in the same company');
END;

CREATE TRIGGER IF NOT EXISTS ledger_authority_events_no_update
BEFORE UPDATE ON ledger_authority_events
BEGIN
    SELECT RAISE(ABORT, 'ledger authority events are append-only');
END;

CREATE TRIGGER IF NOT EXISTS ledger_authority_events_no_delete
BEFORE DELETE ON ledger_authority_events
BEGIN
    SELECT RAISE(ABORT, 'ledger authority events are append-only');
END;

-- D3: T+ standard export batches, versions, items, receipts and per-item results
CREATE TABLE IF NOT EXISTS tplus_export_batches (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    period TEXT NOT NULL CHECK (period GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    dataset TEXT NOT NULL CHECK (dataset IN ('vouchers','trial_balance')),
    format_version TEXT NOT NULL DEFAULT 'tplus-standard-v1'
        CHECK (format_version = 'tplus-standard-v1'),
    idempotency_key TEXT NOT NULL CHECK (length(trim(idempotency_key)) BETWEEN 1 AND 120),
    request_fingerprint TEXT NOT NULL CHECK (length(request_fingerprint) = 64),
    current_version INTEGER NOT NULL DEFAULT 1 CHECK (current_version >= 1),
    status TEXT NOT NULL DEFAULT 'exported'
        CHECK (status IN ('exported','receipt_diff','receipt_matched')),
    content_sha256 TEXT NOT NULL CHECK (length(content_sha256) = 64),
    filename TEXT NOT NULL CHECK (length(trim(filename)) BETWEEN 4 AND 200),
    row_count INTEGER NOT NULL CHECK (row_count >= 0),
    total_debit_cents INTEGER NOT NULL CHECK (total_debit_cents >= 0),
    total_credit_cents INTEGER NOT NULL CHECK (total_credit_cents >= 0),
    authority_mode TEXT NOT NULL CHECK (authority_mode IN ('ours','external')),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 500),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL REFERENCES users(id),
    updated_at TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    UNIQUE (firm_id, company_id, book_id, idempotency_key)
);
CREATE INDEX IF NOT EXISTS idx_tplus_export_batches_book
    ON tplus_export_batches (firm_id, company_id, book_id, created_at, id);
CREATE INDEX IF NOT EXISTS idx_tplus_export_batches_company
    ON tplus_export_batches (firm_id, company_id, status);

CREATE TRIGGER IF NOT EXISTS tplus_export_batches_insert_guard
BEFORE INSERT ON tplus_export_batches
WHEN NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id
      AND b.firm_id = NEW.firm_id
      AND b.company_id = NEW.company_id
      AND b.period = NEW.period
)
BEGIN
    SELECT RAISE(ABORT, 'tplus export batch must reference a book in the same company and period');
END;

CREATE TRIGGER IF NOT EXISTS tplus_export_batches_update_guard
BEFORE UPDATE ON tplus_export_batches
WHEN NEW.id <> OLD.id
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
BEGIN
    SELECT RAISE(ABORT, 'tplus export batch update violates versioned export rules');
END;

CREATE TRIGGER IF NOT EXISTS tplus_export_batches_no_delete
BEFORE DELETE ON tplus_export_batches
BEGIN
    SELECT RAISE(ABORT, 'tplus export batches cannot be deleted');
END;

CREATE TABLE IF NOT EXISTS tplus_export_versions (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    batch_id TEXT NOT NULL REFERENCES tplus_export_batches(id),
    version INTEGER NOT NULL CHECK (version >= 1),
    content_text TEXT NOT NULL CHECK (length(content_text) BETWEEN 1 AND 4000000),
    content_sha256 TEXT NOT NULL CHECK (length(content_sha256) = 64),
    filename TEXT NOT NULL CHECK (length(trim(filename)) BETWEEN 4 AND 200),
    row_count INTEGER NOT NULL CHECK (row_count >= 0),
    total_debit_cents INTEGER NOT NULL CHECK (total_debit_cents >= 0),
    total_credit_cents INTEGER NOT NULL CHECK (total_credit_cents >= 0),
    reason TEXT NOT NULL DEFAULT '' CHECK (length(reason) <= 500),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    UNIQUE (batch_id, version)
);
CREATE INDEX IF NOT EXISTS idx_tplus_export_versions_batch
    ON tplus_export_versions (batch_id, version);

CREATE TRIGGER IF NOT EXISTS tplus_export_versions_insert_guard
BEFORE INSERT ON tplus_export_versions
WHEN NOT EXISTS (
    SELECT 1 FROM tplus_export_batches b
    WHERE b.id = NEW.batch_id
      AND b.firm_id = NEW.firm_id
      AND b.company_id = NEW.company_id
      AND NEW.version BETWEEN 1 AND b.current_version + 1
)
BEGIN
    SELECT RAISE(ABORT, 'tplus export version must reference its batch in the same company');
END;

CREATE TRIGGER IF NOT EXISTS tplus_export_versions_no_update
BEFORE UPDATE ON tplus_export_versions
BEGIN
    SELECT RAISE(ABORT, 'tplus export versions are append-only');
END;

CREATE TRIGGER IF NOT EXISTS tplus_export_versions_no_delete
BEFORE DELETE ON tplus_export_versions
BEGIN
    SELECT RAISE(ABORT, 'tplus export versions are append-only');
END;

CREATE TABLE IF NOT EXISTS tplus_export_items (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    batch_id TEXT NOT NULL REFERENCES tplus_export_batches(id),
    batch_version INTEGER NOT NULL CHECK (batch_version >= 1),
    item_key TEXT NOT NULL CHECK (length(trim(item_key)) BETWEEN 1 AND 200),
    row_no INTEGER NOT NULL CHECK (row_no >= 1),
    kind TEXT NOT NULL CHECK (kind IN ('voucher','account')),
    reference_id TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}' CHECK (length(payload_json) <= 20000),
    debit_cents INTEGER NOT NULL DEFAULT 0,
    credit_cents INTEGER NOT NULL DEFAULT 0,
    amount_cents INTEGER NOT NULL DEFAULT 0,
    content_hash TEXT NOT NULL CHECK (length(content_hash) = 64),
    created_at TEXT NOT NULL,
    UNIQUE (batch_id, batch_version, item_key)
);
CREATE INDEX IF NOT EXISTS idx_tplus_export_items_batch
    ON tplus_export_items (batch_id, batch_version, row_no);

CREATE TRIGGER IF NOT EXISTS tplus_export_items_insert_guard
BEFORE INSERT ON tplus_export_items
WHEN NOT EXISTS (
    SELECT 1 FROM tplus_export_versions v
    WHERE v.batch_id = NEW.batch_id
      AND v.version = NEW.batch_version
      AND v.firm_id = NEW.firm_id
      AND v.company_id = NEW.company_id
)
BEGIN
    SELECT RAISE(ABORT, 'tplus export item must reference a version in the same company');
END;

CREATE TRIGGER IF NOT EXISTS tplus_export_items_no_update
BEFORE UPDATE ON tplus_export_items
BEGIN
    SELECT RAISE(ABORT, 'tplus export items are append-only');
END;

CREATE TRIGGER IF NOT EXISTS tplus_export_items_no_delete
BEFORE DELETE ON tplus_export_items
BEGIN
    SELECT RAISE(ABORT, 'tplus export items are append-only');
END;

CREATE TABLE IF NOT EXISTS tplus_export_receipts (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    batch_id TEXT NOT NULL REFERENCES tplus_export_batches(id),
    batch_version INTEGER NOT NULL CHECK (batch_version >= 1),
    receipt_ref TEXT NOT NULL CHECK (length(trim(receipt_ref)) BETWEEN 2 AND 120),
    receipt_sha256 TEXT NOT NULL CHECK (length(receipt_sha256) = 64),
    content_text TEXT NOT NULL CHECK (length(content_text) BETWEEN 1 AND 4000000),
    result_status TEXT NOT NULL CHECK (result_status IN ('matched','diff')),
    matched_count INTEGER NOT NULL CHECK (matched_count >= 0),
    diff_count INTEGER NOT NULL CHECK (diff_count >= 0),
    item_count INTEGER NOT NULL CHECK (item_count >= 0),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 500),
    received_by TEXT NOT NULL REFERENCES users(id),
    received_at TEXT NOT NULL,
    UNIQUE (batch_id, batch_version, receipt_sha256)
);
CREATE INDEX IF NOT EXISTS idx_tplus_export_receipts_batch
    ON tplus_export_receipts (batch_id, batch_version);

CREATE TRIGGER IF NOT EXISTS tplus_export_receipts_insert_guard
BEFORE INSERT ON tplus_export_receipts
WHEN NOT EXISTS (
    SELECT 1 FROM tplus_export_batches b
    JOIN tplus_export_versions v
      ON v.batch_id = b.id AND v.version = NEW.batch_version
    WHERE b.id = NEW.batch_id
      AND b.firm_id = NEW.firm_id
      AND b.company_id = NEW.company_id
      AND b.current_version = NEW.batch_version
      AND v.firm_id = NEW.firm_id
      AND v.company_id = NEW.company_id
)
BEGIN
    SELECT RAISE(ABORT, 'tplus export receipt must reference the current version of its batch');
END;

CREATE TRIGGER IF NOT EXISTS tplus_export_receipts_no_update
BEFORE UPDATE ON tplus_export_receipts
BEGIN
    SELECT RAISE(ABORT, 'tplus export receipts are append-only');
END;

CREATE TRIGGER IF NOT EXISTS tplus_export_receipts_no_delete
BEFORE DELETE ON tplus_export_receipts
BEGIN
    SELECT RAISE(ABORT, 'tplus export receipts are append-only');
END;

CREATE TABLE IF NOT EXISTS tplus_export_receipt_items (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    receipt_id TEXT NOT NULL REFERENCES tplus_export_receipts(id),
    batch_id TEXT NOT NULL,
    batch_version INTEGER NOT NULL,
    item_key TEXT NOT NULL,
    external_ref TEXT NOT NULL DEFAULT '',
    reported_debit_cents INTEGER,
    reported_credit_cents INTEGER,
    reported_closing_cents INTEGER,
    receipt_status TEXT NOT NULL DEFAULT '' CHECK (receipt_status IN ('','成功','失败')),
    result TEXT NOT NULL CHECK (result IN ('matched','amount_diff','missing','extra','rejected')),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 500),
    exception_item_id TEXT REFERENCES exception_pool_items(id),
    created_at TEXT NOT NULL,
    UNIQUE (receipt_id, item_key)
);
CREATE INDEX IF NOT EXISTS idx_tplus_export_receipt_items_receipt
    ON tplus_export_receipt_items (receipt_id, item_key);

CREATE TRIGGER IF NOT EXISTS tplus_export_receipt_items_insert_guard
BEFORE INSERT ON tplus_export_receipt_items
WHEN NOT EXISTS (
    SELECT 1 FROM tplus_export_receipts r
    WHERE r.id = NEW.receipt_id
      AND r.firm_id = NEW.firm_id
      AND r.company_id = NEW.company_id
      AND r.batch_id = NEW.batch_id
      AND r.batch_version = NEW.batch_version
)
OR (NEW.exception_item_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM exception_pool_items e
    WHERE e.id = NEW.exception_item_id
      AND e.firm_id = NEW.firm_id
      AND e.company_id = NEW.company_id
))
BEGIN
    SELECT RAISE(ABORT, 'tplus export receipt item must reference a receipt in the same company');
END;

CREATE TRIGGER IF NOT EXISTS tplus_export_receipt_items_no_update
BEFORE UPDATE ON tplus_export_receipt_items
BEGIN
    SELECT RAISE(ABORT, 'tplus export receipt items are append-only');
END;

CREATE TRIGGER IF NOT EXISTS tplus_export_receipt_items_no_delete
BEFORE DELETE ON tplus_export_receipt_items
BEGIN
    SELECT RAISE(ABORT, 'tplus export receipt items are append-only');
END;
