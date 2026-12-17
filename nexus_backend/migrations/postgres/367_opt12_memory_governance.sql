-- compatibility: incremental
-- OPT12 记忆治理（PostgreSQL 镜像 273_opt12_memory_governance.sql）。
SET LOCAL search_path=accounting,pg_catalog;

ALTER TABLE accounting.assistant_rule_proposals
  ADD COLUMN IF NOT EXISTS scope_type TEXT NOT NULL DEFAULT 'company'
    CHECK(scope_type IN('company','group'));
ALTER TABLE accounting.assistant_rule_proposals
  ADD COLUMN IF NOT EXISTS book_id TEXT REFERENCES accounting.books(id);
ALTER TABLE accounting.assistant_rule_proposals
  ADD COLUMN IF NOT EXISTS period_from TEXT;
ALTER TABLE accounting.assistant_rule_proposals
  ADD COLUMN IF NOT EXISTS period_to TEXT;
ALTER TABLE accounting.assistant_rule_proposals
  ADD COLUMN IF NOT EXISTS owner_id TEXT REFERENCES accounting.users(id);
ALTER TABLE accounting.assistant_rule_proposals
  ADD COLUMN IF NOT EXISTS source_type TEXT NOT NULL DEFAULT 'manual'
    CHECK(source_type IN('manual','correction','group_policy'));
ALTER TABLE accounting.assistant_rule_proposals
  ADD COLUMN IF NOT EXISTS source_ref TEXT NOT NULL DEFAULT '';
ALTER TABLE accounting.assistant_rule_proposals
  ADD COLUMN IF NOT EXISTS invalidation_reason TEXT NOT NULL DEFAULT '';
ALTER TABLE accounting.assistant_rule_proposals
  ADD COLUMN IF NOT EXISTS retired_by TEXT REFERENCES accounting.users(id);
ALTER TABLE accounting.assistant_rule_proposals
  ADD COLUMN IF NOT EXISTS retired_at TEXT;
ALTER TABLE accounting.assistant_rule_proposals
  ADD COLUMN IF NOT EXISTS approved_at TEXT;
ALTER TABLE accounting.assistant_rule_proposals
  ADD COLUMN IF NOT EXISTS evaluation_state TEXT NOT NULL DEFAULT 'not_evaluated'
    CHECK(evaluation_state IN('not_evaluated','passed','failed'));
ALTER TABLE accounting.assistant_rule_proposals
  ADD COLUMN IF NOT EXISTS evaluation_json TEXT NOT NULL DEFAULT '{}';

