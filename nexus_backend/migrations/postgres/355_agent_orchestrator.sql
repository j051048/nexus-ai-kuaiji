-- compatibility: incremental
-- F1/F2: agent orchestrator runs, tool steps, findings, write-action previews,
-- explicit human confirmations, receipts, reviews and audit events. The agent
-- only routes deterministic tool calls to existing engines and never calls a
-- model or auto-approves/auto-posts/auto-reconciles. Historical migrations stay
-- byte-for-byte untouched.
SET LOCAL search_path=accounting,pg_catalog;

-- Agent runs ------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS accounting.agent_runs (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    task_type TEXT NOT NULL CHECK (task_type IN (
        'document_classification','template_matching','bank_match',
        'expense_reconciliation','close_attribution','tax_policy_qa'
    )),
    idempotency_key TEXT CHECK (
        idempotency_key IS NULL OR char_length(btrim(idempotency_key)) BETWEEN 8 AND 120
    ),
    request_hash TEXT NOT NULL CHECK (char_length(request_hash) = 64),
    request_json TEXT NOT NULL CHECK (char_length(request_json) BETWEEN 2 AND 200000),
    status TEXT NOT NULL CHECK (status IN (
        'running','completed','degraded','failed','taken_over'
    )),
    level TEXT NOT NULL CHECK (level IN ('L2','L3')),
    summary_json TEXT NOT NULL DEFAULT '{}' CHECK (char_length(summary_json) <= 200000),
    result_json TEXT NOT NULL DEFAULT '' CHECK (char_length(result_json) <= 400000),
    degraded_reason TEXT NOT NULL DEFAULT '' CHECK (char_length(degraded_reason) <= 1000),
    taken_over_by TEXT REFERENCES accounting.users(id),
    taken_over_at TEXT,
    takeover_reason TEXT NOT NULL DEFAULT '' CHECK (char_length(takeover_reason) <= 500),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    finished_at TEXT,
    UNIQUE (firm_id, company_id, book_id, task_type, idempotency_key),
    CHECK (status = 'taken_over'
        OR (taken_over_by IS NULL AND taken_over_at IS NULL AND takeover_reason = '')),
    CHECK (status <> 'taken_over' OR (taken_over_by IS NOT NULL AND taken_over_at IS NOT NULL)),
    CHECK (status NOT IN ('completed','degraded','taken_over') OR finished_at IS NOT NULL),
    CHECK (status <> 'degraded' OR char_length(btrim(degraded_reason)) >= 2)
);
CREATE INDEX IF NOT EXISTS idx_agent_runs_scope
    ON accounting.agent_runs (firm_id, company_id, book_id, created_at, id);
CREATE INDEX IF NOT EXISTS idx_agent_runs_task
    ON accounting.agent_runs (firm_id, company_id, book_id, task_type, created_at);
CREATE INDEX IF NOT EXISTS idx_agent_runs_status
    ON accounting.agent_runs (firm_id, company_id, book_id, status);

-- Run steps (append-only) -----------------------------------------------------
CREATE TABLE IF NOT EXISTS accounting.agent_run_steps (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    run_id TEXT NOT NULL REFERENCES accounting.agent_runs(id),
    sequence INTEGER NOT NULL CHECK (sequence >= 1),
    tool_name TEXT NOT NULL CHECK (char_length(btrim(tool_name)) BETWEEN 2 AND 80),
    action TEXT NOT NULL CHECK (action IN ('route_tool','invoke_tool')),
    status TEXT NOT NULL CHECK (status IN ('ok','degraded')),
    detail_json TEXT NOT NULL DEFAULT '{}' CHECK (char_length(detail_json) <= 200000),
    created_at TEXT NOT NULL,
    UNIQUE (run_id, sequence)
);
CREATE INDEX IF NOT EXISTS idx_agent_run_steps_run
    ON accounting.agent_run_steps (run_id, sequence);

