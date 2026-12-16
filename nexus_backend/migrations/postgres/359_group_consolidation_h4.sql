-- compatibility: incremental
-- H4: multi-standard group consolidation workpapers (PostgreSQL mirror of
-- SQLite 265). Consolidation reads reviewed single-entity reports and approved
-- adjustments; it never writes statutory books. Firm-scoped forced RLS,
-- minimal grants and guard triggers enforce append-only versioned history and
-- independent review.
SET LOCAL search_path=accounting,pg_catalog;

CREATE TABLE IF NOT EXISTS accounting.group_consolidation_groups (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    name TEXT NOT NULL CHECK (char_length(btrim(name)) BETWEEN 2 AND 80),
    target_standard TEXT NOT NULL CHECK (target_standard IN ('enterprise', 'small_enterprise')),
    reporting_currency TEXT NOT NULL DEFAULT 'CNY' CHECK (char_length(reporting_currency) = 3),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'archived')),
    note TEXT NOT NULL DEFAULT '' CHECK (char_length(note) <= 1000),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_group_consolidation_groups_firm
    ON accounting.group_consolidation_groups (firm_id, created_at);
ALTER TABLE accounting.group_consolidation_groups ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.group_consolidation_groups FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS group_consolidation_groups_read ON accounting.group_consolidation_groups;
CREATE POLICY group_consolidation_groups_read ON accounting.group_consolidation_groups
    FOR SELECT TO accounting_app USING (firm_id = accounting.actor_firm());
DROP POLICY IF EXISTS group_consolidation_groups_write ON accounting.group_consolidation_groups;
CREATE POLICY group_consolidation_groups_write ON accounting.group_consolidation_groups
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm())
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.firm_manager(accounting.actor_firm()));
REVOKE ALL ON accounting.group_consolidation_groups FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.group_consolidation_groups TO accounting_app;

CREATE TABLE IF NOT EXISTS accounting.group_consolidation_scopes (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    group_id TEXT NOT NULL REFERENCES accounting.group_consolidation_groups(id),
    version INTEGER NOT NULL CHECK (version >= 1),
    status TEXT NOT NULL CHECK (status IN ('active', 'superseded')),
    note TEXT NOT NULL DEFAULT '' CHECK (char_length(note) <= 1000),
    content_sha256 TEXT NOT NULL CHECK (char_length(content_sha256) = 64),
    supersedes_id TEXT REFERENCES accounting.group_consolidation_scopes(id),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    UNIQUE (firm_id, group_id, version)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_group_consolidation_scopes_active
    ON accounting.group_consolidation_scopes (firm_id, group_id) WHERE status = 'active';
ALTER TABLE accounting.group_consolidation_scopes ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.group_consolidation_scopes FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS group_consolidation_scopes_read ON accounting.group_consolidation_scopes;
CREATE POLICY group_consolidation_scopes_read ON accounting.group_consolidation_scopes
    FOR SELECT TO accounting_app USING (firm_id = accounting.actor_firm());
DROP POLICY IF EXISTS group_consolidation_scopes_write ON accounting.group_consolidation_scopes;
CREATE POLICY group_consolidation_scopes_write ON accounting.group_consolidation_scopes
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm())
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.firm_manager(accounting.actor_firm()));
REVOKE ALL ON accounting.group_consolidation_scopes FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.group_consolidation_scopes TO accounting_app;

CREATE TABLE IF NOT EXISTS accounting.group_consolidation_scope_entities (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    scope_id TEXT NOT NULL REFERENCES accounting.group_consolidation_scopes(id),
    group_id TEXT NOT NULL REFERENCES accounting.group_consolidation_groups(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    parent_company_id TEXT REFERENCES accounting.group_consolidation_scope_entities(id),
    ownership_bp INTEGER NOT NULL CHECK (ownership_bp BETWEEN 1 AND 10000),
    note TEXT NOT NULL DEFAULT '' CHECK (char_length(note) <= 500),
    created_at TEXT NOT NULL,
    UNIQUE (firm_id, scope_id, company_id)
);
CREATE INDEX IF NOT EXISTS idx_group_consolidation_scope_entities_scope
    ON accounting.group_consolidation_scope_entities (firm_id, scope_id);
ALTER TABLE accounting.group_consolidation_scope_entities ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.group_consolidation_scope_entities FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS group_consolidation_scope_entities_read ON accounting.group_consolidation_scope_entities;
CREATE POLICY group_consolidation_scope_entities_read ON accounting.group_consolidation_scope_entities
    FOR SELECT TO accounting_app USING (firm_id = accounting.actor_firm());
DROP POLICY IF EXISTS group_consolidation_scope_entities_write ON accounting.group_consolidation_scope_entities;
CREATE POLICY group_consolidation_scope_entities_write ON accounting.group_consolidation_scope_entities
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm())
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.firm_manager(accounting.actor_firm()));
REVOKE ALL ON accounting.group_consolidation_scope_entities FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.group_consolidation_scope_entities TO accounting_app;

