-- compatibility: incremental
-- P2 B8/B9: unified exception pool (aggregating document exceptions,
-- withdrawn voucher requests, case exceptions, intelligence findings and
-- manual registrations) with append-only source/event trails, plus an
-- append-only automation metric event stream. Exception items can never be
-- deleted and can only be resolved with an explicit resolution code and note.
-- The pool is a view over the original business records; it never replaces or
-- silently closes them.
SET LOCAL search_path=accounting,pg_catalog;

CREATE TABLE IF NOT EXISTS accounting.exception_pool_items (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT REFERENCES accounting.books(id),
    dedup_key TEXT NOT NULL CHECK (char_length(btrim(dedup_key)) BETWEEN 2 AND 200),
    source_type TEXT NOT NULL CHECK (source_type IN (
        'document','document_voucher','case','intelligence','manual'
    )),
    source_id TEXT NOT NULL,
    source_ref TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL CHECK (char_length(btrim(title)) BETWEEN 2 AND 200),
    category TEXT NOT NULL CHECK (category IN (
        'incomplete','amount_mismatch','source_missing','approval_missing',
        'other','case_overdue','intelligence'
    )),
    severity TEXT NOT NULL CHECK (severity IN ('warning','blocking')),
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN (
        'open','acknowledged','in_progress','resolved'
    )),
    priority TEXT NOT NULL DEFAULT 'normal' CHECK (priority IN ('normal','high','urgent')),
    assignee_id TEXT REFERENCES accounting.users(id),
    due_at TEXT,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    resolved_at TEXT,
    resolved_by TEXT REFERENCES accounting.users(id),
    resolution_code TEXT CHECK (resolution_code IS NULL OR resolution_code IN (
        'fixed','false_positive','duplicate','accepted'
    )),
    resolution_note TEXT,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL REFERENCES accounting.users(id),
    updated_at TEXT NOT NULL,
    UNIQUE (firm_id, company_id, dedup_key),
    CHECK (status <> 'resolved' OR (
        resolved_at IS NOT NULL AND resolved_by IS NOT NULL
        AND resolution_code IS NOT NULL
        AND resolution_note IS NOT NULL AND char_length(btrim(resolution_note)) >= 2
    ))
);

CREATE INDEX IF NOT EXISTS idx_exception_pool_items_scope
    ON accounting.exception_pool_items (firm_id, company_id, status, due_at);
CREATE INDEX IF NOT EXISTS idx_exception_pool_items_assignee
    ON accounting.exception_pool_items (firm_id, company_id, assignee_id, status);

CREATE TABLE IF NOT EXISTS accounting.exception_pool_sources (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    item_id TEXT NOT NULL REFERENCES accounting.exception_pool_items(id),
    source_type TEXT NOT NULL CHECK (source_type IN (
        'document','document_voucher','case','intelligence','manual'
    )),
    source_id TEXT NOT NULL,
    source_ref TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '' CHECK (char_length(detail) <= 1000),
    linked_by TEXT NOT NULL REFERENCES accounting.users(id),
    linked_at TEXT NOT NULL,
    UNIQUE (firm_id, company_id, source_type, source_id)
);
CREATE INDEX IF NOT EXISTS idx_exception_pool_sources_item
    ON accounting.exception_pool_sources (item_id, linked_at, id);

CREATE TABLE IF NOT EXISTS accounting.exception_pool_events (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    item_id TEXT NOT NULL REFERENCES accounting.exception_pool_items(id),
    sequence INTEGER NOT NULL CHECK (sequence >= 1),
    action TEXT NOT NULL CHECK (action IN (
        'collected','merged','assigned','claimed','started','commented',
        'resolved','reopened'
    )),
    actor_id TEXT NOT NULL REFERENCES accounting.users(id),
    note TEXT NOT NULL DEFAULT '' CHECK (char_length(note) <= 1000),
    from_status TEXT,
    to_status TEXT,
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    UNIQUE (item_id, sequence)
);
CREATE INDEX IF NOT EXISTS idx_exception_pool_events_item
    ON accounting.exception_pool_events (item_id, sequence);