-- Findings --------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS accounting.agent_findings (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    task_type TEXT NOT NULL CHECK (task_type IN (
        'document_classification','template_matching','bank_match',
        'expense_reconciliation','close_attribution','tax_policy_qa'
    )),
    dedup_key TEXT NOT NULL CHECK (char_length(btrim(dedup_key)) BETWEEN 6 AND 240),
    status TEXT NOT NULL CHECK (status IN (
        'suggested','manual_review','confirmed','action_failed','rejected',
        'acknowledged','corrected'
    )),
    confidence DOUBLE PRECISION NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
    confidence_band TEXT NOT NULL CHECK (confidence_band IN ('high','low')),
    rule_id TEXT NOT NULL CHECK (char_length(btrim(rule_id)) BETWEEN 2 AND 80),
    title TEXT NOT NULL CHECK (char_length(btrim(title)) BETWEEN 2 AND 200),
    summary TEXT NOT NULL DEFAULT '' CHECK (char_length(summary) <= 2000),
    source_type TEXT NOT NULL CHECK (source_type IN (
        'automation','analytics_reimbursement','close_report','tax_policy','agent_degraded'
    )),
    source_ref TEXT NOT NULL DEFAULT '' CHECK (char_length(source_ref) <= 500),
    payload_json TEXT NOT NULL DEFAULT '{}' CHECK (char_length(payload_json) <= 200000),
    evidence_json TEXT NOT NULL DEFAULT '{}' CHECK (char_length(evidence_json) <= 200000),
    action_kind TEXT CHECK (action_kind IS NULL OR action_kind IN ('create_draft','accept_match')),
    requires_confirmation INTEGER NOT NULL DEFAULT 0 CHECK (requires_confirmation IN (0, 1)),
    automation_suggestion_id TEXT REFERENCES accounting.automation_suggestions(id),
    exception_item_id TEXT REFERENCES accounting.exception_pool_items(id),
    result_json TEXT NOT NULL DEFAULT '' CHECK (char_length(result_json) <= 200000),
    error TEXT NOT NULL DEFAULT '' CHECK (char_length(error) <= 1000),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    reviewed_by TEXT REFERENCES accounting.users(id),
    reviewed_at TEXT,
    review_decision TEXT CHECK (review_decision IS NULL OR review_decision IN (
        'acknowledged','rejected','corrected'
    )),
    review_note TEXT NOT NULL DEFAULT '' CHECK (char_length(review_note) <= 500),
    correction_json TEXT NOT NULL DEFAULT '' CHECK (char_length(correction_json) <= 20000),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL REFERENCES accounting.users(id),
    updated_at TEXT NOT NULL,
    UNIQUE (firm_id, company_id, dedup_key),
    CHECK (requires_confirmation = 0 OR action_kind IS NOT NULL),
    CHECK (
        (status IN ('acknowledged','rejected','corrected')
            AND reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL
            AND review_decision = status)
        OR (status NOT IN ('acknowledged','rejected','corrected')
            AND reviewed_by IS NULL AND reviewed_at IS NULL
            AND review_decision IS NULL AND review_note = '' AND correction_json = '')
    )
);
CREATE INDEX IF NOT EXISTS idx_agent_findings_scope
    ON accounting.agent_findings (firm_id, company_id, book_id, created_at, id);
CREATE INDEX IF NOT EXISTS idx_agent_findings_status
    ON accounting.agent_findings (firm_id, company_id, book_id, status, task_type);
CREATE INDEX IF NOT EXISTS idx_agent_findings_suggestion
    ON accounting.agent_findings (automation_suggestion_id);

-- Run-finding links (append-only) --------------------------------------------
CREATE TABLE IF NOT EXISTS accounting.agent_run_findings (
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    run_id TEXT NOT NULL REFERENCES accounting.agent_runs(id),
    finding_id TEXT NOT NULL REFERENCES accounting.agent_findings(id),
    created_at TEXT NOT NULL,
    PRIMARY KEY (run_id, finding_id)
);
CREATE INDEX IF NOT EXISTS idx_agent_run_findings_finding
    ON accounting.agent_run_findings (finding_id, created_at);

