-- compatibility: incremental
CREATE TABLE kernel_runs_v2 (
    id TEXT PRIMARY KEY, actor_id TEXT NOT NULL REFERENCES users(id),
    firm_id TEXT NOT NULL, company_id TEXT NOT NULL, book_id TEXT NOT NULL,
    period TEXT NOT NULL, scope_version TEXT NOT NULL, request_key TEXT NOT NULL,
    request_hash TEXT NOT NULL, goal TEXT NOT NULL CHECK(goal IN ('delivery_blocker','settlement','tplus_receipt','tplus_report')),
    mode TEXT NOT NULL CHECK(mode IN ('rules','planner')), policy_version TEXT NOT NULL,
    parent_run_id TEXT REFERENCES kernel_runs(id),
    state TEXT NOT NULL CHECK(state IN ('queued','running','verifying','waiting_input','completed',
        'partial','needs_review','cancelled','taken_over','stale','revoked','failed','needs_reconciliation')),
    version INTEGER NOT NULL DEFAULT 1, generation INTEGER NOT NULL DEFAULT 0,
    lease_until BIGINT NOT NULL DEFAULT 0, heartbeat BIGINT NOT NULL DEFAULT 0,
    created_ms BIGINT NOT NULL, updated_ms BIGINT NOT NULL, active_ms BIGINT NOT NULL DEFAULT 0,
    input_id TEXT, result_json TEXT, reads INTEGER NOT NULL DEFAULT 0 CHECK(reads BETWEEN 0 AND 6),
    selectors TEXT NOT NULL DEFAULT '{}',
    UNIQUE(actor_id,firm_id,company_id,book_id,request_key),
    FOREIGN KEY(book_id,firm_id,company_id) REFERENCES books(id,firm_id,company_id)
);
INSERT INTO kernel_runs_v2 SELECT r.*, '{}' FROM kernel_runs r;
DROP TABLE kernel_runs;
ALTER TABLE kernel_runs_v2 RENAME TO kernel_runs;
CREATE UNIQUE INDEX kernel_run_scope ON kernel_runs(id,firm_id,company_id,actor_id);
CREATE INDEX kernel_due ON kernel_runs(state,lease_until,company_id,updated_ms);