CREATE TABLE IF NOT EXISTS accounting.group_consolidation_mapping_versions (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    target_standard TEXT NOT NULL CHECK (target_standard IN ('enterprise', 'small_enterprise')),
    version INTEGER NOT NULL CHECK (version >= 1),
    status TEXT NOT NULL CHECK (status IN ('active', 'superseded')),
    note TEXT NOT NULL DEFAULT '' CHECK (char_length(note) <= 1000),
    content_sha256 TEXT NOT NULL CHECK (char_length(content_sha256) = 64),
    supersedes_id TEXT REFERENCES accounting.group_consolidation_mapping_versions(id),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    UNIQUE (firm_id, target_standard, version)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_group_consolidation_mapping_active
    ON accounting.group_consolidation_mapping_versions (firm_id, target_standard) WHERE status = 'active';
ALTER TABLE accounting.group_consolidation_mapping_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.group_consolidation_mapping_versions FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS group_consolidation_mapping_versions_read ON accounting.group_consolidation_mapping_versions;
CREATE POLICY group_consolidation_mapping_versions_read ON accounting.group_consolidation_mapping_versions
    FOR SELECT TO accounting_app USING (firm_id = accounting.actor_firm());
DROP POLICY IF EXISTS group_consolidation_mapping_versions_write ON accounting.group_consolidation_mapping_versions;
CREATE POLICY group_consolidation_mapping_versions_write ON accounting.group_consolidation_mapping_versions
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm())
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.firm_manager(accounting.actor_firm()));
REVOKE ALL ON accounting.group_consolidation_mapping_versions FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.group_consolidation_mapping_versions TO accounting_app;

CREATE TABLE IF NOT EXISTS accounting.group_consolidation_mapping_lines (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    mapping_id TEXT NOT NULL REFERENCES accounting.group_consolidation_mapping_versions(id),
    source_standard TEXT NOT NULL CHECK (source_standard IN ('enterprise', 'small_enterprise')),
    source_section TEXT NOT NULL CHECK (source_section IN ('balance_sheet', 'profit_statement')),
    source_code TEXT NOT NULL CHECK (char_length(btrim(source_code)) BETWEEN 1 AND 40),
    source_name TEXT NOT NULL CHECK (char_length(btrim(source_name)) BETWEEN 1 AND 120),
    target_section TEXT NOT NULL CHECK (target_section IN ('asset', 'liability', 'equity', 'income', 'expense')),
    target_code TEXT NOT NULL CHECK (char_length(btrim(target_code)) BETWEEN 1 AND 40),
    target_name TEXT NOT NULL CHECK (char_length(btrim(target_name)) BETWEEN 1 AND 120),
    sign_multiplier INTEGER NOT NULL CHECK (sign_multiplier IN (1, -1)),
    created_at TEXT NOT NULL,
    UNIQUE (firm_id, mapping_id, source_standard, source_section, source_code),
    CHECK (
        (source_section = 'balance_sheet' AND target_section IN ('asset', 'liability', 'equity'))
        OR (source_section = 'profit_statement' AND target_section IN ('income', 'expense'))
    )
);
CREATE INDEX IF NOT EXISTS idx_group_consolidation_mapping_lines_mapping
    ON accounting.group_consolidation_mapping_lines (firm_id, mapping_id);
ALTER TABLE accounting.group_consolidation_mapping_lines ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.group_consolidation_mapping_lines FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS group_consolidation_mapping_lines_read ON accounting.group_consolidation_mapping_lines;
CREATE POLICY group_consolidation_mapping_lines_read ON accounting.group_consolidation_mapping_lines
    FOR SELECT TO accounting_app USING (firm_id = accounting.actor_firm());
DROP POLICY IF EXISTS group_consolidation_mapping_lines_write ON accounting.group_consolidation_mapping_lines;
CREATE POLICY group_consolidation_mapping_lines_write ON accounting.group_consolidation_mapping_lines
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm())
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.firm_manager(accounting.actor_firm()));
REVOKE ALL ON accounting.group_consolidation_mapping_lines FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.group_consolidation_mapping_lines TO accounting_app;