-- Write actions ---------------------------------------------------------------
CREATE TABLE IF NOT EXISTS accounting.agent_actions (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    finding_id TEXT NOT NULL REFERENCES accounting.agent_findings(id),
    task_type TEXT NOT NULL CHECK (task_type IN (
        'document_classification','template_matching','bank_match',
        'expense_reconciliation','close_attribution','tax_policy_qa'
    )),
    action_kind TEXT NOT NULL CHECK (action_kind IN ('create_draft','accept_match')),
    status TEXT NOT NULL CHECK (status IN (
        'prepared','confirming','confirmed','confirm_failed','expired'
    )),
    fingerprint TEXT NOT NULL CHECK (char_length(fingerprint) = 64),
    preview_json TEXT NOT NULL CHECK (char_length(preview_json) BETWEEN 2 AND 200000),
    expected_suggestion_version INTEGER NOT NULL CHECK (expected_suggestion_version >= 1),
    expected_finding_version INTEGER NOT NULL CHECK (expected_finding_version >= 1),
    expires_at TEXT NOT NULL,
    idempotency_key TEXT CHECK (
        idempotency_key IS NULL OR char_length(idempotency_key) BETWEEN 8 AND 120
    ),
    result_json TEXT NOT NULL DEFAULT '' CHECK (char_length(result_json) <= 200000),
    error TEXT NOT NULL DEFAULT '' CHECK (char_length(error) <= 1000),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    confirmed_by TEXT REFERENCES accounting.users(id),
    confirmed_at TEXT,
    CHECK (status IN ('prepared','expired') OR idempotency_key IS NOT NULL),
    CHECK (status <> 'confirmed' OR (
        confirmed_by IS NOT NULL AND confirmed_at IS NOT NULL
        AND char_length(result_json) > 0 AND error = ''
    )),
    CHECK (status <> 'confirm_failed' OR char_length(btrim(error)) >= 2),
    CHECK (status <> 'expired' OR char_length(btrim(error)) >= 2),
    CHECK ((status = 'confirmed' AND confirmed_by IS NOT NULL AND confirmed_at IS NOT NULL)
        OR (status <> 'confirmed' AND confirmed_by IS NULL AND confirmed_at IS NULL))
);
CREATE INDEX IF NOT EXISTS idx_agent_actions_finding
    ON accounting.agent_actions (firm_id, company_id, book_id, finding_id, status, created_at);

-- Confirmation receipts (append-only) ----------------------------------------
CREATE TABLE IF NOT EXISTS accounting.agent_action_receipts (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    action_id TEXT NOT NULL UNIQUE REFERENCES accounting.agent_actions(id),
    finding_id TEXT NOT NULL REFERENCES accounting.agent_findings(id),
    idempotency_key TEXT NOT NULL CHECK (char_length(idempotency_key) BETWEEN 8 AND 120),
    actor_id TEXT NOT NULL REFERENCES accounting.users(id),
    status TEXT NOT NULL CHECK (status IN ('succeeded','failed')),
    result_json TEXT NOT NULL DEFAULT '{}' CHECK (char_length(result_json) <= 200000),
    error TEXT NOT NULL DEFAULT '' CHECK (char_length(error) <= 1000),
    created_at TEXT NOT NULL,
    UNIQUE (firm_id, company_id, idempotency_key),
    CHECK (status <> 'failed' OR char_length(btrim(error)) >= 2),
    CHECK (status <> 'succeeded' OR char_length(result_json) > 0)
);
CREATE INDEX IF NOT EXISTS idx_agent_action_receipts_scope
    ON accounting.agent_action_receipts (firm_id, company_id, book_id, created_at);

-- Reviews (append-only) -------------------------------------------------------
CREATE TABLE IF NOT EXISTS accounting.agent_reviews (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    finding_id TEXT NOT NULL UNIQUE REFERENCES accounting.agent_findings(id),
    decision TEXT NOT NULL CHECK (decision IN ('acknowledged','rejected','corrected')),
    note TEXT NOT NULL DEFAULT '' CHECK (char_length(note) <= 500),
    correction_json TEXT NOT NULL DEFAULT '' CHECK (char_length(correction_json) <= 20000),
    reviewer_id TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    CHECK (decision NOT IN ('rejected','corrected') OR char_length(btrim(note)) >= 2)
);
CREATE INDEX IF NOT EXISTS idx_agent_reviews_scope
    ON accounting.agent_reviews (firm_id, company_id, book_id, created_at);