CREATE TABLE IF NOT EXISTS accounting.automation_metric_events (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT REFERENCES accounting.books(id),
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
    actor_id TEXT REFERENCES accounting.users(id),
    occurred_at TEXT NOT NULL,
    dedup_key TEXT NOT NULL UNIQUE,
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_automation_metric_events_scope
    ON accounting.automation_metric_events (firm_id, company_id, occurred_at);
CREATE INDEX IF NOT EXISTS idx_automation_metric_events_object
    ON accounting.automation_metric_events (object_type, object_id);

-- Row level security --------------------------------------------------------
ALTER TABLE accounting.exception_pool_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.exception_pool_items FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS exception_pool_items_tenant ON accounting.exception_pool_items;
CREATE POLICY exception_pool_items_tenant
    ON accounting.exception_pool_items
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.exception_pool_items
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.exception_pool_items TO accounting_app;

ALTER TABLE accounting.exception_pool_sources ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.exception_pool_sources FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS exception_pool_sources_tenant ON accounting.exception_pool_sources;
CREATE POLICY exception_pool_sources_tenant
    ON accounting.exception_pool_sources
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.exception_pool_sources
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.exception_pool_sources TO accounting_app;

ALTER TABLE accounting.exception_pool_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.exception_pool_events FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS exception_pool_events_tenant ON accounting.exception_pool_events;
CREATE POLICY exception_pool_events_tenant
    ON accounting.exception_pool_events
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.exception_pool_events
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.exception_pool_events TO accounting_app;

ALTER TABLE accounting.automation_metric_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.automation_metric_events FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS automation_metric_events_tenant ON accounting.automation_metric_events;
CREATE POLICY automation_metric_events_tenant
    ON accounting.automation_metric_events
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.automation_metric_events
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.automation_metric_events TO accounting_app;

-- Guard functions ------------------------------------------------------------
CREATE OR REPLACE FUNCTION accounting.exception_pool_items_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'exception pool items cannot be deleted'
            USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.book_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM accounting.books b
            WHERE b.id = NEW.book_id
              AND b.firm_id = NEW.firm_id
              AND b.company_id = NEW.company_id
        ) THEN
            RAISE EXCEPTION 'exception pool item book must belong to its company'
                USING ERRCODE='55000';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id <> OLD.id
        OR NEW.firm_id <> OLD.firm_id
        OR NEW.company_id <> OLD.company_id
        OR NEW.dedup_key <> OLD.dedup_key
        OR NEW.source_type <> OLD.source_type
        OR NEW.source_id <> OLD.source_id
        OR NEW.category <> OLD.category
        OR NEW.created_by <> OLD.created_by
        OR NEW.created_at <> OLD.created_at
    THEN
        RAISE EXCEPTION 'exception pool item identity is immutable'
            USING ERRCODE='55000';
    END IF;
    IF NEW.status = 'resolved' AND (
        NEW.resolved_at IS NULL
        OR NEW.resolved_by IS NULL
        OR NEW.resolution_code IS NULL
        OR NEW.resolution_note IS NULL
        OR char_length(btrim(NEW.resolution_note)) < 2
    ) THEN
        RAISE EXCEPTION 'exception pool item requires resolution code and note to resolve'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.exception_pool_items_guard() FROM PUBLIC;

DROP TRIGGER IF EXISTS exception_pool_items_guard_trg ON accounting.exception_pool_items;
CREATE TRIGGER exception_pool_items_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.exception_pool_items
    FOR EACH ROW EXECUTE FUNCTION accounting.exception_pool_items_guard();

CREATE OR REPLACE FUNCTION accounting.exception_pool_sources_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'exception pool sources are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.exception_pool_items i
        WHERE i.id = NEW.item_id
          AND i.firm_id = NEW.firm_id
          AND i.company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'exception pool source must reference an item in the same company'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.exception_pool_sources_guard() FROM PUBLIC;

DROP TRIGGER IF EXISTS exception_pool_sources_guard_trg ON accounting.exception_pool_sources;
CREATE TRIGGER exception_pool_sources_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.exception_pool_sources
    FOR EACH ROW EXECUTE FUNCTION accounting.exception_pool_sources_guard();

CREATE OR REPLACE FUNCTION accounting.exception_pool_events_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'exception pool events are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.exception_pool_items i
        WHERE i.id = NEW.item_id
          AND i.firm_id = NEW.firm_id
          AND i.company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'exception pool event must reference an item in the same company'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.exception_pool_events_guard() FROM PUBLIC;

DROP TRIGGER IF EXISTS exception_pool_events_guard_trg ON accounting.exception_pool_events;
CREATE TRIGGER exception_pool_events_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.exception_pool_events
    FOR EACH ROW EXECUTE FUNCTION accounting.exception_pool_events_guard();

CREATE OR REPLACE FUNCTION accounting.automation_metric_events_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'automation metric events are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NEW.book_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM accounting.books b
        WHERE b.id = NEW.book_id
          AND b.firm_id = NEW.firm_id
          AND b.company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'automation metric event book must belong to its company'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.automation_metric_events_guard() FROM PUBLIC;

DROP TRIGGER IF EXISTS automation_metric_events_guard_trg ON accounting.automation_metric_events;
CREATE TRIGGER automation_metric_events_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.automation_metric_events
    FOR EACH ROW EXECUTE FUNCTION accounting.automation_metric_events_guard();

-- Company write gate triggers ------------------------------------------------
DROP TRIGGER IF EXISTS exception_pool_items_company_write ON accounting.exception_pool_items;
CREATE TRIGGER exception_pool_items_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.exception_pool_items
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS exception_pool_sources_company_write ON accounting.exception_pool_sources;
CREATE TRIGGER exception_pool_sources_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.exception_pool_sources
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS exception_pool_events_company_write ON accounting.exception_pool_events;
CREATE TRIGGER exception_pool_events_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.exception_pool_events
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS automation_metric_events_company_write ON accounting.automation_metric_events;
CREATE TRIGGER automation_metric_events_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.automation_metric_events
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
