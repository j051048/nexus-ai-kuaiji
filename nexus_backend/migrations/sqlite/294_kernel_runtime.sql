-- compatibility: incremental
CREATE TABLE kernel_runs (
    id TEXT PRIMARY KEY, actor_id TEXT NOT NULL REFERENCES users(id),
    firm_id TEXT NOT NULL, company_id TEXT NOT NULL, book_id TEXT NOT NULL,
    period TEXT NOT NULL, scope_version TEXT NOT NULL, request_key TEXT NOT NULL,
    request_hash TEXT NOT NULL, goal TEXT NOT NULL CHECK(goal='delivery_blocker'),
    mode TEXT NOT NULL CHECK(mode IN ('rules','planner')), policy_version TEXT NOT NULL,
    parent_run_id TEXT REFERENCES kernel_runs(id),
    state TEXT NOT NULL CHECK(state IN ('queued','running','verifying','waiting_input','completed',
        'partial','needs_review','cancelled','taken_over','stale','revoked','failed','needs_reconciliation')),
    version INTEGER NOT NULL DEFAULT 1, generation INTEGER NOT NULL DEFAULT 0,
    lease_until BIGINT NOT NULL DEFAULT 0, heartbeat BIGINT NOT NULL DEFAULT 0,
    created_ms BIGINT NOT NULL, updated_ms BIGINT NOT NULL, active_ms BIGINT NOT NULL DEFAULT 0,
    input_id TEXT, result_json TEXT, reads INTEGER NOT NULL DEFAULT 0 CHECK(reads BETWEEN 0 AND 6),
    UNIQUE(actor_id,firm_id,company_id,book_id,request_key),
    FOREIGN KEY(book_id,firm_id,company_id) REFERENCES books(id,firm_id,company_id)
);
CREATE INDEX kernel_due ON kernel_runs(state,lease_until,company_id,updated_ms);
CREATE TABLE kernel_steps (
    run_id TEXT NOT NULL REFERENCES kernel_runs(id), seq INTEGER NOT NULL,
    generation INTEGER NOT NULL, tool TEXT NOT NULL, version INTEGER NOT NULL,
    duration_ms BIGINT NOT NULL, observation TEXT NOT NULL, PRIMARY KEY(run_id,seq)
);
CREATE TABLE kernel_events (
    run_id TEXT NOT NULL REFERENCES kernel_runs(id), seq INTEGER NOT NULL,
    state TEXT NOT NULL, code TEXT NOT NULL, at_ms BIGINT NOT NULL,
    command_key TEXT, command_hash TEXT, PRIMARY KEY(run_id,seq), UNIQUE(run_id,command_key)
);
CREATE TABLE kernel_evidence_refs (
    run_id TEXT NOT NULL, seq INTEGER NOT NULL, object_type TEXT NOT NULL,
    object_id TEXT NOT NULL, version TEXT NOT NULL, fields_json TEXT NOT NULL,
    PRIMARY KEY(run_id,seq,object_type,object_id),
    FOREIGN KEY(run_id,seq) REFERENCES kernel_steps(run_id,seq)
);
CREATE TABLE kernel_links (
    run_id TEXT NOT NULL REFERENCES kernel_runs(id), kind TEXT NOT NULL CHECK(kind='parent'),
    target_id TEXT NOT NULL REFERENCES kernel_runs(id), PRIMARY KEY(run_id,kind)
);