-- Audit events (append-only) --------------------------------------------------
CREATE TABLE IF NOT EXISTS accounting.agent_events (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    run_id TEXT REFERENCES accounting.agent_runs(id),
    finding_id TEXT REFERENCES accounting.agent_findings(id),
    action_id TEXT REFERENCES accounting.agent_actions(id),
    event_type TEXT NOT NULL CHECK (event_type IN (
        'run_planned','tool_invoked','tool_degraded','finding_created',
        'finding_reused','finding_escalated','action_previewed','action_confirming',
        'action_confirmed','action_failed','action_expired','review_recorded',
        'run_taken_over','run_completed'
    )),
    actor_id TEXT NOT NULL REFERENCES accounting.users(id),
    note TEXT NOT NULL DEFAULT '' CHECK (char_length(note) <= 500),
    payload_json TEXT NOT NULL DEFAULT '{}' CHECK (char_length(payload_json) <= 20000),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_events_run
    ON accounting.agent_events (run_id, created_at, id);
CREATE INDEX IF NOT EXISTS idx_agent_events_finding
    ON accounting.agent_events (finding_id, created_at, id);
CREATE INDEX IF NOT EXISTS idx_agent_events_scope
    ON accounting.agent_events (firm_id, company_id, book_id, created_at);

-- Row level security ----------------------------------------------------------
ALTER TABLE accounting.agent_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.agent_runs FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS agent_runs_tenant ON accounting.agent_runs;
CREATE POLICY agent_runs_tenant
    ON accounting.agent_runs
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.agent_runs
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.agent_runs TO accounting_app;

ALTER TABLE accounting.agent_run_steps ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.agent_run_steps FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS agent_run_steps_tenant ON accounting.agent_run_steps;
CREATE POLICY agent_run_steps_tenant
    ON accounting.agent_run_steps
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.agent_run_steps
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.agent_run_steps TO accounting_app;

ALTER TABLE accounting.agent_findings ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.agent_findings FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS agent_findings_tenant ON accounting.agent_findings;
CREATE POLICY agent_findings_tenant
    ON accounting.agent_findings
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.agent_findings
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.agent_findings TO accounting_app;

ALTER TABLE accounting.agent_run_findings ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.agent_run_findings FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS agent_run_findings_tenant ON accounting.agent_run_findings;
CREATE POLICY agent_run_findings_tenant
    ON accounting.agent_run_findings
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.agent_run_findings
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.agent_run_findings TO accounting_app;

ALTER TABLE accounting.agent_actions ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.agent_actions FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS agent_actions_tenant ON accounting.agent_actions;
CREATE POLICY agent_actions_tenant
    ON accounting.agent_actions
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.agent_actions
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.agent_actions TO accounting_app;

ALTER TABLE accounting.agent_action_receipts ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.agent_action_receipts FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS agent_action_receipts_tenant ON accounting.agent_action_receipts;
CREATE POLICY agent_action_receipts_tenant
    ON accounting.agent_action_receipts
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.agent_action_receipts
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.agent_action_receipts TO accounting_app;

ALTER TABLE accounting.agent_reviews ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.agent_reviews FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS agent_reviews_tenant ON accounting.agent_reviews;
CREATE POLICY agent_reviews_tenant
    ON accounting.agent_reviews
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.agent_reviews
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.agent_reviews TO accounting_app;

ALTER TABLE accounting.agent_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.agent_events FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS agent_events_tenant ON accounting.agent_events;
CREATE POLICY agent_events_tenant
    ON accounting.agent_events
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.agent_events
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.agent_events TO accounting_app;

-- Guard functions -------------------------------------------------------------
CREATE OR REPLACE FUNCTION accounting.agent_runs_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'agent runs cannot be deleted'
            USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NOT EXISTS (
            SELECT 1 FROM accounting.books b
            WHERE b.id = NEW.book_id
              AND b.firm_id = NEW.firm_id
              AND b.company_id = NEW.company_id
        ) THEN
            RAISE EXCEPTION 'agent run book must belong to its company'
                USING ERRCODE='55000';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id <> OLD.id
        OR NEW.firm_id <> OLD.firm_id
        OR NEW.company_id <> OLD.company_id
        OR NEW.book_id <> OLD.book_id
        OR NEW.task_type <> OLD.task_type
        OR NEW.level <> OLD.level
        OR NEW.request_hash <> OLD.request_hash
        OR NEW.request_json <> OLD.request_json
        OR NEW.created_by <> OLD.created_by
        OR NEW.created_at <> OLD.created_at
        OR NEW.idempotency_key IS DISTINCT FROM OLD.idempotency_key
    THEN
        RAISE EXCEPTION 'agent run identity is immutable'
            USING ERRCODE='55000';
    END IF;
    IF NEW.status <> OLD.status AND NOT (
        (OLD.status = 'running' AND NEW.status IN ('completed','degraded','failed'))
        OR (OLD.status IN ('running','completed','degraded','failed') AND NEW.status = 'taken_over')
    ) THEN
        RAISE EXCEPTION 'agent run status transition is not allowed'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.agent_runs_guard() FROM PUBLIC;

DROP TRIGGER IF EXISTS agent_runs_guard_trg ON accounting.agent_runs;
CREATE TRIGGER agent_runs_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.agent_runs
    FOR EACH ROW EXECUTE FUNCTION accounting.agent_runs_guard();

CREATE OR REPLACE FUNCTION accounting.agent_run_steps_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'agent run steps are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.agent_runs r
        WHERE r.id = NEW.run_id
          AND r.firm_id = NEW.firm_id
          AND r.company_id = NEW.company_id
          AND r.book_id = NEW.book_id
    ) THEN
        RAISE EXCEPTION 'agent step must reference a run in the same company'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.agent_run_steps_guard() FROM PUBLIC;

