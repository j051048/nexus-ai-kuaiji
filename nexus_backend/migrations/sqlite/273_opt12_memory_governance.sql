-- compatibility: incremental
-- OPT12 记忆治理（SQLite 镜像 367_opt12_memory_governance.sql）。
-- 企业/集团规则在原 assistant_rule_proposals 上按公司、账套、期间、版本、有效期、
-- 审核与撤销治理；集团政策跨公司授权写入独立授权表，授权可撤销但留痕不可删除。

ALTER TABLE assistant_rule_proposals ADD COLUMN scope_type TEXT NOT NULL DEFAULT 'company'
  CHECK(scope_type IN('company','group'));
ALTER TABLE assistant_rule_proposals ADD COLUMN book_id TEXT REFERENCES books(id);
ALTER TABLE assistant_rule_proposals ADD COLUMN period_from TEXT;
ALTER TABLE assistant_rule_proposals ADD COLUMN period_to TEXT;
ALTER TABLE assistant_rule_proposals ADD COLUMN owner_id TEXT REFERENCES users(id);
ALTER TABLE assistant_rule_proposals ADD COLUMN source_type TEXT NOT NULL DEFAULT 'manual'
  CHECK(source_type IN('manual','correction','group_policy'));
ALTER TABLE assistant_rule_proposals ADD COLUMN source_ref TEXT NOT NULL DEFAULT '';
ALTER TABLE assistant_rule_proposals ADD COLUMN invalidation_reason TEXT NOT NULL DEFAULT '';
ALTER TABLE assistant_rule_proposals ADD COLUMN retired_by TEXT REFERENCES users(id);
ALTER TABLE assistant_rule_proposals ADD COLUMN retired_at TEXT;
ALTER TABLE assistant_rule_proposals ADD COLUMN approved_at TEXT;
ALTER TABLE assistant_rule_proposals ADD COLUMN evaluation_state TEXT NOT NULL DEFAULT 'not_evaluated'
  CHECK(evaluation_state IN('not_evaluated','passed','failed'));
ALTER TABLE assistant_rule_proposals ADD COLUMN evaluation_json TEXT NOT NULL DEFAULT '{}';

CREATE TABLE IF NOT EXISTS assistant_group_policy_grants(
 id TEXT PRIMARY KEY,
 firm_id TEXT NOT NULL REFERENCES firms(id),
 company_id TEXT NOT NULL REFERENCES companies(id),
 policy_id TEXT NOT NULL REFERENCES assistant_rule_proposals(id),
 grantor_company_id TEXT NOT NULL REFERENCES companies(id),
 grantee_company_id TEXT NOT NULL REFERENCES companies(id),
 granted_by TEXT NOT NULL REFERENCES users(id),
 granted_at TEXT NOT NULL,
 expires_at TEXT,
 revoked_by TEXT REFERENCES users(id),
 revoked_at TEXT,
 revocation_reason TEXT NOT NULL DEFAULT '',
 CHECK(grantor_company_id<>grantee_company_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_assistant_group_grant_active
  ON assistant_group_policy_grants(policy_id,grantee_company_id) WHERE revoked_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_assistant_group_grant_grantee
  ON assistant_group_policy_grants(firm_id,grantee_company_id,revoked_at);

CREATE TRIGGER IF NOT EXISTS assistant_group_policy_grants_no_delete
  BEFORE DELETE ON assistant_group_policy_grants
  BEGIN
    SELECT RAISE(ABORT,'集团政策授权记录不可删除');
  END;
CREATE TRIGGER IF NOT EXISTS assistant_group_policy_grants_frozen
  BEFORE UPDATE ON assistant_group_policy_grants
  WHEN NEW.id IS NOT OLD.id
    OR NEW.firm_id IS NOT OLD.firm_id
    OR NEW.company_id IS NOT OLD.company_id
    OR NEW.policy_id IS NOT OLD.policy_id
    OR NEW.grantor_company_id IS NOT OLD.grantor_company_id
    OR NEW.grantee_company_id IS NOT OLD.grantee_company_id
    OR NEW.granted_by IS NOT OLD.granted_by
    OR NEW.granted_at IS NOT OLD.granted_at
  BEGIN
    SELECT RAISE(ABORT,'集团政策授权身份字段不可修改');
  END;
CREATE TRIGGER IF NOT EXISTS assistant_group_policy_grants_revoked_terminal
  BEFORE UPDATE ON assistant_group_policy_grants
  WHEN OLD.revoked_at IS NOT NULL
  BEGIN
    SELECT RAISE(ABORT,'已撤销的集团政策授权不可修改');
  END;
CREATE TRIGGER IF NOT EXISTS assistant_group_policy_grants_revoke_reason
  BEFORE UPDATE ON assistant_group_policy_grants
  WHEN OLD.revoked_at IS NULL AND NEW.revoked_at IS NOT NULL
    AND (NEW.revoked_by IS NULL OR NEW.revoked_by='' OR length(trim(NEW.revocation_reason))<2)
  BEGIN
    SELECT RAISE(ABORT,'撤销集团政策授权必须记录撤销人与原因');
  END;
