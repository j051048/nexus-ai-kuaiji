-- compatibility: incremental
CREATE TABLE accounting.kernel_runs (
    id TEXT PRIMARY KEY, actor_id TEXT NOT NULL REFERENCES accounting.users(id),
    firm_id TEXT NOT NULL, company_id TEXT NOT NULL, book_id TEXT NOT NULL,
    period TEXT NOT NULL, scope_version TEXT NOT NULL, request_key TEXT NOT NULL,
    request_hash TEXT NOT NULL, goal TEXT NOT NULL CHECK(goal='delivery_blocker'),
    mode TEXT NOT NULL CHECK(mode IN ('rules','planner')), policy_version TEXT NOT NULL,
    parent_run_id TEXT REFERENCES accounting.kernel_runs(id),
    state TEXT NOT NULL CHECK(state IN ('queued','running','verifying','waiting_input','completed',
        'partial','needs_review','cancelled','taken_over','stale','revoked','failed','needs_reconciliation')),
    version INTEGER NOT NULL DEFAULT 1, generation INTEGER NOT NULL DEFAULT 0,
    lease_until BIGINT NOT NULL DEFAULT 0, heartbeat BIGINT NOT NULL DEFAULT 0,
    created_ms BIGINT NOT NULL, updated_ms BIGINT NOT NULL, active_ms BIGINT NOT NULL DEFAULT 0,
    input_id TEXT, result_json TEXT, reads INTEGER NOT NULL DEFAULT 0 CHECK(reads BETWEEN 0 AND 6),
    UNIQUE(actor_id,firm_id,company_id,book_id,request_key),
    FOREIGN KEY(book_id,firm_id,company_id) REFERENCES accounting.books(id,firm_id,company_id)
);
CREATE INDEX kernel_due ON accounting.kernel_runs(state,lease_until,company_id,updated_ms);
CREATE TABLE accounting.kernel_steps (
    run_id TEXT NOT NULL REFERENCES accounting.kernel_runs(id), seq INTEGER NOT NULL,
    generation INTEGER NOT NULL, tool TEXT NOT NULL, version INTEGER NOT NULL,
    duration_ms BIGINT NOT NULL, observation TEXT NOT NULL, PRIMARY KEY(run_id,seq)
);
CREATE TABLE accounting.kernel_events (
    run_id TEXT NOT NULL REFERENCES accounting.kernel_runs(id), seq INTEGER NOT NULL,
    state TEXT NOT NULL, code TEXT NOT NULL, at_ms BIGINT NOT NULL,
    command_key TEXT, command_hash TEXT, PRIMARY KEY(run_id,seq), UNIQUE(run_id,command_key)
);
CREATE TABLE accounting.kernel_evidence_refs (
    run_id TEXT NOT NULL, seq INTEGER NOT NULL, object_type TEXT NOT NULL,
    object_id TEXT NOT NULL, version TEXT NOT NULL, fields_json TEXT NOT NULL,
    PRIMARY KEY(run_id,seq,object_type,object_id),
    FOREIGN KEY(run_id,seq) REFERENCES accounting.kernel_steps(run_id,seq)
);
CREATE TABLE accounting.kernel_links (
    run_id TEXT NOT NULL REFERENCES accounting.kernel_runs(id), kind TEXT NOT NULL CHECK(kind='parent'),
    target_id TEXT NOT NULL REFERENCES accounting.kernel_runs(id), PRIMARY KEY(run_id,kind)
);
ALTER TABLE accounting.kernel_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.kernel_runs FORCE ROW LEVEL SECURITY;
REVOKE ALL ON accounting.kernel_runs FROM PUBLIC, accounting_app, accounting_system, accounting_worker, accounting_projection;
GRANT SELECT,INSERT ON accounting.kernel_runs TO accounting_app;
CREATE POLICY kernel_scope ON accounting.kernel_runs FOR ALL TO accounting_app
 USING (actor_id=accounting.actor_user() AND firm_id=accounting.actor_firm() AND accounting.book_review_allowed(book_id))
 WITH CHECK (actor_id=accounting.actor_user() AND firm_id=accounting.actor_firm() AND accounting.book_review_allowed(book_id) AND EXISTS(SELECT 1 FROM accounting.books b WHERE b.id=kernel_runs.book_id AND b.firm_id=kernel_runs.firm_id AND b.company_id=kernel_runs.company_id AND b.period=kernel_runs.period));