DROP TRIGGER IF EXISTS agent_run_steps_guard_trg ON accounting.agent_run_steps;
CREATE TRIGGER agent_run_steps_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.agent_run_steps
    FOR EACH ROW EXECUTE FUNCTION accounting.agent_run_steps_guard();

CREATE OR REPLACE FUNCTION accounting.agent_findings_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'agent findings cannot be deleted'
            USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NOT EXISTS (
            SELECT 1 FROM accounting.books b
            WHERE b.id = NEW.book_id
              AND b.firm_id = NEW.firm_id
              AND b.company_id = NEW.company_id
        ) THEN
            RAISE EXCEPTION 'agent finding must reference a book in the same company'
                USING ERRCODE='55000';
        END IF;
        IF NEW.automation_suggestion_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM accounting.automation_suggestions s
            WHERE s.id = NEW.automation_suggestion_id
              AND s.firm_id = NEW.firm_id
              AND s.company_id = NEW.company_id
        ) THEN
            RAISE EXCEPTION 'agent finding must reference a suggestion in the same company'
                USING ERRCODE='55000';
        END IF;
        IF NEW.exception_item_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM accounting.exception_pool_items i
            WHERE i.id = NEW.exception_item_id
              AND i.firm_id = NEW.firm_id
              AND i.company_id = NEW.company_id
        ) THEN
            RAISE EXCEPTION 'agent finding must reference an exception item in the same company'
                USING ERRCODE='55000';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id <> OLD.id
        OR NEW.firm_id <> OLD.firm_id
        OR NEW.company_id <> OLD.company_id
        OR NEW.book_id <> OLD.book_id
        OR NEW.task_type <> OLD.task_type
        OR NEW.dedup_key <> OLD.dedup_key
        OR NEW.confidence <> OLD.confidence
        OR NEW.confidence_band <> OLD.confidence_band
        OR NEW.rule_id <> OLD.rule_id
        OR NEW.title <> OLD.title
        OR NEW.summary <> OLD.summary
        OR NEW.source_type <> OLD.source_type
        OR NEW.source_ref <> OLD.source_ref
        OR NEW.payload_json <> OLD.payload_json
        OR NEW.evidence_json <> OLD.evidence_json
        OR NEW.action_kind IS DISTINCT FROM OLD.action_kind
        OR NEW.requires_confirmation <> OLD.requires_confirmation
        OR NEW.automation_suggestion_id IS DISTINCT FROM OLD.automation_suggestion_id
        OR NEW.created_by <> OLD.created_by
        OR NEW.created_at <> OLD.created_at
        OR (NEW.exception_item_id IS DISTINCT FROM OLD.exception_item_id
            AND OLD.exception_item_id IS NOT NULL)
    THEN
        RAISE EXCEPTION 'agent finding identity and evidence are immutable'
            USING ERRCODE='55000';
    END IF;
    IF NEW.status <> OLD.status AND NOT (
        (OLD.status = 'suggested' AND NEW.status IN (
            'confirmed','action_failed','rejected','acknowledged','corrected'
        ))
        OR (OLD.status = 'manual_review' AND NEW.status IN ('rejected','acknowledged','corrected'))
    ) THEN
        RAISE EXCEPTION 'agent finding status transition is not allowed'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.agent_findings_guard() FROM PUBLIC;

