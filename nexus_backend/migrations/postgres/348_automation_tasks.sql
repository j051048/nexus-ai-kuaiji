-- compatibility: incremental
-- P2 C7/C8: L2 automation task runs, suggestions, confirm attempts, audit
-- events and per-book L2/L3 settings for document classification / accrual
-- template matching, exact bank receipt matching suggestions and invoice to
-- voucher suggestions. Also widens the exception pool source_type CHECK to
-- accept 'automation' (low-confidence suggestions escalate to the pool).
-- Historical migrations 344/345 stay byte-for-byte untouched.
SET LOCAL search_path=accounting,pg_catalog;

-- Widen exception pool source types ------------------------------------------
ALTER TABLE accounting.exception_pool_items
    DROP CONSTRAINT IF EXISTS exception_pool_items_source_type_check;
ALTER TABLE accounting.exception_pool_items
    ADD CONSTRAINT exception_pool_items_source_type_check CHECK (source_type IN (
        'document','document_voucher','case','intelligence','manual','automation'
    ));
ALTER TABLE accounting.exception_pool_sources
    DROP CONSTRAINT IF EXISTS exception_pool_sources_source_type_check;
ALTER TABLE accounting.exception_pool_sources
    ADD CONSTRAINT exception_pool_sources_source_type_check CHECK (source_type IN (
        'document','document_voucher','case','intelligence','manual','automation'
    ));

-- Automation settings ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS accounting.automation_settings (
    book_id TEXT PRIMARY KEY REFERENCES accounting.books(id),
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    l3_enabled INTEGER NOT NULL DEFAULT 0 CHECK (l3_enabled IN (0, 1)),
    l3_whitelist_json TEXT NOT NULL DEFAULT '[]' CHECK (char_length(l3_whitelist_json) <= 2000),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    updated_by TEXT NOT NULL REFERENCES accounting.users(id),
    updated_at TEXT NOT NULL,
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL
);

-- Automation runs -------------------------------------------------------------
CREATE TABLE IF NOT EXISTS accounting.automation_runs (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    task_type TEXT NOT NULL CHECK (task_type IN (
        'document_classification','bank_match','invoice_voucher'
    )),
    idempotency_key TEXT CHECK (
        idempotency_key IS NULL OR char_length(btrim(idempotency_key)) BETWEEN 1 AND 120
    ),
    request_hash TEXT NOT NULL CHECK (char_length(request_hash) = 64),
    request_json TEXT NOT NULL DEFAULT '{}' CHECK (char_length(request_json) <= 200000),
    result_json TEXT NOT NULL DEFAULT '{}' CHECK (char_length(result_json) <= 400000),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    UNIQUE (firm_id, company_id, book_id, task_type, idempotency_key)
);
CREATE INDEX IF NOT EXISTS idx_automation_runs_book
    ON accounting.automation_runs (firm_id, company_id, book_id, created_at);

-- Automation suggestions ------------------------------------------------------
CREATE TABLE IF NOT EXISTS accounting.automation_suggestions (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    run_id TEXT NOT NULL REFERENCES accounting.automation_runs(id),
    task_type TEXT NOT NULL CHECK (task_type IN (
        'document_classification','bank_match','invoice_voucher'
    )),
    status TEXT NOT NULL CHECK (status IN (
        'suggested','manual_review','confirmed','confirm_failed','rejected'
    )),
    dedup_key TEXT NOT NULL CHECK (char_length(btrim(dedup_key)) BETWEEN 2 AND 200),
    rule_id TEXT NOT NULL CHECK (char_length(btrim(rule_id)) BETWEEN 1 AND 80),
    level TEXT NOT NULL DEFAULT 'L2' CHECK (level IN ('L2','L3')),
    confidence DOUBLE PRECISION NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
    confidence_band TEXT NOT NULL CHECK (confidence_band IN ('high','low')),
    title TEXT NOT NULL CHECK (char_length(btrim(title)) BETWEEN 2 AND 200),
    source_ref TEXT NOT NULL DEFAULT '' CHECK (char_length(source_ref) <= 200),
    payload_json TEXT NOT NULL DEFAULT '{}' CHECK (char_length(payload_json) <= 200000),
    evidence_json TEXT NOT NULL DEFAULT '{}' CHECK (char_length(evidence_json) <= 100000),
    exception_item_id TEXT REFERENCES accounting.exception_pool_items(id),
    confirmed_by TEXT REFERENCES accounting.users(id),
    confirmed_at TEXT,
    result_json TEXT NOT NULL DEFAULT '' CHECK (char_length(result_json) <= 200000),
    last_error TEXT NOT NULL DEFAULT '' CHECK (char_length(last_error) <= 1000),
    rejected_by TEXT REFERENCES accounting.users(id),
    rejected_at TEXT,
    rejection_reason TEXT NOT NULL DEFAULT '' CHECK (char_length(rejection_reason) <= 500),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL REFERENCES accounting.users(id),
    updated_at TEXT NOT NULL,
    UNIQUE (firm_id, company_id, dedup_key),
    CHECK (status <> 'confirmed' OR (
        confirmed_by IS NOT NULL AND confirmed_at IS NOT NULL AND char_length(result_json) > 0
    )),
    CHECK (status <> 'confirm_failed' OR (
        confirmed_by IS NOT NULL AND confirmed_at IS NOT NULL
        AND char_length(btrim(last_error)) >= 2 AND char_length(result_json) = 0
    )),
    CHECK (status <> 'rejected' OR (
        rejected_by IS NOT NULL AND rejected_at IS NOT NULL
        AND char_length(btrim(rejection_reason)) >= 2
    ))
);
CREATE INDEX IF NOT EXISTS idx_automation_suggestions_book
    ON accounting.automation_suggestions (firm_id, company_id, book_id, task_type, status, created_at);