CREATE TABLE IF NOT EXISTS accounting.group_consolidation_adjustments (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    group_id TEXT NOT NULL REFERENCES accounting.group_consolidation_groups(id),
    period TEXT NOT NULL CHECK (period ~ '^[0-9]{4}-[0-9]{2}$'),
    kind TEXT NOT NULL CHECK (kind IN ('cross_standard', 'elimination')),
    description TEXT NOT NULL CHECK (char_length(btrim(description)) BETWEEN 2 AND 500),
    basis_type TEXT NOT NULL CHECK (
        basis_type IN ('policy_mapping', 'intercompany_balance', 'intercompany_transaction', 'other_document')
    ),
    basis_ref TEXT NOT NULL CHECK (char_length(btrim(basis_ref)) BETWEEN 4 AND 120),
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'approved', 'rejected')),
    state_version INTEGER NOT NULL DEFAULT 1 CHECK (state_version >= 1),
    content_sha256 TEXT NOT NULL CHECK (char_length(content_sha256) = 64),
    idempotency_key TEXT NOT NULL CHECK (char_length(idempotency_key) BETWEEN 8 AND 120),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    reviewed_by TEXT REFERENCES accounting.users(id),
    reviewed_at TEXT,
    review_note TEXT NOT NULL DEFAULT '' CHECK (char_length(review_note) <= 1000),
    UNIQUE (firm_id, group_id, period, idempotency_key)
);
CREATE INDEX IF NOT EXISTS idx_group_consolidation_adjustments_scope
    ON accounting.group_consolidation_adjustments (firm_id, group_id, period, status);
ALTER TABLE accounting.group_consolidation_adjustments ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.group_consolidation_adjustments FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS group_consolidation_adjustments_read ON accounting.group_consolidation_adjustments;
CREATE POLICY group_consolidation_adjustments_read ON accounting.group_consolidation_adjustments
    FOR SELECT TO accounting_app USING (firm_id = accounting.actor_firm());
DROP POLICY IF EXISTS group_consolidation_adjustments_write ON accounting.group_consolidation_adjustments;
CREATE POLICY group_consolidation_adjustments_write ON accounting.group_consolidation_adjustments
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm())
    WITH CHECK (firm_id = accounting.actor_firm());
REVOKE ALL ON accounting.group_consolidation_adjustments FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.group_consolidation_adjustments TO accounting_app;

CREATE TABLE IF NOT EXISTS accounting.group_consolidation_adjustment_lines (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    adjustment_id TEXT NOT NULL REFERENCES accounting.group_consolidation_adjustments(id),
    line_no INTEGER NOT NULL CHECK (line_no >= 1),
    statement TEXT NOT NULL CHECK (statement IN ('balance_sheet', 'profit_statement')),
    section TEXT NOT NULL CHECK (section IN ('asset', 'liability', 'equity', 'income', 'expense')),
    line_code TEXT NOT NULL CHECK (char_length(btrim(line_code)) BETWEEN 1 AND 40),
    line_name TEXT NOT NULL CHECK (char_length(btrim(line_name)) BETWEEN 1 AND 120),
    debit_cents INTEGER NOT NULL CHECK (debit_cents >= 0),
    credit_cents INTEGER NOT NULL CHECK (credit_cents >= 0),
    entity_company_id TEXT REFERENCES accounting.companies(id),
    CHECK ((debit_cents > 0 AND credit_cents = 0) OR (credit_cents > 0 AND debit_cents = 0)),
    CHECK (
        (statement = 'balance_sheet' AND section IN ('asset', 'liability', 'equity'))
        OR (statement = 'profit_statement' AND section IN ('income', 'expense'))
    ),
    UNIQUE (adjustment_id, line_no)
);
CREATE INDEX IF NOT EXISTS idx_group_consolidation_adjustment_lines_adjustment
    ON accounting.group_consolidation_adjustment_lines (firm_id, adjustment_id);
ALTER TABLE accounting.group_consolidation_adjustment_lines ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.group_consolidation_adjustment_lines FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS group_consolidation_adjustment_lines_read ON accounting.group_consolidation_adjustment_lines;
CREATE POLICY group_consolidation_adjustment_lines_read ON accounting.group_consolidation_adjustment_lines
    FOR SELECT TO accounting_app USING (firm_id = accounting.actor_firm());
DROP POLICY IF EXISTS group_consolidation_adjustment_lines_write ON accounting.group_consolidation_adjustment_lines;
CREATE POLICY group_consolidation_adjustment_lines_write ON accounting.group_consolidation_adjustment_lines
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm())
    WITH CHECK (firm_id = accounting.actor_firm());
