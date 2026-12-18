-- compatibility: incremental
-- V2-P0-01 客户口径契约：版本化口径清单与单据版本绑定（SQLite）。
-- 规则按法人/事项/期间版本化，经试算、差异预览、另一授权人确认后才能按有效期启用；
-- 已确认/生效版本内容冻结，历史单据绑定保留旧版本。

CREATE TABLE IF NOT EXISTS fsc_caliber_rules (
  id TEXT PRIMARY KEY,
  firm_id TEXT NOT NULL,
  company_id TEXT NOT NULL,
  subject TEXT NOT NULL CHECK(length(trim(subject)) BETWEEN 2 AND 80),
  version INTEGER NOT NULL CHECK(version > 0),
  period_from TEXT NOT NULL CHECK(period_from GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
  period_to TEXT NOT NULL CHECK(period_to GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
  authority_source TEXT NOT NULL CHECK(length(trim(authority_source)) BETWEEN 2 AND 80),
  authority_ref TEXT NOT NULL DEFAULT '' CHECK(length(authority_ref) <= 300),
  unique_business_key_json TEXT NOT NULL CHECK(json_valid(unique_business_key_json) AND json_type(unique_business_key_json)='array'),
  evidence_required_json TEXT NOT NULL CHECK(json_valid(evidence_required_json) AND json_type(evidence_required_json)='array'),
  preparer_role TEXT NOT NULL CHECK(length(trim(preparer_role)) BETWEEN 1 AND 80),
  reviewer_role TEXT NOT NULL CHECK(length(trim(reviewer_role)) BETWEEN 1 AND 80),
  approval_boundary TEXT NOT NULL CHECK(length(trim(approval_boundary)) BETWEEN 2 AND 200),
  pending_allowed_json TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(pending_allowed_json) AND json_type(pending_allowed_json)='array'),
  pending_forbidden_json TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(pending_forbidden_json) AND json_type(pending_forbidden_json)='array'),
  status TEXT NOT NULL CHECK(status IN ('draft','trialed','confirmed','active','inactive')),
  fingerprint TEXT NOT NULL CHECK(length(fingerprint)=64),
  trial_result_json TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(trial_result_json)),
  trialed_by TEXT,
  trialed_at TEXT,
  confirmed_by TEXT,
  confirmed_at TEXT,
  activated_by TEXT,
  activated_at TEXT,
  retired_by TEXT,
  retired_at TEXT,
  created_by TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE(company_id, subject, version),
  CHECK(period_to >= period_from)
);
CREATE INDEX IF NOT EXISTS idx_fsc_caliber_rules_scope
  ON fsc_caliber_rules(firm_id, company_id, subject, status, period_from, period_to);

CREATE TABLE IF NOT EXISTS fsc_caliber_events (
  id TEXT PRIMARY KEY,
  rule_id TEXT NOT NULL,
  firm_id TEXT NOT NULL,
  company_id TEXT NOT NULL,
  event TEXT NOT NULL,
  actor_id TEXT NOT NULL,
  at TEXT NOT NULL,
  detail_json TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(detail_json))
);
CREATE INDEX IF NOT EXISTS idx_fsc_caliber_events_rule
  ON fsc_caliber_events(rule_id, at);
CREATE INDEX IF NOT EXISTS idx_fsc_caliber_events_company
  ON fsc_caliber_events(firm_id, company_id, rule_id, at);

CREATE TABLE IF NOT EXISTS fsc_document_caliber_bindings (
  document_id TEXT PRIMARY KEY,
  firm_id TEXT NOT NULL,
  company_id TEXT NOT NULL,
  subject TEXT NOT NULL,
  period TEXT NOT NULL CHECK(period GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
  rule_id TEXT NOT NULL,
  rule_version INTEGER NOT NULL CHECK(rule_version > 0),
  rule_fingerprint TEXT NOT NULL,
  authority_source TEXT NOT NULL,
  bound_by TEXT NOT NULL,
  bound_at TEXT NOT NULL,
  FOREIGN KEY(rule_id) REFERENCES fsc_caliber_rules(id)
);
CREATE INDEX IF NOT EXISTS idx_fsc_document_caliber_bindings_rule
  ON fsc_document_caliber_bindings(rule_id, rule_version);

CREATE TRIGGER IF NOT EXISTS fsc_caliber_rules_content_immutable
BEFORE UPDATE ON fsc_caliber_rules
WHEN OLD.status <> 'draft' AND (
  NEW.firm_id <> OLD.firm_id OR NEW.company_id <> OLD.company_id
  OR NEW.subject <> OLD.subject OR NEW.version <> OLD.version
  OR NEW.period_from <> OLD.period_from OR NEW.period_to <> OLD.period_to
  OR NEW.authority_source <> OLD.authority_source OR NEW.authority_ref <> OLD.authority_ref
  OR NEW.unique_business_key_json <> OLD.unique_business_key_json
  OR NEW.evidence_required_json <> OLD.evidence_required_json
  OR NEW.preparer_role <> OLD.preparer_role OR NEW.reviewer_role <> OLD.reviewer_role
  OR NEW.approval_boundary <> OLD.approval_boundary
  OR NEW.pending_allowed_json <> OLD.pending_allowed_json
  OR NEW.pending_forbidden_json <> OLD.pending_forbidden_json
  OR NEW.fingerprint <> OLD.fingerprint OR NEW.created_by <> OLD.created_by
  OR NEW.created_at <> OLD.created_at
)
BEGIN
  SELECT RAISE(ABORT, 'FSC caliber rule content is immutable once trialed or confirmed');
END;
CREATE TRIGGER IF NOT EXISTS fsc_caliber_rules_no_delete
BEFORE DELETE ON fsc_caliber_rules
BEGIN SELECT RAISE(ABORT, 'FSC caliber rules are not deleted'); END;
CREATE TRIGGER IF NOT EXISTS fsc_caliber_events_no_update
BEFORE UPDATE ON fsc_caliber_events
BEGIN SELECT RAISE(ABORT, 'FSC caliber events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS fsc_caliber_events_no_delete
BEFORE DELETE ON fsc_caliber_events
BEGIN SELECT RAISE(ABORT, 'FSC caliber events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS fsc_document_caliber_bindings_immutable
BEFORE UPDATE ON fsc_document_caliber_bindings
BEGIN SELECT RAISE(ABORT, 'document caliber binding is immutable'); END;
CREATE TRIGGER IF NOT EXISTS fsc_document_caliber_bindings_no_delete
BEFORE DELETE ON fsc_document_caliber_bindings
BEGIN SELECT RAISE(ABORT, 'document caliber binding is not deleted'); END;