-- Automation confirm attempts -------------------------------------------------
CREATE TABLE IF NOT EXISTS accounting.automation_confirm_attempts (
    id TEXT PRIMARY KEY,
    suggestion_id TEXT NOT NULL UNIQUE REFERENCES accounting.automation_suggestions(id),
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    task_type TEXT NOT NULL CHECK (task_type IN (
        'document_classification','bank_match','invoice_voucher'
    )),
    status TEXT NOT NULL CHECK (status IN ('started','succeeded','failed')),
    actor_id TEXT NOT NULL REFERENCES accounting.users(id),
    started_at TEXT NOT NULL,
    finished_at TEXT,
    result_json TEXT NOT NULL DEFAULT '' CHECK (char_length(result_json) <= 200000),
    error TEXT NOT NULL DEFAULT '' CHECK (char_length(error) <= 1000),
    request_version INTEGER NOT NULL CHECK (request_version >= 1),
    CHECK (status = 'started' OR finished_at IS NOT NULL),
    CHECK (status <> 'succeeded' OR (char_length(result_json) > 0 AND char_length(error) = 0)),
    CHECK (status <> 'failed' OR (char_length(btrim(error)) >= 2 AND char_length(result_json) = 0))
);

-- Automation events (append-only) ---------------------------------------------
CREATE TABLE IF NOT EXISTS accounting.automation_events (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    suggestion_id TEXT REFERENCES accounting.automation_suggestions(id),
    run_id TEXT REFERENCES accounting.automation_runs(id),
    action TEXT NOT NULL CHECK (action IN (
        'task_run','settings_updated','suggestion_created','suggestion_reused',
        'manual_escalated','exception_linked','confirm_attempt','confirm_succeeded',
        'confirm_failed','suggestion_rejected','l3_auto_draft'
    )),
    actor_id TEXT NOT NULL REFERENCES accounting.users(id),
    note TEXT NOT NULL DEFAULT '' CHECK (char_length(note) <= 500),
    payload_json TEXT NOT NULL DEFAULT '{}' CHECK (char_length(payload_json) <= 20000),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_automation_events_suggestion
    ON accounting.automation_events (suggestion_id, created_at, id);
CREATE INDEX IF NOT EXISTS idx_automation_events_book
    ON accounting.automation_events (firm_id, company_id, book_id, created_at);

-- Row level security ----------------------------------------------------------
ALTER TABLE accounting.automation_settings ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.automation_settings FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS automation_settings_tenant ON accounting.automation_settings;
CREATE POLICY automation_settings_tenant
    ON accounting.automation_settings
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.automation_settings
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.automation_settings TO accounting_app;

ALTER TABLE accounting.automation_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.automation_runs FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS automation_runs_tenant ON accounting.automation_runs;
CREATE POLICY automation_runs_tenant
    ON accounting.automation_runs
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.automation_runs
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.automation_runs TO accounting_app;

ALTER TABLE accounting.automation_suggestions ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.automation_suggestions FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS automation_suggestions_tenant ON accounting.automation_suggestions;
CREATE POLICY automation_suggestions_tenant
    ON accounting.automation_suggestions
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.automation_suggestions
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.automation_suggestions TO accounting_app;

ALTER TABLE accounting.automation_confirm_attempts ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.automation_confirm_attempts FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS automation_confirm_attempts_tenant ON accounting.automation_confirm_attempts;
CREATE POLICY automation_confirm_attempts_tenant
    ON accounting.automation_confirm_attempts
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.automation_confirm_attempts
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.automation_confirm_attempts TO accounting_app;

ALTER TABLE accounting.automation_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.automation_events FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS automation_events_tenant ON accounting.automation_events;
CREATE POLICY automation_events_tenant
    ON accounting.automation_events
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.automation_events
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.automation_events TO accounting_app;

-- Guard functions -------------------------------------------------------------
CREATE OR REPLACE FUNCTION accounting.automation_settings_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'automation settings cannot be deleted'
            USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NOT EXISTS (
            SELECT 1 FROM accounting.books b
            WHERE b.id = NEW.book_id
              AND b.firm_id = NEW.firm_id
              AND b.company_id = NEW.company_id
        ) THEN
            RAISE EXCEPTION 'automation settings book must belong to its company'
                USING ERRCODE='55000';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.book_id <> OLD.book_id
        OR NEW.firm_id <> OLD.firm_id
        OR NEW.company_id <> OLD.company_id
        OR NEW.created_by <> OLD.created_by
        OR NEW.created_at <> OLD.created_at
    THEN
        RAISE EXCEPTION 'automation settings identity is immutable'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.automation_settings_guard() FROM PUBLIC;

DROP TRIGGER IF EXISTS automation_settings_guard_trg ON accounting.automation_settings;
CREATE TRIGGER automation_settings_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.automation_settings
    FOR EACH ROW EXECUTE FUNCTION accounting.automation_settings_guard();

CREATE OR REPLACE FUNCTION accounting.automation_runs_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'automation runs cannot be deleted'
            USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NOT EXISTS (
            SELECT 1 FROM accounting.books b
            WHERE b.id = NEW.book_id
              AND b.firm_id = NEW.firm_id
              AND b.company_id = NEW.company_id
        ) THEN
            RAISE EXCEPTION 'automation run book must belong to its company'
                USING ERRCODE='55000';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id <> OLD.id
        OR NEW.firm_id <> OLD.firm_id
        OR NEW.company_id <> OLD.company_id
        OR NEW.book_id <> OLD.book_id
        OR NEW.task_type <> OLD.task_type
        OR NEW.idempotency_key IS DISTINCT FROM OLD.idempotency_key
        OR NEW.request_hash <> OLD.request_hash
        OR NEW.request_json <> OLD.request_json
        OR NEW.created_by <> OLD.created_by
        OR NEW.created_at <> OLD.created_at
    THEN
        RAISE EXCEPTION 'automation run identity is immutable'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.automation_runs_guard() FROM PUBLIC;

DROP TRIGGER IF EXISTS automation_runs_guard_trg ON accounting.automation_runs;
CREATE TRIGGER automation_runs_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.automation_runs
    FOR EACH ROW EXECUTE FUNCTION accounting.automation_runs_guard();

CREATE OR REPLACE FUNCTION accounting.automation_suggestions_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'automation suggestions cannot be deleted'
            USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NOT EXISTS (
            SELECT 1 FROM accounting.automation_runs r
            WHERE r.id = NEW.run_id
              AND r.firm_id = NEW.firm_id
              AND r.company_id = NEW.company_id
              AND r.book_id = NEW.book_id
        ) THEN
            RAISE EXCEPTION 'automation suggestion must reference a run in the same company'
                USING ERRCODE='55000';
        END IF;
        IF NEW.exception_item_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM accounting.exception_pool_items i
            WHERE i.id = NEW.exception_item_id
              AND i.firm_id = NEW.firm_id
              AND i.company_id = NEW.company_id
        ) THEN
            RAISE EXCEPTION 'automation suggestion must reference an exception item in the same company'
                USING ERRCODE='55000';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id <> OLD.id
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
        OR (NEW.exception_item_id IS DISTINCT FROM OLD.exception_item_id
            AND OLD.exception_item_id IS NOT NULL)
    THEN
        RAISE EXCEPTION 'automation suggestion identity and evidence are immutable'
            USING ERRCODE='55000';
    END IF;
    IF NEW.status <> OLD.status AND NOT (
        (OLD.status = 'suggested' AND NEW.status IN ('confirmed','confirm_failed','rejected'))
        OR (OLD.status = 'manual_review' AND NEW.status = 'rejected')
    ) THEN
        RAISE EXCEPTION 'automation suggestion outcome transition is not allowed'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.automation_suggestions_guard() FROM PUBLIC;