REVOKE ALL ON accounting.group_consolidation_adjustment_lines FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.group_consolidation_adjustment_lines TO accounting_app;

CREATE TABLE IF NOT EXISTS accounting.group_consolidation_adjustment_sources (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    adjustment_id TEXT NOT NULL REFERENCES accounting.group_consolidation_adjustments(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    voucher_id TEXT NOT NULL REFERENCES accounting.vouchers(id),
    note TEXT NOT NULL DEFAULT '' CHECK (char_length(note) <= 500),
    created_at TEXT NOT NULL,
    UNIQUE (adjustment_id, voucher_id)
);
CREATE INDEX IF NOT EXISTS idx_group_consolidation_adjustment_sources_adjustment
    ON accounting.group_consolidation_adjustment_sources (firm_id, adjustment_id);
ALTER TABLE accounting.group_consolidation_adjustment_sources ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.group_consolidation_adjustment_sources FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS group_consolidation_adjustment_sources_read ON accounting.group_consolidation_adjustment_sources;
CREATE POLICY group_consolidation_adjustment_sources_read ON accounting.group_consolidation_adjustment_sources
    FOR SELECT TO accounting_app USING (firm_id = accounting.actor_firm());
DROP POLICY IF EXISTS group_consolidation_adjustment_sources_write ON accounting.group_consolidation_adjustment_sources;
CREATE POLICY group_consolidation_adjustment_sources_write ON accounting.group_consolidation_adjustment_sources
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm())
    WITH CHECK (firm_id = accounting.actor_firm());
REVOKE ALL ON accounting.group_consolidation_adjustment_sources FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.group_consolidation_adjustment_sources TO accounting_app;

CREATE TABLE IF NOT EXISTS accounting.group_consolidation_workpapers (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    group_id TEXT NOT NULL REFERENCES accounting.group_consolidation_groups(id),
    period TEXT NOT NULL CHECK (period ~ '^[0-9]{4}-[0-9]{2}$'),
    version INTEGER NOT NULL CHECK (version >= 1),
    status TEXT NOT NULL CHECK (status IN ('draft', 'reviewed', 'rejected', 'superseded')),
    scope_id TEXT NOT NULL REFERENCES accounting.group_consolidation_scopes(id),
    scope_version INTEGER NOT NULL CHECK (scope_version >= 1),
    scope_sha256 TEXT NOT NULL CHECK (char_length(scope_sha256) = 64),
    mapping_id TEXT REFERENCES accounting.group_consolidation_mapping_versions(id),
    mapping_version INTEGER,
    mapping_sha256 TEXT,
    content_json TEXT NOT NULL CHECK (char_length(content_json) BETWEEN 2 AND 2000000),
    content_sha256 TEXT NOT NULL CHECK (char_length(content_sha256) = 64),
    note TEXT NOT NULL DEFAULT '' CHECK (char_length(note) <= 1000),
    idempotency_key TEXT NOT NULL CHECK (char_length(idempotency_key) BETWEEN 8 AND 120),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    reviewed_by TEXT REFERENCES accounting.users(id),
    reviewed_at TEXT,
    review_note TEXT NOT NULL DEFAULT '' CHECK (char_length(review_note) <= 1000),
    supersedes_id TEXT REFERENCES accounting.group_consolidation_workpapers(id),
    UNIQUE (firm_id, group_id, period, version),
    UNIQUE (firm_id, group_id, period, idempotency_key),
    CHECK (
        (mapping_id IS NULL AND mapping_version IS NULL AND mapping_sha256 IS NULL)
        OR (mapping_id IS NOT NULL AND mapping_version IS NOT NULL
            AND mapping_sha256 IS NOT NULL AND char_length(mapping_sha256) = 64)
    )
);
CREATE INDEX IF NOT EXISTS idx_group_consolidation_workpapers_scope
    ON accounting.group_consolidation_workpapers (firm_id, group_id, period, version DESC);
ALTER TABLE accounting.group_consolidation_workpapers ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.group_consolidation_workpapers FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS group_consolidation_workpapers_read ON accounting.group_consolidation_workpapers;
CREATE POLICY group_consolidation_workpapers_read ON accounting.group_consolidation_workpapers
    FOR SELECT TO accounting_app USING (firm_id = accounting.actor_firm());
DROP POLICY IF EXISTS group_consolidation_workpapers_write ON accounting.group_consolidation_workpapers;
CREATE POLICY group_consolidation_workpapers_write ON accounting.group_consolidation_workpapers
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm())
    WITH CHECK (firm_id = accounting.actor_firm());
