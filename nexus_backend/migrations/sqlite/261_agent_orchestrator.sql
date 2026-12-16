-- compatibility: incremental
-- F1/F2: agent orchestrator runs, tool steps, findings, run-finding links,
-- write-action previews, explicit human confirmations, receipts, reviews and
-- audit events. The agent never computes amounts, taxes or balances, never
-- calls a model and never auto-approves, auto-posts or auto-reconciles: every
-- write action requires a human preview + explicit confirmation and produces a
-- receipt. Historical migrations stay byte-for-byte untouched.
CREATE TABLE IF NOT EXISTS agent_runs (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    task_type TEXT NOT NULL CHECK (task_type IN (
        'document_classification','template_matching','bank_match',
        'expense_reconciliation','close_attribution','tax_policy_qa'
    )),
    idempotency_key TEXT,
    request_hash TEXT NOT NULL CHECK (length(request_hash) = 64),
    request_json TEXT NOT NULL CHECK (length(request_json) BETWEEN 2 AND 200000),
    status TEXT NOT NULL CHECK (status IN (
        'running','completed','degraded','failed','taken_over'
    )),
    level TEXT NOT NULL CHECK (level IN ('L2','L3')),
    summary_json TEXT NOT NULL DEFAULT '{}' CHECK (length(summary_json) <= 200000),
    result_json TEXT NOT NULL DEFAULT '' CHECK (length(result_json) <= 400000),
    degraded_reason TEXT NOT NULL DEFAULT '' CHECK (length(degraded_reason) <= 1000),
    taken_over_by TEXT REFERENCES users(id),
    taken_over_at TEXT,
    takeover_reason TEXT NOT NULL DEFAULT '' CHECK (length(takeover_reason) <= 500),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    finished_at TEXT,
    UNIQUE (firm_id, company_id, book_id, task_type, idempotency_key),
    CHECK (status = 'taken_over' OR (taken_over_by IS NULL AND taken_over_at IS NULL AND takeover_reason = '')),
    CHECK (status <> 'taken_over' OR (taken_over_by IS NOT NULL AND taken_over_at IS NOT NULL)),
    CHECK (status NOT IN ('completed','degraded','taken_over') OR finished_at IS NOT NULL),
    CHECK (status <> 'degraded' OR length(trim(degraded_reason)) >= 2)
);
CREATE INDEX IF NOT EXISTS idx_agent_runs_scope
    ON agent_runs (firm_id, company_id, book_id, created_at, id);
CREATE INDEX IF NOT EXISTS idx_agent_runs_task
    ON agent_runs (firm_id, company_id, book_id, task_type, created_at);
CREATE INDEX IF NOT EXISTS idx_agent_runs_status
    ON agent_runs (firm_id, company_id, book_id, status);

CREATE TABLE IF NOT EXISTS agent_run_steps (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    run_id TEXT NOT NULL REFERENCES agent_runs(id),
    sequence INTEGER NOT NULL CHECK (sequence >= 1),
    tool_name TEXT NOT NULL CHECK (length(trim(tool_name)) BETWEEN 2 AND 80),
    action TEXT NOT NULL CHECK (action IN ('route_tool','invoke_tool')),
    status TEXT NOT NULL CHECK (status IN ('ok','degraded')),
    detail_json TEXT NOT NULL DEFAULT '{}' CHECK (length(detail_json) <= 200000),
    created_at TEXT NOT NULL,
    UNIQUE (run_id, sequence)
);
CREATE INDEX IF NOT EXISTS idx_agent_run_steps_run ON agent_run_steps (run_id, sequence);

