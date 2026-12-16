-- compatibility: incremental
-- P2 C7/C8: L2 automation task runs, suggestions, confirm attempts, audit
-- events and per-book L2/L3 settings for document classification / accrual
-- template matching, exact bank receipt matching suggestions and invoice to
-- voucher suggestions. Also widens the exception pool source_type CHECK to
-- accept 'automation' (low-confidence suggestions escalate to the pool).
-- Historical migrations 250/251/344/345 stay byte-for-byte untouched; this
-- forward migration rebuilds the pool item/source tables only to widen the
-- CHECK, preserving every column and guard trigger with its original meaning.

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

CREATE TABLE exception_pool_items_v2 (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT REFERENCES books(id),
    dedup_key TEXT NOT NULL CHECK (length(trim(dedup_key)) BETWEEN 2 AND 200),
    source_type TEXT NOT NULL CHECK (source_type IN (
        'document','document_voucher','case','intelligence','manual','automation'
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
        'document','document_voucher','case','intelligence','manual','automation'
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

-- Automation settings ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS automation_settings (
    book_id TEXT PRIMARY KEY REFERENCES books(id),
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    l3_enabled INTEGER NOT NULL DEFAULT 0 CHECK (l3_enabled IN (0, 1)),
    l3_whitelist_json TEXT NOT NULL DEFAULT '[]' CHECK (length(l3_whitelist_json) <= 2000),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    updated_by TEXT NOT NULL REFERENCES users(id),
    updated_at TEXT NOT NULL,
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS automation_settings_book_guard
BEFORE INSERT ON automation_settings
WHEN NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id
      AND b.firm_id = NEW.firm_id
      AND b.company_id = NEW.company_id
)
BEGIN
    SELECT RAISE(ABORT, 'automation settings book must belong to its company');
END;

CREATE TRIGGER IF NOT EXISTS automation_settings_identity_guard
BEFORE UPDATE ON automation_settings
WHEN NEW.book_id <> OLD.book_id
    OR NEW.firm_id <> OLD.firm_id
    OR NEW.company_id <> OLD.company_id
    OR NEW.created_by <> OLD.created_by
    OR NEW.created_at <> OLD.created_at
BEGIN
    SELECT RAISE(ABORT, 'automation settings identity is immutable');
END;

CREATE TRIGGER IF NOT EXISTS automation_settings_no_delete
BEFORE DELETE ON automation_settings
BEGIN
    SELECT RAISE(ABORT, 'automation settings cannot be deleted');
END;

-- Automation runs -------------------------------------------------------------
CREATE TABLE IF NOT EXISTS automation_runs (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    task_type TEXT NOT NULL CHECK (task_type IN (
        'document_classification','bank_match','invoice_voucher'
    )),
    idempotency_key TEXT CHECK (
        idempotency_key IS NULL OR length(trim(idempotency_key)) BETWEEN 1 AND 120
    ),
    request_hash TEXT NOT NULL CHECK (length(request_hash) = 64),
    request_json TEXT NOT NULL DEFAULT '{}' CHECK (length(request_json) <= 200000),
    result_json TEXT NOT NULL DEFAULT '{}' CHECK (length(result_json) <= 400000),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    UNIQUE (firm_id, company_id, book_id, task_type, idempotency_key)
);
CREATE INDEX IF NOT EXISTS idx_automation_runs_book
    ON automation_runs (firm_id, company_id, book_id, created_at);

CREATE TRIGGER IF NOT EXISTS automation_runs_insert_guard
BEFORE INSERT ON automation_runs
WHEN NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id
      AND b.firm_id = NEW.firm_id
      AND b.company_id = NEW.company_id
)
BEGIN
    SELECT RAISE(ABORT, 'automation run book must belong to its company');
END;

CREATE TRIGGER IF NOT EXISTS automation_runs_identity_guard
BEFORE UPDATE ON automation_runs
WHEN NEW.id <> OLD.id
    OR NEW.firm_id <> OLD.firm_id
    OR NEW.company_id <> OLD.company_id
    OR NEW.book_id <> OLD.book_id
    OR NEW.task_type <> OLD.task_type
    OR NEW.idempotency_key IS NOT OLD.idempotency_key
    OR NEW.request_hash <> OLD.request_hash
    OR NEW.request_json <> OLD.request_json
    OR NEW.created_by <> OLD.created_by
    OR NEW.created_at <> OLD.created_at
BEGIN
    SELECT RAISE(ABORT, 'automation run identity is immutable');
END;

CREATE TRIGGER IF NOT EXISTS automation_runs_no_delete
BEFORE DELETE ON automation_runs
BEGIN
    SELECT RAISE(ABORT, 'automation runs cannot be deleted');
END;

-- Automation suggestions ------------------------------------------------------
CREATE TABLE IF NOT EXISTS automation_suggestions (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    run_id TEXT NOT NULL REFERENCES automation_runs(id),
    task_type TEXT NOT NULL CHECK (task_type IN (
        'document_classification','bank_match','invoice_voucher'
    )),
    status TEXT NOT NULL CHECK (status IN (
        'suggested','manual_review','confirmed','confirm_failed','rejected'
    )),
    dedup_key TEXT NOT NULL CHECK (length(trim(dedup_key)) BETWEEN 2 AND 200),
    rule_id TEXT NOT NULL CHECK (length(trim(rule_id)) BETWEEN 1 AND 80),
    level TEXT NOT NULL DEFAULT 'L2' CHECK (level IN ('L2','L3')),
    confidence REAL NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
    confidence_band TEXT NOT NULL CHECK (confidence_band IN ('high','low')),
    title TEXT NOT NULL CHECK (length(trim(title)) BETWEEN 2 AND 200),
    source_ref TEXT NOT NULL DEFAULT '' CHECK (length(source_ref) <= 200),
    payload_json TEXT NOT NULL DEFAULT '{}' CHECK (length(payload_json) <= 200000),
    evidence_json TEXT NOT NULL DEFAULT '{}' CHECK (length(evidence_json) <= 100000),
    exception_item_id TEXT REFERENCES exception_pool_items(id),
    confirmed_by TEXT REFERENCES users(id),
    confirmed_at TEXT,
    result_json TEXT NOT NULL DEFAULT '' CHECK (length(result_json) <= 200000),
    last_error TEXT NOT NULL DEFAULT '' CHECK (length(last_error) <= 1000),
    rejected_by TEXT REFERENCES users(id),
    rejected_at TEXT,
    rejection_reason TEXT NOT NULL DEFAULT '' CHECK (length(rejection_reason) <= 500),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL REFERENCES users(id),
    updated_at TEXT NOT NULL,
    UNIQUE (firm_id, company_id, dedup_key),
    CHECK (status <> 'confirmed' OR (
        confirmed_by IS NOT NULL AND confirmed_at IS NOT NULL AND length(result_json) > 0
    )),
    CHECK (status <> 'confirm_failed' OR (
        confirmed_by IS NOT NULL AND confirmed_at IS NOT NULL
        AND length(trim(last_error)) >= 2 AND length(result_json) = 0
    )),
    CHECK (status <> 'rejected' OR (
        rejected_by IS NOT NULL AND rejected_at IS NOT NULL
        AND length(trim(rejection_reason)) >= 2
    ))
);
CREATE INDEX IF NOT EXISTS idx_automation_suggestions_book
    ON automation_suggestions (firm_id, company_id, book_id, task_type, status, created_at);

CREATE TRIGGER IF NOT EXISTS automation_suggestions_insert_guard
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

CREATE TRIGGER IF NOT EXISTS automation_suggestions_identity_guard
BEFORE UPDATE ON automation_suggestions
WHEN NEW.id <> OLD.id
    OR NEW.firm_id <> OLD.firm_id
    OR NEW.company_id <> OLD.company_id
    OR NEW.book_id <> OLD.book_id
    OR NEW.run_id <> OLD.run_id
    OR NEW.task_type <> OLD.task_type
    OR NEW.dedup_key <> OLD.dedup_key
    OR NEW.rule_id <> OLD.rule_id
    OR NEW.level <> OLD.level
    OR NEW.confidence <> OLD.confidence
    OR NEW.confidence_band <> OLD.confidence_band
    OR NEW.title <> OLD.title
    OR NEW.source_ref <> OLD.source_ref
    OR NEW.payload_json <> OLD.payload_json
    OR NEW.evidence_json <> OLD.evidence_json
    OR NEW.created_by <> OLD.created_by
    OR NEW.created_at <> OLD.created_at
    OR (NEW.exception_item_id IS NOT OLD.exception_item_id AND OLD.exception_item_id IS NOT NULL)
BEGIN
    SELECT RAISE(ABORT, 'automation suggestion identity and evidence are immutable');
END;

CREATE TRIGGER IF NOT EXISTS automation_suggestions_outcome_guard
BEFORE UPDATE ON automation_suggestions
WHEN NEW.status <> OLD.status AND NOT (
    (OLD.status = 'suggested' AND NEW.status IN ('confirmed','confirm_failed','rejected'))
    OR (OLD.status = 'manual_review' AND NEW.status = 'rejected')
)
BEGIN
    SELECT RAISE(ABORT, 'automation suggestion outcome transition is not allowed');
END;

CREATE TRIGGER IF NOT EXISTS automation_suggestions_no_delete
BEFORE DELETE ON automation_suggestions
BEGIN
    SELECT RAISE(ABORT, 'automation suggestions cannot be deleted');
END;

-- Automation confirm attempts -------------------------------------------------
CREATE TABLE IF NOT EXISTS automation_confirm_attempts (
    id TEXT PRIMARY KEY,
    suggestion_id TEXT NOT NULL UNIQUE REFERENCES automation_suggestions(id),
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    task_type TEXT NOT NULL CHECK (task_type IN (
        'document_classification','bank_match','invoice_voucher'
    )),
    status TEXT NOT NULL CHECK (status IN ('started','succeeded','failed')),
    actor_id TEXT NOT NULL REFERENCES users(id),
    started_at TEXT NOT NULL,
    finished_at TEXT,
    result_json TEXT NOT NULL DEFAULT '' CHECK (length(result_json) <= 200000),
    error TEXT NOT NULL DEFAULT '' CHECK (length(error) <= 1000),
    request_version INTEGER NOT NULL CHECK (request_version >= 1),
    CHECK (status = 'started' OR finished_at IS NOT NULL),
    CHECK (status <> 'succeeded' OR (length(result_json) > 0 AND length(error) = 0)),
    CHECK (status <> 'failed' OR (length(trim(error)) >= 2 AND length(result_json) = 0))
);

CREATE TRIGGER IF NOT EXISTS automation_confirm_attempts_insert_guard
BEFORE INSERT ON automation_confirm_attempts
WHEN NOT EXISTS (
    SELECT 1 FROM automation_suggestions s
    WHERE s.id = NEW.suggestion_id
      AND s.firm_id = NEW.firm_id
      AND s.company_id = NEW.company_id
      AND s.book_id = NEW.book_id
      AND s.task_type = NEW.task_type
)
BEGIN
    SELECT RAISE(ABORT, 'automation confirm attempt must reference a suggestion in the same company');
END;

CREATE TRIGGER IF NOT EXISTS automation_confirm_attempts_identity_guard
BEFORE UPDATE ON automation_confirm_attempts
WHEN NEW.id <> OLD.id
    OR NEW.suggestion_id <> OLD.suggestion_id
    OR NEW.firm_id <> OLD.firm_id
    OR NEW.company_id <> OLD.company_id
    OR NEW.book_id <> OLD.book_id
    OR NEW.task_type <> OLD.task_type
    OR NEW.actor_id <> OLD.actor_id
    OR NEW.started_at <> OLD.started_at
    OR NEW.request_version <> OLD.request_version
BEGIN
    SELECT RAISE(ABORT, 'automation confirm attempt identity is immutable');
END;

CREATE TRIGGER IF NOT EXISTS automation_confirm_attempts_outcome_guard
BEFORE UPDATE ON automation_confirm_attempts
WHEN OLD.status <> 'started'
    OR NEW.status NOT IN ('succeeded','failed')
BEGIN
    SELECT RAISE(ABORT, 'automation confirm attempt can only finish once from started');
END;

CREATE TRIGGER IF NOT EXISTS automation_confirm_attempts_no_delete
BEFORE DELETE ON automation_confirm_attempts
BEGIN
    SELECT RAISE(ABORT, 'automation confirm attempts cannot be deleted');
END;

-- Automation events (append-only) ---------------------------------------------
CREATE TABLE IF NOT EXISTS automation_events (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    suggestion_id TEXT REFERENCES automation_suggestions(id),
    run_id TEXT REFERENCES automation_runs(id),
    action TEXT NOT NULL CHECK (action IN (
        'task_run','settings_updated','suggestion_created','suggestion_reused',
        'manual_escalated','exception_linked','confirm_attempt','confirm_succeeded',
        'confirm_failed','suggestion_rejected','l3_auto_draft'
    )),
    actor_id TEXT NOT NULL REFERENCES users(id),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 500),
    payload_json TEXT NOT NULL DEFAULT '{}' CHECK (length(payload_json) <= 20000),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_automation_events_suggestion
    ON automation_events (suggestion_id, created_at, id);
CREATE INDEX IF NOT EXISTS idx_automation_events_book
    ON automation_events (firm_id, company_id, book_id, created_at);

CREATE TRIGGER IF NOT EXISTS automation_events_insert_guard
BEFORE INSERT ON automation_events
WHEN NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id
      AND b.firm_id = NEW.firm_id
      AND b.company_id = NEW.company_id
)
OR (NEW.suggestion_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM automation_suggestions s
    WHERE s.id = NEW.suggestion_id
      AND s.firm_id = NEW.firm_id
      AND s.company_id = NEW.company_id
))
OR (NEW.run_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM automation_runs r
    WHERE r.id = NEW.run_id
      AND r.firm_id = NEW.firm_id
      AND r.company_id = NEW.company_id
))
BEGIN
    SELECT RAISE(ABORT, 'automation event must reference records in the same company');
END;

CREATE TRIGGER IF NOT EXISTS automation_events_no_update
BEFORE UPDATE ON automation_events
BEGIN
    SELECT RAISE(ABORT, 'automation events are append-only');
END;

CREATE TRIGGER IF NOT EXISTS automation_events_no_delete
BEFORE DELETE ON automation_events
BEGIN
    SELECT RAISE(ABORT, 'automation events are append-only');
END;
