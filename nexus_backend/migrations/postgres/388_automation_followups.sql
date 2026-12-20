-- compatibility: incremental
-- Transactional follow-up to a local import or an approved automatic draft.
CREATE TABLE accounting.automation_followups (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    period TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('invoice','bank_import','bank_intake','auto_draft')),
    source_id TEXT NOT NULL CHECK(length(source_id)>0),
    source_version TEXT NOT NULL CHECK(length(source_version) BETWEEN 1 AND 200),
    rule_version TEXT NOT NULL,
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    state TEXT NOT NULL DEFAULT 'queued' CHECK(state IN ('queued','done','attention')),
    summary_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(firm_id,company_id,book_id,kind,source_id,source_version,rule_version)
);
CREATE INDEX automation_followups_wait ON accounting.automation_followups(created_at,id) WHERE state='queued';
CREATE INDEX automation_followups_book ON accounting.automation_followups(book_id,created_at,id);
ALTER TABLE accounting.automation_followups ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.automation_followups FORCE ROW LEVEL SECURITY;
REVOKE ALL ON accounting.automation_followups FROM PUBLIC,accounting_system,accounting_app,accounting_worker,accounting_projection;
GRANT SELECT, INSERT ON accounting.automation_followups TO accounting_app;
GRANT UPDATE(state,summary_json,updated_at) ON accounting.automation_followups TO accounting_app;
CREATE POLICY followup_visible ON accounting.automation_followups FOR SELECT TO accounting_app
 USING (firm_id=accounting.actor_firm() AND accounting.book_allowed(book_id));
CREATE POLICY followup_create ON accounting.automation_followups FOR INSERT TO accounting_app
 WITH CHECK (firm_id=accounting.actor_firm() AND created_by=accounting.actor_user()
 AND state='queued' AND summary_json='{}' AND accounting.book_allowed(book_id,true)
 AND EXISTS(SELECT 1 FROM accounting.books b WHERE b.id=automation_followups.book_id
 AND b.firm_id=automation_followups.firm_id AND b.company_id=automation_followups.company_id
 AND b.period=automation_followups.period));
CREATE POLICY followup_complete ON accounting.automation_followups FOR UPDATE TO accounting_app
 USING (firm_id=accounting.actor_firm() AND state='queued' AND created_by=accounting.actor_user()
 AND accounting.book_allowed(book_id,true))
 WITH CHECK (state IN ('done','attention') AND created_by=accounting.actor_user());
-- Scheduler can see routing metadata only. A revoked initiator may no longer
-- be able to record a stop; the dispatcher can only move queued to attention.
GRANT SELECT(id,firm_id,company_id,created_by,state,created_at), UPDATE(state,updated_at)
 ON accounting.automation_followups TO accounting_worker;
CREATE POLICY followup_dispatch ON accounting.automation_followups FOR SELECT TO accounting_worker
 USING (state IN ('queued','attention'));
CREATE POLICY followup_stop ON accounting.automation_followups FOR UPDATE TO accounting_worker
 USING (state='queued') WITH CHECK (state='attention');
DROP TRIGGER IF EXISTS followup_scope ON accounting.automation_followups;
CREATE TRIGGER followup_scope BEFORE INSERT OR UPDATE ON accounting.automation_followups
 FOR EACH ROW WHEN (current_user = 'accounting_app')
 EXECUTE FUNCTION accounting.company_write_table_guard();