CREATE TABLE IF NOT EXISTS agent_findings (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    task_type TEXT NOT NULL CHECK (task_type IN (
        'document_classification','template_matching','bank_match',
        'expense_reconciliation','close_attribution','tax_policy_qa'
    )),
    dedup_key TEXT NOT NULL CHECK (length(trim(dedup_key)) BETWEEN 6 AND 240),
    status TEXT NOT NULL CHECK (status IN (
        'suggested','manual_review','confirmed','action_failed','rejected',
        'acknowledged','corrected'
    )),
    confidence REAL NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
    confidence_band TEXT NOT NULL CHECK (confidence_band IN ('high','low')),
    rule_id TEXT NOT NULL CHECK (length(trim(rule_id)) BETWEEN 2 AND 80),
    title TEXT NOT NULL CHECK (length(trim(title)) BETWEEN 2 AND 200),
    summary TEXT NOT NULL DEFAULT '' CHECK (length(summary) <= 2000),
    source_type TEXT NOT NULL CHECK (source_type IN (
        'automation','analytics_reimbursement','close_report','tax_policy','agent_degraded'
    )),
    source_ref TEXT NOT NULL DEFAULT '' CHECK (length(source_ref) <= 500),
    payload_json TEXT NOT NULL DEFAULT '{}' CHECK (length(payload_json) <= 200000),
    evidence_json TEXT NOT NULL DEFAULT '{}' CHECK (length(evidence_json) <= 200000),
    action_kind TEXT CHECK (action_kind IS NULL OR action_kind IN ('create_draft','accept_match')),
    requires_confirmation INTEGER NOT NULL DEFAULT 0 CHECK (requires_confirmation IN (0, 1)),
    automation_suggestion_id TEXT REFERENCES automation_suggestions(id),
    exception_item_id TEXT REFERENCES exception_pool_items(id),
    result_json TEXT NOT NULL DEFAULT '' CHECK (length(result_json) <= 200000),
    error TEXT NOT NULL DEFAULT '' CHECK (length(error) <= 1000),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    reviewed_by TEXT REFERENCES users(id),
    reviewed_at TEXT,
    review_decision TEXT CHECK (review_decision IS NULL OR review_decision IN (
        'acknowledged','rejected','corrected'
    )),
    review_note TEXT NOT NULL DEFAULT '' CHECK (length(review_note) <= 500),
    correction_json TEXT NOT NULL DEFAULT '' CHECK (length(correction_json) <= 20000),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL REFERENCES users(id),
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
    ),
    CHECK (review_decision IS NULL OR review_decision IN ('acknowledged','rejected','corrected'))
);
CREATE INDEX IF NOT EXISTS idx_agent_findings_scope
    ON agent_findings (firm_id, company_id, book_id, created_at, id);
CREATE INDEX IF NOT EXISTS idx_agent_findings_status
    ON agent_findings (firm_id, company_id, book_id, status, task_type);
CREATE INDEX IF NOT EXISTS idx_agent_findings_suggestion
    ON agent_findings (automation_suggestion_id);

CREATE TABLE IF NOT EXISTS agent_run_findings (
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    run_id TEXT NOT NULL REFERENCES agent_runs(id),
    finding_id TEXT NOT NULL REFERENCES agent_findings(id),
    created_at TEXT NOT NULL,
    PRIMARY KEY (run_id, finding_id)
);
CREATE INDEX IF NOT EXISTS idx_agent_run_findings_finding
    ON agent_run_findings (finding_id, created_at);