DROP TRIGGER IF EXISTS automation_suggestions_guard_trg ON accounting.automation_suggestions;
CREATE TRIGGER automation_suggestions_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.automation_suggestions
    FOR EACH ROW EXECUTE FUNCTION accounting.automation_suggestions_guard();

CREATE OR REPLACE FUNCTION accounting.automation_confirm_attempts_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'automation confirm attempts cannot be deleted'
            USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NOT EXISTS (
            SELECT 1 FROM accounting.automation_suggestions s
            WHERE s.id = NEW.suggestion_id
              AND s.firm_id = NEW.firm_id
              AND s.company_id = NEW.company_id
              AND s.book_id = NEW.book_id
              AND s.task_type = NEW.task_type
        ) THEN
            RAISE EXCEPTION 'automation confirm attempt must reference a suggestion in the same company'
                USING ERRCODE='55000';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id <> OLD.id
        OR NEW.suggestion_id <> OLD.suggestion_id
        OR NEW.firm_id <> OLD.firm_id
        OR NEW.company_id <> OLD.company_id
        OR NEW.book_id <> OLD.book_id
        OR NEW.task_type <> OLD.task_type
        OR NEW.actor_id <> OLD.actor_id
        OR NEW.started_at <> OLD.started_at
        OR NEW.request_version <> OLD.request_version
    THEN
        RAISE EXCEPTION 'automation confirm attempt identity is immutable'
            USING ERRCODE='55000';
    END IF;
    IF OLD.status <> 'started' OR NEW.status NOT IN ('succeeded','failed') THEN
        RAISE EXCEPTION 'automation confirm attempt can only finish once from started'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.automation_confirm_attempts_guard() FROM PUBLIC;