DROP TRIGGER IF EXISTS agent_findings_guard_trg ON accounting.agent_findings;
CREATE TRIGGER agent_findings_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.agent_findings
    FOR EACH ROW EXECUTE FUNCTION accounting.agent_findings_guard();

CREATE OR REPLACE FUNCTION accounting.agent_run_findings_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'agent run finding links are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.agent_runs r
        WHERE r.id = NEW.run_id
          AND r.firm_id = NEW.firm_id
          AND r.company_id = NEW.company_id
          AND r.book_id = NEW.book_id
    ) OR NOT EXISTS (
        SELECT 1 FROM accounting.agent_findings f
        WHERE f.id = NEW.finding_id
          AND f.firm_id = NEW.firm_id
          AND f.company_id = NEW.company_id
          AND f.book_id = NEW.book_id
    ) THEN
        RAISE EXCEPTION 'agent run finding link must reference records in the same company'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.agent_run_findings_guard() FROM PUBLIC;

DROP TRIGGER IF EXISTS agent_run_findings_guard_trg ON accounting.agent_run_findings;
CREATE TRIGGER agent_run_findings_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.agent_run_findings
    FOR EACH ROW EXECUTE FUNCTION accounting.agent_run_findings_guard();

CREATE OR REPLACE FUNCTION accounting.agent_actions_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'agent actions cannot be deleted'
            USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NOT EXISTS (
            SELECT 1 FROM accounting.agent_findings f
            WHERE f.id = NEW.finding_id
              AND f.firm_id = NEW.firm_id
              AND f.company_id = NEW.company_id
              AND f.book_id = NEW.book_id
              AND f.task_type = NEW.task_type
        ) THEN
            RAISE EXCEPTION 'agent action must reference a finding in the same company'
                USING ERRCODE='55000';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id <> OLD.id
        OR NEW.firm_id <> OLD.firm_id
        OR NEW.company_id <> OLD.company_id
        OR NEW.book_id <> OLD.book_id
        OR NEW.finding_id <> OLD.finding_id
        OR NEW.task_type <> OLD.task_type
        OR NEW.action_kind <> OLD.action_kind
        OR NEW.fingerprint <> OLD.fingerprint
        OR NEW.preview_json <> OLD.preview_json
        OR NEW.expected_suggestion_version <> OLD.expected_suggestion_version
        OR NEW.expected_finding_version <> OLD.expected_finding_version
        OR NEW.expires_at <> OLD.expires_at
        OR NEW.created_by <> OLD.created_by
        OR NEW.created_at <> OLD.created_at
    THEN
        RAISE EXCEPTION 'agent action identity and preview are immutable'
            USING ERRCODE='55000';
    END IF;
    IF NEW.status <> OLD.status AND NOT (
        (OLD.status = 'prepared' AND NEW.status IN ('confirming','confirm_failed','confirmed','expired'))
        OR (OLD.status = 'confirming' AND NEW.status IN ('confirmed','confirm_failed','expired'))
    ) THEN
        RAISE EXCEPTION 'agent action status transition is not allowed'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.agent_actions_guard() FROM PUBLIC;