REVOKE ALL ON accounting.group_consolidation_workpapers FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.group_consolidation_workpapers TO accounting_app;

CREATE TABLE IF NOT EXISTS accounting.group_consolidation_events (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    group_id TEXT NOT NULL REFERENCES accounting.group_consolidation_groups(id),
    actor_id TEXT NOT NULL REFERENCES accounting.users(id),
    action TEXT NOT NULL CHECK (char_length(action) BETWEEN 3 AND 80),
    object_id TEXT NOT NULL DEFAULT '' CHECK (char_length(object_id) <= 80),
    details_json TEXT NOT NULL DEFAULT '{}' CHECK (char_length(details_json) <= 100000),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_group_consolidation_events_group
    ON accounting.group_consolidation_events (firm_id, group_id, created_at);
ALTER TABLE accounting.group_consolidation_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.group_consolidation_events FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS group_consolidation_events_read ON accounting.group_consolidation_events;
CREATE POLICY group_consolidation_events_read ON accounting.group_consolidation_events
    FOR SELECT TO accounting_app USING (firm_id = accounting.actor_firm());
DROP POLICY IF EXISTS group_consolidation_events_write ON accounting.group_consolidation_events;
CREATE POLICY group_consolidation_events_write ON accounting.group_consolidation_events
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm())
    WITH CHECK (firm_id = accounting.actor_firm());
REVOKE ALL ON accounting.group_consolidation_events FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.group_consolidation_events TO accounting_app;

CREATE OR REPLACE FUNCTION accounting.group_consolidation_groups_guard()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'consolidation groups are never deleted' USING ERRCODE='23514';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'active' THEN
            RAISE EXCEPTION 'consolidation group must start active' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id OR NEW.firm_id IS DISTINCT FROM OLD.firm_id
        OR NEW.name IS DISTINCT FROM OLD.name OR NEW.target_standard IS DISTINCT FROM OLD.target_standard
        OR NEW.reporting_currency IS DISTINCT FROM OLD.reporting_currency
        OR NEW.created_by IS DISTINCT FROM OLD.created_by OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'consolidation group identity is immutable' USING ERRCODE='23514';
    END IF;
    IF NOT (OLD.status = 'active' AND NEW.status IN ('active', 'archived')) THEN
        RAISE EXCEPTION 'consolidation group status transition is not allowed' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.group_consolidation_groups_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS group_consolidation_groups_guard_trg ON accounting.group_consolidation_groups;
CREATE TRIGGER group_consolidation_groups_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.group_consolidation_groups
    FOR EACH ROW EXECUTE FUNCTION accounting.group_consolidation_groups_guard();

CREATE OR REPLACE FUNCTION accounting.group_consolidation_scopes_guard()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'consolidation scopes are never deleted' USING ERRCODE='23514';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'active' THEN
            RAISE EXCEPTION 'consolidation scope must start active' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id OR NEW.firm_id IS DISTINCT FROM OLD.firm_id
        OR NEW.group_id IS DISTINCT FROM OLD.group_id OR NEW.version IS DISTINCT FROM OLD.version
        OR NEW.note IS DISTINCT FROM OLD.note OR NEW.content_sha256 IS DISTINCT FROM OLD.content_sha256
        OR NEW.supersedes_id IS DISTINCT FROM OLD.supersedes_id
        OR NEW.created_by IS DISTINCT FROM OLD.created_by OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'consolidation scope content is immutable' USING ERRCODE='23514';
    END IF;
    IF NOT (OLD.status = 'active' AND NEW.status IN ('active', 'superseded')) THEN
        RAISE EXCEPTION 'consolidation scope status transition is not allowed' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.group_consolidation_scopes_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS group_consolidation_scopes_guard_trg ON accounting.group_consolidation_scopes;
CREATE TRIGGER group_consolidation_scopes_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.group_consolidation_scopes
    FOR EACH ROW EXECUTE FUNCTION accounting.group_consolidation_scopes_guard();