CREATE TABLE IF NOT EXISTS agent_actions (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    finding_id TEXT NOT NULL REFERENCES agent_findings(id),
    task_type TEXT NOT NULL CHECK (task_type IN (
        'document_classification','template_matching','bank_match',
        'expense_reconciliation','close_attribution','tax_policy_qa'
    )),
    action_kind TEXT NOT NULL CHECK (action_kind IN ('create_draft','accept_match')),
    status TEXT NOT NULL CHECK (status IN (
        'prepared','confirming','confirmed','confirm_failed','expired'
    )),
    fingerprint TEXT NOT NULL CHECK (length(fingerprint) = 64),
    preview_json TEXT NOT NULL CHECK (length(preview_json) BETWEEN 2 AND 200000),
    expected_suggestion_version INTEGER NOT NULL CHECK (expected_suggestion_version >= 1),
    expected_finding_version INTEGER NOT NULL CHECK (expected_finding_version >= 1),
    expires_at TEXT NOT NULL,
    idempotency_key TEXT CHECK (idempotency_key IS NULL OR length(idempotency_key) BETWEEN 8 AND 120),
    result_json TEXT NOT NULL DEFAULT '' CHECK (length(result_json) <= 200000),
    error TEXT NOT NULL DEFAULT '' CHECK (length(error) <= 1000),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    confirmed_by TEXT REFERENCES users(id),
    confirmed_at TEXT,
    CHECK (status IN ('prepared','expired') OR idempotency_key IS NOT NULL),
    CHECK (status <> 'confirmed' OR (
        confirmed_by IS NOT NULL AND confirmed_at IS NOT NULL AND length(result_json) > 0 AND error = ''
    )),
    CHECK (status <> 'confirm_failed' OR length(trim(error)) >= 2),
    CHECK (status <> 'expired' OR length(trim(error)) >= 2),
    CHECK ((status = 'confirmed' AND confirmed_by IS NOT NULL AND confirmed_at IS NOT NULL)
        OR (status <> 'confirmed' AND confirmed_by IS NULL AND confirmed_at IS NULL))
);
CREATE INDEX IF NOT EXISTS idx_agent_actions_finding
    ON agent_actions (firm_id, company_id, book_id, finding_id, status, created_at);

CREATE TABLE IF NOT EXISTS agent_action_receipts (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    action_id TEXT NOT NULL REFERENCES agent_actions(id),
    finding_id TEXT NOT NULL REFERENCES agent_findings(id),
    idempotency_key TEXT NOT NULL CHECK (length(idempotency_key) BETWEEN 8 AND 120),
    actor_id TEXT NOT NULL REFERENCES users(id),
    status TEXT NOT NULL CHECK (status IN ('succeeded','failed')),
    result_json TEXT NOT NULL DEFAULT '{}' CHECK (length(result_json) <= 200000),
    error TEXT NOT NULL DEFAULT '' CHECK (length(error) <= 1000),
    created_at TEXT NOT NULL,
    UNIQUE (action_id),
    UNIQUE (firm_id, company_id, idempotency_key),
    CHECK (status <> 'failed' OR length(trim(error)) >= 2),
    CHECK (status <> 'succeeded' OR length(result_json) > 0)
);
CREATE INDEX IF NOT EXISTS idx_agent_action_receipts_scope
    ON agent_action_receipts (firm_id, company_id, book_id, created_at);

CREATE TABLE IF NOT EXISTS agent_reviews (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    finding_id TEXT NOT NULL UNIQUE REFERENCES agent_findings(id),
    decision TEXT NOT NULL CHECK (decision IN ('acknowledged','rejected','corrected')),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 500),
    correction_json TEXT NOT NULL DEFAULT '' CHECK (length(correction_json) <= 20000),
    reviewer_id TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    CHECK (decision NOT IN ('rejected','corrected') OR length(trim(note)) >= 2)
);
CREATE INDEX IF NOT EXISTS idx_agent_reviews_scope
    ON agent_reviews (firm_id, company_id, book_id, created_at);

CREATE TABLE IF NOT EXISTS agent_events (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    run_id TEXT REFERENCES agent_runs(id),
    finding_id TEXT REFERENCES agent_findings(id),
    action_id TEXT REFERENCES agent_actions(id),
    event_type TEXT NOT NULL CHECK (event_type IN (
        'run_planned','tool_invoked','tool_degraded','finding_created',
        'finding_reused','finding_escalated','action_previewed','action_confirming',
        'action_confirmed','action_failed','action_expired','review_recorded',
        'run_taken_over','run_completed'
    )),
    actor_id TEXT NOT NULL REFERENCES users(id),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 500),
    payload_json TEXT NOT NULL DEFAULT '{}' CHECK (length(payload_json) <= 20000),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_events_run ON agent_events (run_id, created_at, id);