DROP TRIGGER IF EXISTS automation_confirm_attempts_guard_trg ON accounting.automation_confirm_attempts;
CREATE TRIGGER automation_confirm_attempts_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.automation_confirm_attempts
    FOR EACH ROW EXECUTE FUNCTION accounting.automation_confirm_attempts_guard();

CREATE OR REPLACE FUNCTION accounting.automation_events_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'automation events are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.books b
        WHERE b.id = NEW.book_id
          AND b.firm_id = NEW.firm_id
          AND b.company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'automation event must reference a book in the same company'
            USING ERRCODE='55000';
    END IF;
    IF NEW.suggestion_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM accounting.automation_suggestions s
        WHERE s.id = NEW.suggestion_id
          AND s.firm_id = NEW.firm_id
          AND s.company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'automation event must reference a suggestion in the same company'
            USING ERRCODE='55000';
    END IF;
    IF NEW.run_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM accounting.automation_runs r
        WHERE r.id = NEW.run_id
          AND r.firm_id = NEW.firm_id
          AND r.company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'automation event must reference a run in the same company'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.automation_events_guard() FROM PUBLIC;

DROP TRIGGER IF EXISTS automation_events_guard_trg ON accounting.automation_events;
CREATE TRIGGER automation_events_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.automation_events
    FOR EACH ROW EXECUTE FUNCTION accounting.automation_events_guard();

-- Company write gate triggers -------------------------------------------------
DROP TRIGGER IF EXISTS automation_settings_company_write ON accounting.automation_settings;
CREATE TRIGGER automation_settings_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.automation_settings
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS automation_runs_company_write ON accounting.automation_runs;
CREATE TRIGGER automation_runs_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.automation_runs
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS automation_suggestions_company_write ON accounting.automation_suggestions;
CREATE TRIGGER automation_suggestions_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.automation_suggestions
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS automation_confirm_attempts_company_write ON accounting.automation_confirm_attempts;
CREATE TRIGGER automation_confirm_attempts_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.automation_confirm_attempts
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS automation_events_company_write ON accounting.automation_events;
CREATE TRIGGER automation_events_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.automation_events
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