CREATE OR REPLACE FUNCTION accounting.group_consolidation_scope_entities_guard()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'scope entities are never deleted' USING ERRCODE='23514';
    END IF;
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'scope entities are immutable' USING ERRCODE='23514';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.group_consolidation_scopes s
        WHERE s.id = NEW.scope_id AND s.firm_id = NEW.firm_id
          AND s.group_id = NEW.group_id AND s.status = 'active'
    ) THEN
        RAISE EXCEPTION 'scope entity requires an active scope of the group' USING ERRCODE='23514';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.firm_clients fc
        JOIN accounting.companies c ON c.id = fc.company_id AND c.status = 'active'
        WHERE fc.company_id = NEW.company_id AND fc.firm_id = NEW.firm_id AND fc.status = 'active'
    ) THEN
        RAISE EXCEPTION 'scope entity company must belong to the firm' USING ERRCODE='23514';
    END IF;
    IF NEW.parent_company_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM accounting.group_consolidation_scope_entities p
        WHERE p.id = NEW.parent_company_id AND p.scope_id = NEW.scope_id AND p.firm_id = NEW.firm_id
    ) THEN
        RAISE EXCEPTION 'scope entity parent must exist in the same scope' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.group_consolidation_scope_entities_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS group_consolidation_scope_entities_guard_trg ON accounting.group_consolidation_scope_entities;
CREATE TRIGGER group_consolidation_scope_entities_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.group_consolidation_scope_entities
    FOR EACH ROW EXECUTE FUNCTION accounting.group_consolidation_scope_entities_guard();

CREATE OR REPLACE FUNCTION accounting.group_consolidation_mapping_versions_guard()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'mapping versions are never deleted' USING ERRCODE='23514';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'active' THEN
            RAISE EXCEPTION 'mapping version must start active' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id OR NEW.firm_id IS DISTINCT FROM OLD.firm_id
        OR NEW.target_standard IS DISTINCT FROM OLD.target_standard OR NEW.version IS DISTINCT FROM OLD.version
        OR NEW.note IS DISTINCT FROM OLD.note OR NEW.content_sha256 IS DISTINCT FROM OLD.content_sha256
        OR NEW.supersedes_id IS DISTINCT FROM OLD.supersedes_id
        OR NEW.created_by IS DISTINCT FROM OLD.created_by OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'mapping version content is immutable' USING ERRCODE='23514';
    END IF;
    IF NOT (OLD.status = 'active' AND NEW.status IN ('active', 'superseded')) THEN
        RAISE EXCEPTION 'mapping version status transition is not allowed' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.group_consolidation_mapping_versions_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS group_consolidation_mapping_versions_guard_trg ON accounting.group_consolidation_mapping_versions;
CREATE TRIGGER group_consolidation_mapping_versions_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.group_consolidation_mapping_versions
    FOR EACH ROW EXECUTE FUNCTION accounting.group_consolidation_mapping_versions_guard();

CREATE OR REPLACE FUNCTION accounting.group_consolidation_mapping_lines_guard()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'mapping lines are never deleted' USING ERRCODE='23514';
    END IF;
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'mapping lines are immutable' USING ERRCODE='23514';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.group_consolidation_mapping_versions m
        WHERE m.id = NEW.mapping_id AND m.firm_id = NEW.firm_id AND m.status = 'active'
    ) THEN
        RAISE EXCEPTION 'mapping line requires an active mapping version' USING ERRCODE='23514';
    END IF;
    IF EXISTS (
        SELECT 1 FROM accounting.group_consolidation_mapping_versions m
        WHERE m.id = NEW.mapping_id AND m.target_standard = NEW.source_standard
    ) THEN
        RAISE EXCEPTION 'mapping source and target standards must differ' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.group_consolidation_mapping_lines_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS group_consolidation_mapping_lines_guard_trg ON accounting.group_consolidation_mapping_lines;
CREATE TRIGGER group_consolidation_mapping_lines_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.group_consolidation_mapping_lines
    FOR EACH ROW EXECUTE FUNCTION accounting.group_consolidation_mapping_lines_guard();

