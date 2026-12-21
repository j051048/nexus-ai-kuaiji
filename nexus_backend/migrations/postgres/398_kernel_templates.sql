-- compatibility: incremental
ALTER TABLE accounting.kernel_runs ADD COLUMN template_pin TEXT;
ALTER TABLE accounting.kernel_runs ADD COLUMN notice_id TEXT;
ALTER TABLE accounting.kernel_runs ADD COLUMN notice_version TEXT;
CREATE TABLE accounting.kernel_templates(
 id TEXT PRIMARY KEY, firm_id TEXT NOT NULL,company_id TEXT NOT NULL,book_id TEXT NOT NULL,
 version INTEGER NOT NULL CHECK(version>0),prefer TEXT NOT NULL CHECK(prefer IN ('review.pending','voucher.status')),
 proposed_by TEXT NOT NULL REFERENCES accounting.users(id),origin TEXT NOT NULL REFERENCES accounting.kernel_runs(id),
 evaluation TEXT NOT NULL, created_ms BIGINT NOT NULL,expires_ms BIGINT NOT NULL CHECK(expires_ms>created_ms),
 previous_id TEXT REFERENCES accounting.kernel_templates(id),
 state TEXT NOT NULL CHECK(state IN ('pending','active','superseded','revoked')),
 approved_by TEXT REFERENCES accounting.users(id),revision INTEGER NOT NULL DEFAULT 1,
 UNIQUE(book_id,version),UNIQUE(origin,prefer),
 CHECK(state NOT IN ('active','superseded') OR (approved_by IS NOT NULL AND approved_by<>proposed_by)),
 FOREIGN KEY(book_id,firm_id,company_id) REFERENCES accounting.books(id,firm_id,company_id)
);
CREATE TABLE accounting.kernel_template_events(
 template_id TEXT NOT NULL REFERENCES accounting.kernel_templates(id),revision INTEGER NOT NULL,
 actor_id TEXT NOT NULL REFERENCES accounting.users(id),operation TEXT NOT NULL CHECK(operation IN ('propose','approve','revoke','replace','restore','rollback')),
 at_ms BIGINT NOT NULL,PRIMARY KEY(template_id,revision)
);
ALTER TABLE accounting.kernel_templates ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.kernel_templates FORCE ROW LEVEL SECURITY;
ALTER TABLE accounting.kernel_template_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.kernel_template_events FORCE ROW LEVEL SECURITY;
REVOKE ALL ON accounting.kernel_templates,accounting.kernel_template_events FROM PUBLIC,accounting_app,accounting_worker,accounting_projection,accounting_system;
GRANT SELECT,INSERT ON accounting.kernel_templates,accounting.kernel_template_events TO accounting_app;
GRANT UPDATE(state,approved_by,revision) ON accounting.kernel_templates TO accounting_app;
CREATE POLICY template_scope ON accounting.kernel_templates FOR SELECT TO accounting_app
 USING(firm_id=accounting.actor_firm() AND accounting.book_review_allowed(book_id));
CREATE POLICY template_insert ON accounting.kernel_templates FOR INSERT TO accounting_app
 WITH CHECK(firm_id=accounting.actor_firm() AND proposed_by=accounting.actor_user() AND state='pending' AND approved_by IS NULL
 AND accounting.book_review_allowed(book_id) AND EXISTS(SELECT 1 FROM accounting.kernel_runs r WHERE r.id=origin AND r.book_id=kernel_templates.book_id AND r.actor_id=proposed_by AND r.state='completed' AND r.goal='delivery_blocker'));
CREATE POLICY template_review ON accounting.kernel_templates FOR UPDATE TO accounting_app
 USING(firm_id=accounting.actor_firm() AND accounting.firm_manager(firm_id) AND accounting.book_review_allowed(book_id))
 WITH CHECK(firm_id=accounting.actor_firm() AND accounting.firm_manager(firm_id) AND accounting.book_review_allowed(book_id));
CREATE POLICY template_event_scope ON accounting.kernel_template_events FOR SELECT TO accounting_app
 USING(EXISTS(SELECT 1 FROM accounting.kernel_templates t WHERE t.id=template_id));
CREATE POLICY template_event_write ON accounting.kernel_template_events FOR INSERT TO accounting_app
 WITH CHECK(actor_id=accounting.actor_user() AND EXISTS(SELECT 1 FROM accounting.kernel_templates t WHERE t.id=template_id AND t.revision=kernel_template_events.revision AND ((operation='propose' AND t.proposed_by=accounting.actor_user()) OR accounting.firm_manager(t.firm_id))));
