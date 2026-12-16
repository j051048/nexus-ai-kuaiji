-- compatibility: incremental
-- 单据生成凭证岗位：制单岗（voucher_maker）与复核岗（voucher_reviewer）。
SET LOCAL search_path=accounting,pg_catalog;

CREATE TABLE IF NOT EXISTS accounting.book_document_voucher_roles(
  id TEXT PRIMARY KEY,
  firm_id TEXT NOT NULL,
  company_id TEXT NOT NULL,
  book_id TEXT NOT NULL REFERENCES accounting.books(id),
  user_id TEXT NOT NULL REFERENCES accounting.users(id),
  role TEXT NOT NULL CHECK(role IN('voucher_maker','voucher_reviewer')),
  state TEXT NOT NULL DEFAULT 'active' CHECK(state IN('active','revoked')),
  reason TEXT NOT NULL CHECK(length(trim(reason)) BETWEEN 3 AND 1000),
  granted_by TEXT NOT NULL REFERENCES accounting.users(id),
  granted_at TEXT NOT NULL,
  revoked_by TEXT REFERENCES accounting.users(id),
  revoked_at TEXT,
  CHECK(state='active' OR (revoked_by IS NOT NULL AND revoked_at IS NOT NULL)),
  UNIQUE(book_id,user_id,role)
);
CREATE INDEX IF NOT EXISTS book_document_voucher_roles_actor
  ON accounting.book_document_voucher_roles(book_id,user_id,state);

ALTER TABLE accounting.book_document_voucher_roles ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.book_document_voucher_roles FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS book_document_voucher_roles_read ON accounting.book_document_voucher_roles;
CREATE POLICY book_document_voucher_roles_read ON accounting.book_document_voucher_roles
  FOR SELECT TO accounting_app
  USING (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id));

DROP POLICY IF EXISTS book_document_voucher_roles_insert ON accounting.book_document_voucher_roles;
CREATE POLICY book_document_voucher_roles_insert ON accounting.book_document_voucher_roles
  FOR INSERT TO accounting_app
  WITH CHECK (
    firm_id = accounting.actor_firm()
    AND accounting.book_allowed(book_id)
    AND (accounting.firm_manager(firm_id) OR accounting.company_manager(company_id))
    AND granted_by = accounting.actor_user()
    AND state = 'active'
  );
DROP POLICY IF EXISTS book_document_voucher_roles_update ON accounting.book_document_voucher_roles;
CREATE POLICY book_document_voucher_roles_update ON accounting.book_document_voucher_roles
  FOR UPDATE TO accounting_app
  USING (
    firm_id = accounting.actor_firm()
    AND accounting.book_allowed(book_id)
    AND (accounting.firm_manager(firm_id) OR accounting.company_manager(company_id))
  )
  WITH CHECK (
    firm_id = accounting.actor_firm()
    AND accounting.book_allowed(book_id)
    AND (accounting.firm_manager(firm_id) OR accounting.company_manager(company_id))
    AND (state = 'active' OR revoked_by = accounting.actor_user())
  );

REVOKE ALL ON accounting.book_document_voucher_roles
  FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.book_document_voucher_roles TO accounting_app;

CREATE OR REPLACE FUNCTION accounting.book_document_voucher_roles_no_delete() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION 'document voucher role grants are revoked, never deleted';
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS book_document_voucher_roles_no_delete ON accounting.book_document_voucher_roles;
CREATE TRIGGER book_document_voucher_roles_no_delete BEFORE DELETE ON accounting.book_document_voucher_roles
  FOR EACH ROW EXECUTE FUNCTION accounting.book_document_voucher_roles_no_delete();

DROP TRIGGER IF EXISTS batch2_company_write_gate ON accounting.book_document_voucher_roles;
CREATE TRIGGER batch2_company_write_gate
 BEFORE INSERT OR UPDATE OR DELETE ON accounting.book_document_voucher_roles
 FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