CREATE OR REPLACE FUNCTION accounting.group_consolidation_adjustments_guard()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    debit_total BIGINT;
    credit_total BIGINT;
    source_count INTEGER;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'consolidation adjustments are never deleted' USING ERRCODE='23514';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'draft' OR NEW.state_version <> 1
            OR NEW.reviewed_by IS NOT NULL OR NEW.reviewed_at IS NOT NULL THEN
            RAISE EXCEPTION 'adjustment must start as draft without review' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id OR NEW.firm_id IS DISTINCT FROM OLD.firm_id
        OR NEW.group_id IS DISTINCT FROM OLD.group_id OR NEW.period IS DISTINCT FROM OLD.period
        OR NEW.kind IS DISTINCT FROM OLD.kind OR NEW.description IS DISTINCT FROM OLD.description
        OR NEW.basis_type IS DISTINCT FROM OLD.basis_type OR NEW.basis_ref IS DISTINCT FROM OLD.basis_ref
        OR NEW.content_sha256 IS DISTINCT FROM OLD.content_sha256
        OR NEW.idempotency_key IS DISTINCT FROM OLD.idempotency_key
        OR NEW.created_by IS DISTINCT FROM OLD.created_by OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'consolidation adjustment content is immutable' USING ERRCODE='23514';
    END IF;
    IF NEW.reviewed_by IS DISTINCT FROM OLD.reviewed_by
        OR NEW.reviewed_at IS DISTINCT FROM OLD.reviewed_at
        OR NEW.review_note IS DISTINCT FROM OLD.review_note
        OR NEW.state_version IS DISTINCT FROM OLD.state_version
        OR NEW.status IS DISTINCT FROM OLD.status THEN
        IF NEW.status = OLD.status THEN
            RAISE EXCEPTION 'review fields may only change with a status transition' USING ERRCODE='23514';
        END IF;
        IF NOT (OLD.status = 'draft' AND NEW.status IN ('approved', 'rejected')) THEN
            RAISE EXCEPTION 'adjustment status transition is not allowed' USING ERRCODE='23514';
        END IF;
        IF NEW.state_version <> OLD.state_version + 1 THEN
            RAISE EXCEPTION 'adjustment state version must advance by one' USING ERRCODE='23514';
        END IF;
        IF NEW.reviewed_by IS NULL OR NEW.reviewed_at IS NULL OR NEW.reviewed_by = OLD.created_by THEN
            RAISE EXCEPTION 'adjustment review requires an independent reviewer and timestamp' USING ERRCODE='23514';
        END IF;
        IF NEW.status = 'approved' THEN
            SELECT COALESCE(SUM(debit_cents), 0), COALESCE(SUM(credit_cents), 0)
              INTO debit_total, credit_total
              FROM accounting.group_consolidation_adjustment_lines WHERE adjustment_id = NEW.id;
            IF debit_total = 0 OR debit_total <> credit_total THEN
                RAISE EXCEPTION 'approved adjustment must have balanced lines' USING ERRCODE='23514';
            END IF;
            SELECT COUNT(*) INTO source_count
              FROM accounting.group_consolidation_adjustment_sources WHERE adjustment_id = NEW.id;
            IF NEW.kind = 'elimination' AND source_count = 0 THEN
                RAISE EXCEPTION 'elimination adjustment requires source vouchers' USING ERRCODE='23514';
            END IF;
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.group_consolidation_adjustments_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS group_consolidation_adjustments_guard_trg ON accounting.group_consolidation_adjustments;
CREATE TRIGGER group_consolidation_adjustments_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.group_consolidation_adjustments
    FOR EACH ROW EXECUTE FUNCTION accounting.group_consolidation_adjustments_guard();

CREATE OR REPLACE FUNCTION accounting.group_consolidation_adjustment_lines_guard()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'adjustment lines are never deleted' USING ERRCODE='23514';
    END IF;
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'adjustment lines are immutable' USING ERRCODE='23514';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.group_consolidation_adjustments a
        WHERE a.id = NEW.adjustment_id AND a.firm_id = NEW.firm_id AND a.status = 'draft'
    ) THEN
        RAISE EXCEPTION 'adjustment line requires a draft adjustment of the firm' USING ERRCODE='23514';
    END IF;
    IF NEW.entity_company_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM accounting.firm_clients fc
        JOIN accounting.companies c ON c.id = fc.company_id AND c.status = 'active'
        WHERE fc.company_id = NEW.entity_company_id AND fc.firm_id = NEW.firm_id AND fc.status = 'active'
    ) THEN
        RAISE EXCEPTION 'adjustment line entity must belong to the firm' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.group_consolidation_adjustment_lines_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS group_consolidation_adjustment_lines_guard_trg ON accounting.group_consolidation_adjustment_lines;
CREATE TRIGGER group_consolidation_adjustment_lines_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.group_consolidation_adjustment_lines
    FOR EACH ROW EXECUTE FUNCTION accounting.group_consolidation_adjustment_lines_guard();

CREATE OR REPLACE FUNCTION accounting.group_consolidation_adjustment_sources_guard()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'adjustment sources are never deleted' USING ERRCODE='23514';
    END IF;
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'adjustment sources are immutable' USING ERRCODE='23514';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.group_consolidation_adjustments a
        WHERE a.id = NEW.adjustment_id AND a.firm_id = NEW.firm_id AND a.status = 'draft'
    ) THEN
        RAISE EXCEPTION 'adjustment source requires a draft adjustment of the firm' USING ERRCODE='23514';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.vouchers v
        WHERE v.id = NEW.voucher_id AND v.firm_id = NEW.firm_id AND v.company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'adjustment source voucher must belong to the company and firm' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.group_consolidation_adjustment_sources_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS group_consolidation_adjustment_sources_guard_trg ON accounting.group_consolidation_adjustment_sources;
