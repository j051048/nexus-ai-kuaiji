-- compatibility: incremental
-- Unit-specific collection preferences. Never authorizes an import or a connection.
CREATE TABLE accounting.admin_source_settings (
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    mode TEXT NOT NULL CHECK (mode IN ('file','interface','mixed')),
    source TEXT NOT NULL CHECK (source IN ('business','bank','oa','invoice','workbook')),
    frequency TEXT NOT NULL CHECK (frequency IN ('daily','monthly')),
    position TEXT NOT NULL CHECK (position IN ('B','C','D')),
    template TEXT NOT NULL,
    version INTEGER NOT NULL CHECK (version > 0),
    updated_by TEXT NOT NULL REFERENCES accounting.users(id),
    updated_at TEXT NOT NULL,
    PRIMARY KEY(firm_id,company_id,source),
    CHECK ((source='bank' AND template IN ('bank_statement','bank_receipt'))
        OR (source='business' AND template IN ('chuguan_contract','chuguan_receivable','chuguan_receipt','chuguan_payment','chuguan_settlement'))
        OR (source='oa' AND template IN ('weaver_oa_paid','weaver_oa_approval'))
        OR (source='invoice' AND template='tax_invoice_list')
        OR (source='workbook' AND template='workbook' AND mode='file' AND frequency='monthly'))
);

ALTER TABLE accounting.admin_source_settings ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.admin_source_settings FORCE ROW LEVEL SECURITY;
REVOKE ALL ON accounting.admin_source_settings FROM PUBLIC,accounting_worker,accounting_system,accounting_projection,accounting_app;
GRANT SELECT,INSERT,UPDATE ON accounting.admin_source_settings TO accounting_app;
CREATE POLICY source_setting_visible ON accounting.admin_source_settings FOR SELECT TO accounting_app
 USING (firm_id=accounting.actor_firm() AND accounting.actor_active()
 AND accounting.firm_manager(firm_id) AND accounting.company_visible(company_id));
CREATE POLICY source_setting_manage ON accounting.admin_source_settings FOR ALL TO accounting_app
 USING (firm_id=accounting.actor_firm() AND accounting.actor_active()
 AND accounting.firm_manager(firm_id) AND accounting.company_visible(company_id))
 WITH CHECK (firm_id=accounting.actor_firm() AND accounting.actor_active()
 AND accounting.firm_manager(firm_id) AND updated_by=accounting.actor_user()
 AND EXISTS (SELECT 1 FROM accounting.firm_clients f JOIN accounting.companies c ON c.id=f.company_id
 WHERE f.firm_id=admin_source_settings.firm_id AND f.company_id=admin_source_settings.company_id
 AND f.status='active' AND c.status='active'));
DROP TRIGGER IF EXISTS source_setting_scope ON accounting.admin_source_settings;
CREATE TRIGGER source_setting_scope BEFORE INSERT OR UPDATE ON accounting.admin_source_settings
 FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