DROP TRIGGER IF EXISTS agent_actions_guard_trg ON accounting.agent_actions;
CREATE TRIGGER agent_actions_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.agent_actions
    FOR EACH ROW EXECUTE FUNCTION accounting.agent_actions_guard();

CREATE OR REPLACE FUNCTION accounting.agent_action_receipts_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'agent action receipts are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.agent_actions a
        WHERE a.id = NEW.action_id
          AND a.firm_id = NEW.firm_id
          AND a.company_id = NEW.company_id
          AND a.book_id = NEW.book_id
          AND a.finding_id = NEW.finding_id
    ) THEN
        RAISE EXCEPTION 'agent receipt must reference an action in the same company'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.agent_action_receipts_guard() FROM PUBLIC;

DROP TRIGGER IF EXISTS agent_action_receipts_guard_trg ON accounting.agent_action_receipts;
CREATE TRIGGER agent_action_receipts_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.agent_action_receipts
    FOR EACH ROW EXECUTE FUNCTION accounting.agent_action_receipts_guard();

CREATE OR REPLACE FUNCTION accounting.agent_reviews_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'agent reviews are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.agent_findings f
        WHERE f.id = NEW.finding_id
          AND f.firm_id = NEW.firm_id
          AND f.company_id = NEW.company_id
          AND f.book_id = NEW.book_id
    ) THEN
        RAISE EXCEPTION 'agent review must reference a finding in the same company'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.agent_reviews_guard() FROM PUBLIC;

DROP TRIGGER IF EXISTS agent_reviews_guard_trg ON accounting.agent_reviews;
CREATE TRIGGER agent_reviews_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.agent_reviews
    FOR EACH ROW EXECUTE FUNCTION accounting.agent_reviews_guard();

CREATE OR REPLACE FUNCTION accounting.agent_events_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'agent events are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.books b
        WHERE b.id = NEW.book_id
          AND b.firm_id = NEW.firm_id
          AND b.company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'agent event must reference a book in the same company'
            USING ERRCODE='55000';
    END IF;
    IF NEW.run_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM accounting.agent_runs r
        WHERE r.id = NEW.run_id
          AND r.firm_id = NEW.firm_id
          AND r.company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'agent event must reference a run in the same company'
            USING ERRCODE='55000';
    END IF;
    IF NEW.finding_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM accounting.agent_findings f
        WHERE f.id = NEW.finding_id
          AND f.firm_id = NEW.firm_id
          AND f.company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'agent event must reference a finding in the same company'
            USING ERRCODE='55000';
    END IF;
    IF NEW.action_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM accounting.agent_actions a
        WHERE a.id = NEW.action_id
          AND a.firm_id = NEW.firm_id
          AND a.company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'agent event must reference an action in the same company'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.agent_events_guard() FROM PUBLIC;

DROP TRIGGER IF EXISTS agent_events_guard_trg ON accounting.agent_events;
CREATE TRIGGER agent_events_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.agent_events
    FOR EACH ROW EXECUTE FUNCTION accounting.agent_events_guard();

-- Company write gate triggers -------------------------------------------------
DROP TRIGGER IF EXISTS agent_runs_company_write ON accounting.agent_runs;
CREATE TRIGGER agent_runs_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.agent_runs
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS agent_run_steps_company_write ON accounting.agent_run_steps;
CREATE TRIGGER agent_run_steps_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.agent_run_steps
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS agent_findings_company_write ON accounting.agent_findings;
CREATE TRIGGER agent_findings_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.agent_findings
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS agent_run_findings_company_write ON accounting.agent_run_findings;
CREATE TRIGGER agent_run_findings_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.agent_run_findings
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS agent_actions_company_write ON accounting.agent_actions;
CREATE TRIGGER agent_actions_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.agent_actions
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS agent_action_receipts_company_write ON accounting.agent_action_receipts;
CREATE TRIGGER agent_action_receipts_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.agent_action_receipts
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS agent_reviews_company_write ON accounting.agent_reviews;
CREATE TRIGGER agent_reviews_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.agent_reviews
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS agent_events_company_write ON accounting.agent_events;
CREATE TRIGGER agent_events_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.agent_events
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