CREATE TRIGGER group_consolidation_adjustment_sources_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.group_consolidation_adjustment_sources
    FOR EACH ROW EXECUTE FUNCTION accounting.group_consolidation_adjustment_sources_guard();

CREATE OR REPLACE FUNCTION accounting.group_consolidation_workpapers_guard()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'consolidation workpapers are never deleted' USING ERRCODE='23514';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'draft' OR NEW.reviewed_by IS NOT NULL OR NEW.reviewed_at IS NOT NULL THEN
            RAISE EXCEPTION 'workpaper must start as draft without review' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id OR NEW.firm_id IS DISTINCT FROM OLD.firm_id
        OR NEW.group_id IS DISTINCT FROM OLD.group_id OR NEW.period IS DISTINCT FROM OLD.period
        OR NEW.version IS DISTINCT FROM OLD.version OR NEW.scope_id IS DISTINCT FROM OLD.scope_id
        OR NEW.scope_version IS DISTINCT FROM OLD.scope_version OR NEW.scope_sha256 IS DISTINCT FROM OLD.scope_sha256
        OR NEW.mapping_id IS DISTINCT FROM OLD.mapping_id OR NEW.mapping_version IS DISTINCT FROM OLD.mapping_version
        OR NEW.mapping_sha256 IS DISTINCT FROM OLD.mapping_sha256
        OR NEW.content_json IS DISTINCT FROM OLD.content_json OR NEW.content_sha256 IS DISTINCT FROM OLD.content_sha256
        OR NEW.note IS DISTINCT FROM OLD.note OR NEW.idempotency_key IS DISTINCT FROM OLD.idempotency_key
        OR NEW.created_by IS DISTINCT FROM OLD.created_by OR NEW.created_at IS DISTINCT FROM OLD.created_at
        OR NEW.supersedes_id IS DISTINCT FROM OLD.supersedes_id THEN
        RAISE EXCEPTION 'consolidation workpaper content is immutable' USING ERRCODE='23514';
    END IF;
    IF NEW.reviewed_by IS DISTINCT FROM OLD.reviewed_by OR NEW.reviewed_at IS DISTINCT FROM OLD.reviewed_at
        OR NEW.review_note IS DISTINCT FROM OLD.review_note OR NEW.status IS DISTINCT FROM OLD.status THEN
        IF NOT (
            (OLD.status = 'draft' AND NEW.status IN ('reviewed', 'rejected', 'superseded'))
            OR (OLD.status IN ('reviewed', 'rejected') AND NEW.status = 'superseded')
        ) THEN
            RAISE EXCEPTION 'workpaper status transition is not allowed' USING ERRCODE='23514';
        END IF;
        IF NEW.status IN ('reviewed', 'rejected') AND NEW.status <> OLD.status
            AND (NEW.reviewed_by IS NULL OR NEW.reviewed_at IS NULL OR NEW.reviewed_by = OLD.created_by) THEN
            RAISE EXCEPTION 'workpaper review requires an independent reviewer and timestamp' USING ERRCODE='23514';
        END IF;
        IF NEW.status = OLD.status AND NEW.reviewed_by IS DISTINCT FROM OLD.reviewed_by THEN
            RAISE EXCEPTION 'workpaper review fields may only change with a status transition' USING ERRCODE='23514';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.group_consolidation_workpapers_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS group_consolidation_workpapers_guard_trg ON accounting.group_consolidation_workpapers;
CREATE TRIGGER group_consolidation_workpapers_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.group_consolidation_workpapers
    FOR EACH ROW EXECUTE FUNCTION accounting.group_consolidation_workpapers_guard();

CREATE OR REPLACE FUNCTION accounting.group_consolidation_events_guard()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'consolidation events are append-only' USING ERRCODE='23514';
END;
$$;
REVOKE ALL ON FUNCTION accounting.group_consolidation_events_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS group_consolidation_events_guard_trg ON accounting.group_consolidation_events;
CREATE TRIGGER group_consolidation_events_guard_trg
    BEFORE UPDATE OR DELETE ON accounting.group_consolidation_events
    FOR EACH ROW EXECUTE FUNCTION accounting.group_consolidation_events_guard();