CREATE INDEX IF NOT EXISTS idx_agent_events_finding ON agent_events (finding_id, created_at, id);
CREATE INDEX IF NOT EXISTS idx_agent_events_scope
    ON agent_events (firm_id, company_id, book_id, created_at);

-- Runs guards ----------------------------------------------------------------
CREATE TRIGGER IF NOT EXISTS agent_runs_insert_guard
BEFORE INSERT ON agent_runs
WHEN NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id
      AND b.firm_id = NEW.firm_id
      AND b.company_id = NEW.company_id
)
BEGIN
    SELECT RAISE(ABORT, 'agent run book must belong to its company');
END;

CREATE TRIGGER IF NOT EXISTS agent_runs_identity_guard
BEFORE UPDATE ON agent_runs
WHEN NEW.id <> OLD.id
    OR NEW.firm_id <> OLD.firm_id
    OR NEW.company_id <> OLD.company_id
    OR NEW.book_id <> OLD.book_id
    OR NEW.task_type <> OLD.task_type
    OR NEW.level <> OLD.level
    OR NEW.request_hash <> OLD.request_hash
    OR NEW.request_json <> OLD.request_json
    OR NEW.created_by <> OLD.created_by
    OR NEW.created_at <> OLD.created_at
    OR (NEW.idempotency_key IS NOT OLD.idempotency_key)
BEGIN
    SELECT RAISE(ABORT, 'agent run identity is immutable');
END;

CREATE TRIGGER IF NOT EXISTS agent_runs_outcome_guard
BEFORE UPDATE ON agent_runs
WHEN NEW.status <> OLD.status AND NOT (
    (OLD.status = 'running' AND NEW.status IN ('completed','degraded','failed'))
    OR (OLD.status IN ('running','completed','degraded','failed') AND NEW.status = 'taken_over')
)
BEGIN
    SELECT RAISE(ABORT, 'agent run status transition is not allowed');
END;

CREATE TRIGGER IF NOT EXISTS agent_runs_no_delete
BEFORE DELETE ON agent_runs
BEGIN
    SELECT RAISE(ABORT, 'agent runs cannot be deleted');
END;

-- Run steps (append-only) ----------------------------------------------------
CREATE TRIGGER IF NOT EXISTS agent_run_steps_insert_guard
BEFORE INSERT ON agent_run_steps
WHEN NOT EXISTS (
    SELECT 1 FROM agent_runs r
    WHERE r.id = NEW.run_id
      AND r.firm_id = NEW.firm_id
      AND r.company_id = NEW.company_id
      AND r.book_id = NEW.book_id
)
BEGIN
    SELECT RAISE(ABORT, 'agent step must reference a run in the same company');
END;

CREATE TRIGGER IF NOT EXISTS agent_run_steps_no_update
BEFORE UPDATE ON agent_run_steps
BEGIN
    SELECT RAISE(ABORT, 'agent run steps are append-only');
END;

CREATE TRIGGER IF NOT EXISTS agent_run_steps_no_delete
BEFORE DELETE ON agent_run_steps
BEGIN
    SELECT RAISE(ABORT, 'agent run steps are append-only');
END;

-- Findings guards ------------------------------------------------------------
CREATE TRIGGER IF NOT EXISTS agent_findings_insert_guard
BEFORE INSERT ON agent_findings
WHEN NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id
      AND b.firm_id = NEW.firm_id
      AND b.company_id = NEW.company_id
)
OR (NEW.automation_suggestion_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM automation_suggestions s
    WHERE s.id = NEW.automation_suggestion_id
      AND s.firm_id = NEW.firm_id
      AND s.company_id = NEW.company_id
))
OR (NEW.exception_item_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM exception_pool_items i
    WHERE i.id = NEW.exception_item_id
      AND i.firm_id = NEW.firm_id
      AND i.company_id = NEW.company_id
))
BEGIN
    SELECT RAISE(ABORT, 'agent finding must reference records in the same company');
