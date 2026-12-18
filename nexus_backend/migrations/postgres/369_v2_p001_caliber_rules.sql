-- compatibility: incremental
-- V2-P0-01 客户口径契约：版本化口径清单与单据版本绑定（PostgreSQL）。
CREATE TABLE IF NOT EXISTS accounting.fsc_caliber_rules (
  id TEXT PRIMARY KEY,
  firm_id TEXT NOT NULL,
  company_id TEXT NOT NULL,
  subject TEXT NOT NULL CHECK(length(trim(subject)) BETWEEN 2 AND 80),
  version INTEGER NOT NULL CHECK(version > 0),
  period_from TEXT NOT NULL CHECK(period_from ~ '^[0-9]{4}-[0-9]{2}$'),
  period_to TEXT NOT NULL CHECK(period_to ~ '^[0-9]{4}-[0-9]{2}$'),
  authority_source TEXT NOT NULL CHECK(length(trim(authority_source)) BETWEEN 2 AND 80),
  authority_ref TEXT NOT NULL DEFAULT '' CHECK(length(authority_ref) <= 300),
  unique_business_key_json JSONB NOT NULL,
  evidence_required_json JSONB NOT NULL,
  preparer_role TEXT NOT NULL,
  reviewer_role TEXT NOT NULL,
  approval_boundary TEXT NOT NULL,
  pending_allowed_json JSONB NOT NULL DEFAULT '[]'::jsonb,
  pending_forbidden_json JSONB NOT NULL DEFAULT '[]'::jsonb,
  status TEXT NOT NULL CHECK(status IN ('draft','trialed','confirmed','active','inactive')),
  fingerprint TEXT NOT NULL CHECK(length(fingerprint)=64),
  trial_result_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  trialed_by TEXT,
  trialed_at TIMESTAMPTZ,
  confirmed_by TEXT,
  confirmed_at TIMESTAMPTZ,
  activated_by TEXT,
  activated_at TIMESTAMPTZ,
  retired_by TEXT,
  retired_at TIMESTAMPTZ,
  created_by TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL,
  UNIQUE(company_id, subject, version),
  CHECK(period_to >= period_from)
);
CREATE INDEX IF NOT EXISTS idx_fsc_caliber_rules_scope
  ON accounting.fsc_caliber_rules(firm_id, company_id, subject, status, period_from, period_to);