ALTER TABLE accounting.kernel_steps ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.kernel_steps FORCE ROW LEVEL SECURITY;
REVOKE ALL ON accounting.kernel_steps FROM PUBLIC, accounting_app, accounting_system, accounting_worker, accounting_projection;
GRANT SELECT,INSERT ON accounting.kernel_steps TO accounting_app;
CREATE POLICY kernel_scope ON accounting.kernel_steps FOR ALL TO accounting_app
 USING (EXISTS(SELECT 1 FROM accounting.kernel_runs r WHERE r.id=run_id))
 WITH CHECK (EXISTS(SELECT 1 FROM accounting.kernel_runs r WHERE r.id=run_id));

ALTER TABLE accounting.kernel_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.kernel_events FORCE ROW LEVEL SECURITY;
REVOKE ALL ON accounting.kernel_events FROM PUBLIC, accounting_app, accounting_system, accounting_worker, accounting_projection;
GRANT SELECT,INSERT ON accounting.kernel_events TO accounting_app;
CREATE POLICY kernel_scope ON accounting.kernel_events FOR ALL TO accounting_app
 USING (EXISTS(SELECT 1 FROM accounting.kernel_runs r WHERE r.id=run_id))
 WITH CHECK (EXISTS(SELECT 1 FROM accounting.kernel_runs r WHERE r.id=run_id));

ALTER TABLE accounting.kernel_evidence_refs ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.kernel_evidence_refs FORCE ROW LEVEL SECURITY;
REVOKE ALL ON accounting.kernel_evidence_refs FROM PUBLIC, accounting_app, accounting_system, accounting_worker, accounting_projection;
GRANT SELECT,INSERT ON accounting.kernel_evidence_refs TO accounting_app;
CREATE POLICY kernel_scope ON accounting.kernel_evidence_refs FOR ALL TO accounting_app
 USING (EXISTS(SELECT 1 FROM accounting.kernel_runs r WHERE r.id=run_id))
 WITH CHECK (EXISTS(SELECT 1 FROM accounting.kernel_runs r WHERE r.id=run_id));

ALTER TABLE accounting.kernel_links ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.kernel_links FORCE ROW LEVEL SECURITY;
REVOKE ALL ON accounting.kernel_links FROM PUBLIC, accounting_app, accounting_system, accounting_worker, accounting_projection;
GRANT SELECT,INSERT ON accounting.kernel_links TO accounting_app;
CREATE POLICY kernel_scope ON accounting.kernel_links FOR ALL TO accounting_app
 USING (EXISTS(SELECT 1 FROM accounting.kernel_runs r WHERE r.id=run_id))
 WITH CHECK (EXISTS(SELECT 1 FROM accounting.kernel_runs r WHERE r.id=run_id) AND EXISTS(SELECT 1 FROM accounting.kernel_runs p WHERE p.id=target_id));
GRANT UPDATE(state,version,lease_until,heartbeat,updated_ms,active_ms,input_id,result_json,reads)
 ON accounting.kernel_runs TO accounting_app;
-- The dispatcher sees lease metadata only. Actual reads run as the original reviewer.
GRANT SELECT(id,actor_id,firm_id,company_id,book_id,state,updated_ms,lease_until,generation,heartbeat,version),
 UPDATE(generation,lease_until,heartbeat,state,version,updated_ms) ON accounting.kernel_runs TO accounting_worker;
CREATE POLICY kernel_dispatch ON accounting.kernel_runs FOR SELECT TO accounting_worker USING(true);
CREATE POLICY kernel_lease ON accounting.kernel_runs FOR UPDATE TO accounting_worker
 USING(state IN ('queued','running','verifying','waiting_input'))
 WITH CHECK(state IN ('running','revoked','stale','failed'));