END;

CREATE TRIGGER IF NOT EXISTS agent_findings_identity_guard
BEFORE UPDATE ON agent_findings
WHEN NEW.id <> OLD.id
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
    OR (NEW.action_kind IS NOT OLD.action_kind)
    OR NEW.requires_confirmation <> OLD.requires_confirmation
    OR (NEW.automation_suggestion_id IS NOT OLD.automation_suggestion_id)
    OR NEW.created_by <> OLD.created_by
    OR NEW.created_at <> OLD.created_at
    OR (NEW.exception_item_id IS NOT OLD.exception_item_id AND OLD.exception_item_id IS NOT NULL)
BEGIN
    SELECT RAISE(ABORT, 'agent finding identity and evidence are immutable');
END;

CREATE TRIGGER IF NOT EXISTS agent_findings_outcome_guard
BEFORE UPDATE ON agent_findings
WHEN NEW.status <> OLD.status AND NOT (
    (OLD.status = 'suggested' AND NEW.status IN (
        'confirmed','action_failed','rejected','acknowledged','corrected'
    ))
    OR (OLD.status = 'manual_review' AND NEW.status IN ('rejected','acknowledged','corrected'))
)
BEGIN
    SELECT RAISE(ABORT, 'agent finding status transition is not allowed');
END;

CREATE TRIGGER IF NOT EXISTS agent_findings_no_delete
BEFORE DELETE ON agent_findings
BEGIN
    SELECT RAISE(ABORT, 'agent findings cannot be deleted');
END;

-- Run-finding link (append-only) ---------------------------------------------
CREATE TRIGGER IF NOT EXISTS agent_run_findings_insert_guard
BEFORE INSERT ON agent_run_findings
WHEN NOT EXISTS (
    SELECT 1 FROM agent_runs r
    WHERE r.id = NEW.run_id
      AND r.firm_id = NEW.firm_id
      AND r.company_id = NEW.company_id
      AND r.book_id = NEW.book_id
)
OR NOT EXISTS (
    SELECT 1 FROM agent_findings f
    WHERE f.id = NEW.finding_id
      AND f.firm_id = NEW.firm_id
      AND f.company_id = NEW.company_id
      AND f.book_id = NEW.book_id
)
BEGIN
    SELECT RAISE(ABORT, 'agent run finding link must reference records in the same company');
END;

CREATE TRIGGER IF NOT EXISTS agent_run_findings_no_update
BEFORE UPDATE ON agent_run_findings
BEGIN
    SELECT RAISE(ABORT, 'agent run finding links are append-only');
END;

CREATE TRIGGER IF NOT EXISTS agent_run_findings_no_delete
BEFORE DELETE ON agent_run_findings
BEGIN
    SELECT RAISE(ABORT, 'agent run finding links are append-only');
END;

-- Action guards --------------------------------------------------------------
CREATE TRIGGER IF NOT EXISTS agent_actions_insert_guard
BEFORE INSERT ON agent_actions
WHEN NOT EXISTS (
    SELECT 1 FROM agent_findings f
    WHERE f.id = NEW.finding_id
      AND f.firm_id = NEW.firm_id
      AND f.company_id = NEW.company_id
      AND f.book_id = NEW.book_id
      AND f.task_type = NEW.task_type
)
BEGIN
    SELECT RAISE(ABORT, 'agent action must reference a finding in the same company');
END;

CREATE TRIGGER IF NOT EXISTS agent_actions_identity_guard
BEFORE UPDATE ON agent_actions
WHEN NEW.id <> OLD.id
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
BEGIN
    SELECT RAISE(ABORT, 'agent action identity and preview are immutable');
END;