CREATE TABLE IF NOT EXISTS accounting.fsc_caliber_events (
  id TEXT PRIMARY KEY,
  rule_id TEXT NOT NULL,
  firm_id TEXT NOT NULL,
  company_id TEXT NOT NULL,
  event TEXT NOT NULL,
  actor_id TEXT NOT NULL,
  at TIMESTAMPTZ NOT NULL,
  detail_json JSONB NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS idx_fsc_caliber_events_rule
  ON accounting.fsc_caliber_events(rule_id, at);
CREATE INDEX IF NOT EXISTS idx_fsc_caliber_events_company
  ON accounting.fsc_caliber_events(firm_id, company_id, rule_id, at);

CREATE TABLE IF NOT EXISTS accounting.fsc_document_caliber_bindings (
  document_id TEXT PRIMARY KEY,
  firm_id TEXT NOT NULL,
  company_id TEXT NOT NULL,
  subject TEXT NOT NULL,
  period TEXT NOT NULL CHECK(period ~ '^[0-9]{4}-[0-9]{2}$'),
  rule_id TEXT NOT NULL REFERENCES accounting.fsc_caliber_rules(id),
  rule_version INTEGER NOT NULL CHECK(rule_version > 0),
  rule_fingerprint TEXT NOT NULL,
  authority_source TEXT NOT NULL,
  bound_by TEXT NOT NULL,
  bound_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_fsc_document_caliber_bindings_rule
  ON accounting.fsc_document_caliber_bindings(rule_id, rule_version);

ALTER TABLE accounting.fsc_caliber_rules ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.fsc_caliber_rules FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS fsc_caliber_rules_scope ON accounting.fsc_caliber_rules;
CREATE POLICY fsc_caliber_rules_scope ON accounting.fsc_caliber_rules
  FOR ALL TO accounting_app
  USING (accounting.company_visible(company_id))
  WITH CHECK (accounting.company_visible(company_id));
ALTER TABLE accounting.fsc_caliber_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.fsc_caliber_events FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS fsc_caliber_events_scope ON accounting.fsc_caliber_events;
CREATE POLICY fsc_caliber_events_scope ON accounting.fsc_caliber_events
  FOR ALL TO accounting_app
  USING (
    accounting.company_visible(company_id)
    AND EXISTS (
      SELECT 1 FROM accounting.fsc_caliber_rules r
      WHERE r.id = rule_id AND r.company_id = fsc_caliber_events.company_id
    )
  )
  WITH CHECK (
    accounting.company_visible(company_id)
    AND EXISTS (
      SELECT 1 FROM accounting.fsc_caliber_rules r
      WHERE r.id = rule_id AND r.company_id = fsc_caliber_events.company_id
    )
  );
ALTER TABLE accounting.fsc_document_caliber_bindings ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.fsc_document_caliber_bindings FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS fsc_document_caliber_bindings_scope ON accounting.fsc_document_caliber_bindings;
CREATE POLICY fsc_document_caliber_bindings_scope ON accounting.fsc_document_caliber_bindings
  FOR ALL TO accounting_app
  USING (
    accounting.company_visible(company_id)
    AND EXISTS (SELECT 1 FROM accounting.fsc_caliber_rules r WHERE r.id = rule_id AND accounting.company_visible(r.company_id))
  )
  WITH CHECK (
    accounting.company_visible(company_id)
    AND EXISTS (SELECT 1 FROM accounting.fsc_caliber_rules r WHERE r.id = rule_id AND accounting.company_visible(r.company_id))
  );
REVOKE ALL ON accounting.fsc_caliber_rules, accounting.fsc_caliber_events, accounting.fsc_document_caliber_bindings
  FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT,INSERT,UPDATE ON accounting.fsc_caliber_rules TO accounting_app;
GRANT SELECT,INSERT ON accounting.fsc_caliber_events TO accounting_app;
GRANT SELECT,INSERT ON accounting.fsc_document_caliber_bindings TO accounting_app;

-- 公司级写门：所有写必须已由 Db.transaction(write_scope=...) 声明与 actor 一致的公司事务。
DROP TRIGGER IF EXISTS batch2_company_write_gate ON accounting.fsc_caliber_rules;
CREATE TRIGGER batch2_company_write_gate BEFORE INSERT OR UPDATE OR DELETE ON accounting.fsc_caliber_rules
  FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
DROP TRIGGER IF EXISTS batch2_company_write_gate ON accounting.fsc_caliber_events;
CREATE TRIGGER batch2_company_write_gate BEFORE INSERT OR UPDATE OR DELETE ON accounting.fsc_caliber_events
  FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
DROP TRIGGER IF EXISTS batch2_company_write_gate ON accounting.fsc_document_caliber_bindings;
CREATE TRIGGER batch2_company_write_gate BEFORE INSERT OR UPDATE OR DELETE ON accounting.fsc_document_caliber_bindings
  FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

-- 与 SQLite 迁移等价的追加/不可变保护：已试算或已确认的规则内容冻结，事件只追加，单据绑定不可改删。
CREATE OR REPLACE FUNCTION accounting.fsc_caliber_rules_immutable() RETURNS trigger
  LANGUAGE plpgsql SET search_path=accounting,pg_catalog AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'FSC口径规则不可删除' USING ERRCODE = '55000';
  END IF;
  IF OLD.status <> 'draft' AND (
    NEW.firm_id IS DISTINCT FROM OLD.firm_id OR NEW.company_id IS DISTINCT FROM OLD.company_id
    OR NEW.subject IS DISTINCT FROM OLD.subject OR NEW.version IS DISTINCT FROM OLD.version
    OR NEW.period_from IS DISTINCT FROM OLD.period_from OR NEW.period_to IS DISTINCT FROM OLD.period_to
    OR NEW.authority_source IS DISTINCT FROM OLD.authority_source OR NEW.authority_ref IS DISTINCT FROM OLD.authority_ref
    OR NEW.unique_business_key_json IS DISTINCT FROM OLD.unique_business_key_json
    OR NEW.evidence_required_json IS DISTINCT FROM OLD.evidence_required_json
    OR NEW.preparer_role IS DISTINCT FROM OLD.preparer_role OR NEW.reviewer_role IS DISTINCT FROM OLD.reviewer_role
    OR NEW.approval_boundary IS DISTINCT FROM OLD.approval_boundary
    OR NEW.pending_allowed_json IS DISTINCT FROM OLD.pending_allowed_json
    OR NEW.pending_forbidden_json IS DISTINCT FROM OLD.pending_forbidden_json
    OR NEW.fingerprint IS DISTINCT FROM OLD.fingerprint OR NEW.created_by IS DISTINCT FROM OLD.created_by
    OR NEW.created_at IS DISTINCT FROM OLD.created_at
  ) THEN
    RAISE EXCEPTION 'FSC口径规则已试算或确认后内容不可覆盖' USING ERRCODE = '55000';
  END IF;
  RETURN COALESCE(NEW, OLD);
END $$;
DROP TRIGGER IF EXISTS fsc_caliber_rules_immutable ON accounting.fsc_caliber_rules;
CREATE TRIGGER fsc_caliber_rules_immutable
  BEFORE UPDATE OR DELETE ON accounting.fsc_caliber_rules
  FOR EACH ROW EXECUTE FUNCTION accounting.fsc_caliber_rules_immutable();

CREATE OR REPLACE FUNCTION accounting.fsc_append_only_guard() RETURNS trigger
  LANGUAGE plpgsql SET search_path=accounting,pg_catalog AS $$
BEGIN
  RAISE EXCEPTION 'FSC口径审计记录只追加，不可修改或删除' USING ERRCODE = '55000';
END $$;
DROP TRIGGER IF EXISTS fsc_caliber_events_append_only ON accounting.fsc_caliber_events;
CREATE TRIGGER fsc_caliber_events_append_only
  BEFORE UPDATE OR DELETE ON accounting.fsc_caliber_events
  FOR EACH ROW EXECUTE FUNCTION accounting.fsc_append_only_guard();
DROP TRIGGER IF EXISTS fsc_document_caliber_bindings_immutable ON accounting.fsc_document_caliber_bindings;
CREATE TRIGGER fsc_document_caliber_bindings_immutable
  BEFORE UPDATE OR DELETE ON accounting.fsc_document_caliber_bindings
  FOR EACH ROW EXECUTE FUNCTION accounting.fsc_append_only_guard();
