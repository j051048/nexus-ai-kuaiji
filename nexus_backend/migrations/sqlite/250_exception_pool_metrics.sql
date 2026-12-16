-- compatibility: incremental
-- P2 B8/B9: unified exception pool (aggregating document exceptions,
-- withdrawn voucher requests, case exceptions, intelligence findings and
-- manual registrations) with append-only source/event trails, plus an
-- append-only automation metric event stream. Exception items can never be
-- deleted and can only be resolved with an explicit resolution code and note.
-- The pool is a view over the original business records; it never replaces or
-- silently closes them.

CREATE TABLE IF NOT EXISTS exception_pool_items (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT REFERENCES books(id),
    dedup_key TEXT NOT NULL CHECK (length(trim(dedup_key)) BETWEEN 2 AND 200),
    source_type TEXT NOT NULL CHECK (source_type IN (
        'document','document_voucher','case','intelligence','manual'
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
    UNIQUE (firm_id, company_id, dedup_key),
    CHECK (status <> 'resolved' OR (
        resolved_at IS NOT NULL AND resolved_by IS NOT NULL
        AND resolution_code IS NOT NULL
        AND resolution_note IS NOT NULL AND length(trim(resolution_note)) >= 2
    ))
);

CREATE INDEX IF NOT EXISTS idx_exception_pool_items_scope
    ON exception_pool_items (firm_id, company_id, status, due_at);
CREATE INDEX IF NOT EXISTS idx_exception_pool_items_assignee
    ON exception_pool_items (firm_id, company_id, assignee_id, status);

CREATE TABLE IF NOT EXISTS exception_pool_sources (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    item_id TEXT NOT NULL REFERENCES exception_pool_items(id),
    source_type TEXT NOT NULL CHECK (source_type IN (
        'document','document_voucher','case','intelligence','manual'
    )),
    source_id TEXT NOT NULL,
    source_ref TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '' CHECK (length(detail) <= 1000),
    linked_by TEXT NOT NULL REFERENCES users(id),
    linked_at TEXT NOT NULL,
    UNIQUE (firm_id, company_id, source_type, source_id)
);
CREATE INDEX IF NOT EXISTS idx_exception_pool_sources_item
    ON exception_pool_sources (item_id, linked_at, id);

CREATE TABLE IF NOT EXISTS exception_pool_events (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    item_id TEXT NOT NULL REFERENCES exception_pool_items(id),
    sequence INTEGER NOT NULL CHECK (sequence >= 1),
    action TEXT NOT NULL CHECK (action IN (
        'collected','merged','assigned','claimed','started','commented',
        'resolved','reopened'
    )),
    actor_id TEXT NOT NULL REFERENCES users(id),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 1000),
    from_status TEXT,
    to_status TEXT,
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    UNIQUE (item_id, sequence)
);
CREATE INDEX IF NOT EXISTS idx_exception_pool_events_item
    ON exception_pool_events (item_id, sequence);

CREATE TABLE IF NOT EXISTS automation_metric_events (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT REFERENCES books(id),
    event_type TEXT NOT NULL CHECK (event_type IN (
        'document_submitted','document_approved','document_rejected',
        'document_cancelled','document_exception_recorded',
        'voucher_requested','voucher_posted','voucher_withdrawn',
        'voucher_reversal_requested','voucher_reversal_posted',
        'pool_item_collected','pool_item_assigned','pool_item_claimed',
        'pool_item_resolved','pool_item_reopened'
    )),
    object_type TEXT NOT NULL CHECK (object_type IN ('document','pool_item','voucher')),
    object_id TEXT NOT NULL,
    document_type TEXT,
    period TEXT,
    actor_id TEXT REFERENCES users(id),
    occurred_at TEXT NOT NULL,
    dedup_key TEXT NOT NULL UNIQUE,
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_automation_metric_events_scope
    ON automation_metric_events (firm_id, company_id, occurred_at);
CREATE INDEX IF NOT EXISTS idx_automation_metric_events_object
    ON automation_metric_events (object_type, object_id);

-- Exception pool item guards -------------------------------------------------
CREATE TRIGGER IF NOT EXISTS exception_pool_items_insert_guard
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

CREATE TRIGGER IF NOT EXISTS exception_pool_items_identity_guard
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

CREATE TRIGGER IF NOT EXISTS exception_pool_items_resolution_guard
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

CREATE TRIGGER IF NOT EXISTS exception_pool_items_no_delete
BEFORE DELETE ON exception_pool_items
BEGIN
    SELECT RAISE(ABORT, 'exception pool items cannot be deleted');
END;

-- Append-only source links ---------------------------------------------------
CREATE TRIGGER IF NOT EXISTS exception_pool_sources_insert_guard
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

CREATE TRIGGER IF NOT EXISTS exception_pool_sources_no_update
BEFORE UPDATE ON exception_pool_sources
BEGIN
    SELECT RAISE(ABORT, 'exception pool sources are append-only');
END;

CREATE TRIGGER IF NOT EXISTS exception_pool_sources_no_delete
BEFORE DELETE ON exception_pool_sources
BEGIN
    SELECT RAISE(ABORT, 'exception pool sources are append-only');
END;

-- Append-only pool event trail ----------------------------------------------
CREATE TRIGGER IF NOT EXISTS exception_pool_events_insert_guard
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

CREATE TRIGGER IF NOT EXISTS exception_pool_events_no_update
BEFORE UPDATE ON exception_pool_events
BEGIN
    SELECT RAISE(ABORT, 'exception pool events are append-only');
END;

CREATE TRIGGER IF NOT EXISTS exception_pool_events_no_delete
BEFORE DELETE ON exception_pool_events
BEGIN
    SELECT RAISE(ABORT, 'exception pool events are append-only');
END;

-- Append-only automation metric events --------------------------------------
CREATE TRIGGER IF NOT EXISTS automation_metric_events_insert_guard
BEFORE INSERT ON automation_metric_events
WHEN NEW.book_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id
      AND b.firm_id = NEW.firm_id
      AND b.company_id = NEW.company_id
)
BEGIN
    SELECT RAISE(ABORT, 'automation metric event book must belong to its company');
END;

CREATE TRIGGER IF NOT EXISTS automation_metric_events_no_update
BEFORE UPDATE ON automation_metric_events
BEGIN
    SELECT RAISE(ABORT, 'automation metric events are append-only');
END;

CREATE TRIGGER IF NOT EXISTS automation_metric_events_no_delete
BEFORE DELETE ON automation_metric_events
BEGIN
    SELECT RAISE(ABORT, 'automation metric events are append-only');
END;