CREATE TRIGGER IF NOT EXISTS agent_actions_outcome_guard
BEFORE UPDATE ON agent_actions
WHEN NEW.status <> OLD.status AND NOT (
    (OLD.status = 'prepared' AND NEW.status IN ('confirming','confirm_failed','confirmed','expired'))
    OR (OLD.status = 'confirming' AND NEW.status IN ('confirmed','confirm_failed','expired'))
)
BEGIN
    SELECT RAISE(ABORT, 'agent action status transition is not allowed');
END;

CREATE TRIGGER IF NOT EXISTS agent_actions_no_delete
BEFORE DELETE ON agent_actions
BEGIN
    SELECT RAISE(ABORT, 'agent actions cannot be deleted');
END;

-- Receipts (append-only) -----------------------------------------------------
CREATE TRIGGER IF NOT EXISTS agent_action_receipts_insert_guard
BEFORE INSERT ON agent_action_receipts
WHEN NOT EXISTS (
    SELECT 1 FROM agent_actions a
    WHERE a.id = NEW.action_id
      AND a.firm_id = NEW.firm_id
      AND a.company_id = NEW.company_id
      AND a.book_id = NEW.book_id
      AND a.finding_id = NEW.finding_id
)
BEGIN
    SELECT RAISE(ABORT, 'agent receipt must reference an action in the same company');
END;

CREATE TRIGGER IF NOT EXISTS agent_action_receipts_no_update
BEFORE UPDATE ON agent_action_receipts
BEGIN
    SELECT RAISE(ABORT, 'agent action receipts are append-only');
END;

CREATE TRIGGER IF NOT EXISTS agent_action_receipts_no_delete
BEFORE DELETE ON agent_action_receipts
BEGIN
    SELECT RAISE(ABORT, 'agent action receipts are append-only');
END;

-- Reviews (append-only) ------------------------------------------------------
CREATE TRIGGER IF NOT EXISTS agent_reviews_insert_guard
BEFORE INSERT ON agent_reviews
WHEN NOT EXISTS (
    SELECT 1 FROM agent_findings f
    WHERE f.id = NEW.finding_id
      AND f.firm_id = NEW.firm_id
      AND f.company_id = NEW.company_id
      AND f.book_id = NEW.book_id
)
BEGIN
    SELECT RAISE(ABORT, 'agent review must reference a finding in the same company');
END;

CREATE TRIGGER IF NOT EXISTS agent_reviews_no_update
BEFORE UPDATE ON agent_reviews
BEGIN
    SELECT RAISE(ABORT, 'agent reviews are append-only');
END;

CREATE TRIGGER IF NOT EXISTS agent_reviews_no_delete
BEFORE DELETE ON agent_reviews
BEGIN
    SELECT RAISE(ABORT, 'agent reviews are append-only');
END;

-- Events (append-only) -------------------------------------------------------
CREATE TRIGGER IF NOT EXISTS agent_events_insert_guard
BEFORE INSERT ON agent_events
WHEN NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id
      AND b.firm_id = NEW.firm_id
      AND b.company_id = NEW.company_id
)
OR (NEW.run_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM agent_runs r
    WHERE r.id = NEW.run_id
      AND r.firm_id = NEW.firm_id
      AND r.company_id = NEW.company_id
))
OR (NEW.finding_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM agent_findings f
    WHERE f.id = NEW.finding_id
      AND f.firm_id = NEW.firm_id
      AND f.company_id = NEW.company_id
))
OR (NEW.action_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM agent_actions a
    WHERE a.id = NEW.action_id
      AND a.firm_id = NEW.firm_id
      AND a.company_id = NEW.company_id
))
BEGIN
    SELECT RAISE(ABORT, 'agent event must reference records in the same company');
END;

CREATE TRIGGER IF NOT EXISTS agent_events_no_update
BEFORE UPDATE ON agent_events
BEGIN
    SELECT RAISE(ABORT, 'agent events are append-only');
END;

CREATE TRIGGER IF NOT EXISTS agent_events_no_delete
BEFORE DELETE ON agent_events
BEGIN
    SELECT RAISE(ABORT, 'agent events are append-only');
END;