CREATE TABLE IF NOT EXISTS accounting.assistant_group_policy_grants(
 id TEXT PRIMARY KEY,
 firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
 company_id TEXT NOT NULL REFERENCES accounting.companies(id),
 policy_id TEXT NOT NULL REFERENCES accounting.assistant_rule_proposals(id),
 grantor_company_id TEXT NOT NULL REFERENCES accounting.companies(id),
 grantee_company_id TEXT NOT NULL REFERENCES accounting.companies(id),
 granted_by TEXT NOT NULL REFERENCES accounting.users(id),
 granted_at TEXT NOT NULL,
 expires_at TEXT,
 revoked_by TEXT REFERENCES accounting.users(id),
 revoked_at TEXT,
 revocation_reason TEXT NOT NULL DEFAULT '',
 CHECK(grantor_company_id<>grantee_company_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_assistant_group_grant_active
  ON accounting.assistant_group_policy_grants(policy_id,grantee_company_id) WHERE revoked_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_assistant_group_grant_grantee
  ON accounting.assistant_group_policy_grants(firm_id,grantee_company_id,revoked_at);

-- 被授权企业需要读取集团政策的元数据（标题、版本、状态）以展示授权依据；
-- 授权记录本身仍按授权方/被授权方可见性受 RLS 约束，不能借此读取无关企业政策。
DROP POLICY IF EXISTS assistant_rule_granted_read ON accounting.assistant_rule_proposals;
CREATE POLICY assistant_rule_granted_read ON accounting.assistant_rule_proposals
  FOR SELECT TO accounting_app
  USING (
    firm_id = accounting.actor_firm()
    AND scope_type = 'group'
    AND EXISTS (
      SELECT 1 FROM accounting.assistant_group_policy_grants g
      WHERE g.policy_id = assistant_rule_proposals.id
        AND g.firm_id = assistant_rule_proposals.firm_id
        AND g.company_id = assistant_rule_proposals.company_id
        AND (
          accounting.company_visible(g.grantee_company_id)
          OR accounting.company_visible(g.company_id)
        )
    )
  );

ALTER TABLE accounting.assistant_group_policy_grants ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.assistant_group_policy_grants FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS assistant_group_grant_read ON accounting.assistant_group_policy_grants;
CREATE POLICY assistant_group_grant_read ON accounting.assistant_group_policy_grants
  FOR SELECT TO accounting_app
  USING (
    firm_id = accounting.actor_firm()
    AND (accounting.company_visible(company_id) OR accounting.company_visible(grantee_company_id))
  );
DROP POLICY IF EXISTS assistant_group_grant_insert ON accounting.assistant_group_policy_grants;
CREATE POLICY assistant_group_grant_insert ON accounting.assistant_group_policy_grants
  FOR INSERT TO accounting_app
  WITH CHECK (
    firm_id = accounting.actor_firm()
    AND accounting.company_visible(company_id)
    AND (accounting.firm_manager(firm_id) OR accounting.company_manager(company_id))
    AND granted_by = accounting.actor_user()
  );
DROP POLICY IF EXISTS assistant_group_grant_update ON accounting.assistant_group_policy_grants;
CREATE POLICY assistant_group_grant_update ON accounting.assistant_group_policy_grants
  FOR UPDATE TO accounting_app
  USING (
    firm_id = accounting.actor_firm()
    AND accounting.company_visible(company_id)
    AND (accounting.firm_manager(firm_id) OR accounting.company_manager(company_id))
  )
  WITH CHECK (
    firm_id = accounting.actor_firm()
    AND accounting.company_visible(company_id)
    AND (accounting.firm_manager(firm_id) OR accounting.company_manager(company_id))
  );

REVOKE ALL ON accounting.assistant_group_policy_grants
  FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.assistant_group_policy_grants TO accounting_app;

CREATE OR REPLACE FUNCTION accounting.assistant_group_grant_guard() RETURNS trigger
  LANGUAGE plpgsql SET search_path=accounting,pg_catalog AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION '集团政策授权记录不可删除' USING ERRCODE = '55000';
  END IF;
  IF NEW.id IS DISTINCT FROM OLD.id
    OR NEW.firm_id IS DISTINCT FROM OLD.firm_id
    OR NEW.company_id IS DISTINCT FROM OLD.company_id
    OR NEW.policy_id IS DISTINCT FROM OLD.policy_id
    OR NEW.grantor_company_id IS DISTINCT FROM OLD.grantor_company_id
    OR NEW.grantee_company_id IS DISTINCT FROM OLD.grantee_company_id
    OR NEW.granted_by IS DISTINCT FROM OLD.granted_by
    OR NEW.granted_at IS DISTINCT FROM OLD.granted_at
  THEN
    RAISE EXCEPTION '集团政策授权身份字段不可修改' USING ERRCODE = '55000';
  END IF;
  IF OLD.revoked_at IS NOT NULL THEN
    RAISE EXCEPTION '已撤销的集团政策授权不可修改' USING ERRCODE = '55000';
  END IF;
  IF NEW.revoked_at IS NOT NULL
    AND (NEW.revoked_by IS NULL OR NEW.revoked_by = '' OR char_length(trim(NEW.revocation_reason)) < 2)
  THEN
    RAISE EXCEPTION '撤销集团政策授权必须记录撤销人与原因' USING ERRCODE = '55000';
  END IF;
  RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.assistant_group_grant_guard()
  FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
DROP TRIGGER IF EXISTS assistant_group_grant_no_change ON accounting.assistant_group_policy_grants;
CREATE TRIGGER assistant_group_grant_no_change
  BEFORE UPDATE OR DELETE ON accounting.assistant_group_policy_grants
  FOR EACH ROW EXECUTE FUNCTION accounting.assistant_group_grant_guard();
DROP TRIGGER IF EXISTS batch2_company_write_gate ON accounting.assistant_group_policy_grants;
CREATE TRIGGER batch2_company_write_gate
 BEFORE INSERT OR UPDATE OR DELETE ON accounting.assistant_group_policy_grants
 FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
