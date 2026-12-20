-- compatibility: incremental
-- The source of documents changes the setup checklist, never permissions.
CREATE TABLE accounting.admin_intake_modes (
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    mode TEXT NOT NULL CHECK (mode IN ('internal','file','interface','mixed')),
    version INTEGER NOT NULL CHECK (version > 0),
    updated_by TEXT NOT NULL REFERENCES accounting.users(id),
    updated_at TEXT NOT NULL,
    PRIMARY KEY(firm_id,company_id)
);

ALTER TABLE accounting.admin_intake_modes ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.admin_intake_modes FORCE ROW LEVEL SECURITY;
REVOKE ALL ON accounting.admin_intake_modes FROM PUBLIC,accounting_worker,accounting_system,accounting_projection,accounting_app;
GRANT SELECT,INSERT,UPDATE ON accounting.admin_intake_modes TO accounting_app;
CREATE POLICY intake_visible ON accounting.admin_intake_modes FOR SELECT TO accounting_app
 USING (firm_id=accounting.actor_firm() AND accounting.actor_active()
 AND accounting.admin_company_manager(company_id) AND accounting.company_visible(company_id));
CREATE POLICY intake_manage ON accounting.admin_intake_modes FOR ALL TO accounting_app
 USING (firm_id=accounting.actor_firm() AND accounting.actor_active()
 AND accounting.firm_manager(firm_id) AND accounting.company_visible(company_id))
 WITH CHECK (firm_id=accounting.actor_firm() AND accounting.actor_active()
 AND accounting.firm_manager(firm_id) AND updated_by=accounting.actor_user()
 AND EXISTS (SELECT 1 FROM accounting.firm_clients f JOIN accounting.companies c ON c.id=f.company_id
 WHERE f.firm_id=admin_intake_modes.firm_id AND f.company_id=admin_intake_modes.company_id
 AND f.status='active' AND c.status='active'));
DROP TRIGGER IF EXISTS intake_scope ON accounting.admin_intake_modes;
CREATE TRIGGER intake_scope BEFORE INSERT OR UPDATE ON accounting.admin_intake_modes
 FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
