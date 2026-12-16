-- compatibility: incremental
-- H4: multi-standard group consolidation workpapers.
-- Consolidation is a management view built only from already reviewed source
-- reports and approved, evidence-backed adjustments. It never writes or alters
-- statutory single-entity books. Versioned scopes, mappings, adjustments and
-- workpapers are append-only; reviews require an independent reviewer.
CREATE TABLE IF NOT EXISTS group_consolidation_groups (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    name TEXT NOT NULL CHECK (length(trim(name)) BETWEEN 2 AND 80),
    target_standard TEXT NOT NULL CHECK (target_standard IN ('enterprise', 'small_enterprise')),
    reporting_currency TEXT NOT NULL DEFAULT 'CNY' CHECK (length(reporting_currency) = 3),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'archived')),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 1000),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_group_consolidation_groups_firm
    ON group_consolidation_groups (firm_id, created_at);

CREATE TRIGGER IF NOT EXISTS group_consolidation_groups_insert_guard
BEFORE INSERT ON group_consolidation_groups
WHEN NEW.status <> 'active'
BEGIN
    SELECT RAISE(ABORT, 'consolidation group must start active');
END;
CREATE TRIGGER IF NOT EXISTS group_consolidation_groups_no_delete
BEFORE DELETE ON group_consolidation_groups
BEGIN
    SELECT RAISE(ABORT, 'consolidation groups are never deleted');
END;
CREATE TRIGGER IF NOT EXISTS group_consolidation_groups_content_guard
BEFORE UPDATE OF id, firm_id, name, target_standard, reporting_currency, created_by, created_at
ON group_consolidation_groups
WHEN NEW.id IS NOT OLD.id OR NEW.firm_id IS NOT OLD.firm_id OR NEW.name IS NOT OLD.name
    OR NEW.target_standard IS NOT OLD.target_standard
    OR NEW.reporting_currency IS NOT OLD.reporting_currency
    OR NEW.created_by IS NOT OLD.created_by OR NEW.created_at IS NOT OLD.created_at
BEGIN
    SELECT RAISE(ABORT, 'consolidation group identity is immutable');
END;
CREATE TRIGGER IF NOT EXISTS group_consolidation_groups_status_guard
BEFORE UPDATE OF status ON group_consolidation_groups
WHEN NOT (OLD.status = 'active' AND NEW.status IN ('active', 'archived'))
BEGIN
    SELECT RAISE(ABORT, 'consolidation group status transition is not allowed');
END;

CREATE TABLE IF NOT EXISTS group_consolidation_scopes (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    group_id TEXT NOT NULL REFERENCES group_consolidation_groups(id),
    version INTEGER NOT NULL CHECK (version >= 1),
    status TEXT NOT NULL CHECK (status IN ('active', 'superseded')),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 1000),
    content_sha256 TEXT NOT NULL CHECK (length(content_sha256) = 64),
    supersedes_id TEXT REFERENCES group_consolidation_scopes(id),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    UNIQUE (firm_id, group_id, version)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_group_consolidation_scopes_active
    ON group_consolidation_scopes (firm_id, group_id)
    WHERE status = 'active';

CREATE TRIGGER IF NOT EXISTS group_consolidation_scopes_insert_guard
BEFORE INSERT ON group_consolidation_scopes
WHEN NEW.status <> 'active'
BEGIN
    SELECT RAISE(ABORT, 'consolidation scope must start active');
END;
CREATE TRIGGER IF NOT EXISTS group_consolidation_scopes_no_delete
BEFORE DELETE ON group_consolidation_scopes
BEGIN
    SELECT RAISE(ABORT, 'consolidation scopes are never deleted');
END;
CREATE TRIGGER IF NOT EXISTS group_consolidation_scopes_content_guard
BEFORE UPDATE OF id, firm_id, group_id, version, note, content_sha256, supersedes_id, created_by, created_at
ON group_consolidation_scopes
WHEN NEW.id IS NOT OLD.id OR NEW.firm_id IS NOT OLD.firm_id OR NEW.group_id IS NOT OLD.group_id
    OR NEW.version IS NOT OLD.version OR NEW.note IS NOT OLD.note
    OR NEW.content_sha256 IS NOT OLD.content_sha256
    OR NEW.supersedes_id IS NOT OLD.supersedes_id
    OR NEW.created_by IS NOT OLD.created_by OR NEW.created_at IS NOT OLD.created_at
BEGIN
    SELECT RAISE(ABORT, 'consolidation scope content is immutable');
END;
CREATE TRIGGER IF NOT EXISTS group_consolidation_scopes_status_guard
BEFORE UPDATE OF status ON group_consolidation_scopes
WHEN NOT (OLD.status = 'active' AND NEW.status IN ('active', 'superseded'))
BEGIN
    SELECT RAISE(ABORT, 'consolidation scope status transition is not allowed');
END;

CREATE TABLE IF NOT EXISTS group_consolidation_scope_entities (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    scope_id TEXT NOT NULL REFERENCES group_consolidation_scopes(id),
    group_id TEXT NOT NULL REFERENCES group_consolidation_groups(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    parent_company_id TEXT REFERENCES group_consolidation_scope_entities(id),
    ownership_bp INTEGER NOT NULL CHECK (ownership_bp BETWEEN 1 AND 10000),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 500),
    created_at TEXT NOT NULL,
    UNIQUE (firm_id, scope_id, company_id)
);
CREATE INDEX IF NOT EXISTS idx_group_consolidation_scope_entities_scope
    ON group_consolidation_scope_entities (firm_id, scope_id);

CREATE TRIGGER IF NOT EXISTS group_consolidation_scope_entities_insert_guard
BEFORE INSERT ON group_consolidation_scope_entities
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1 FROM group_consolidation_scopes s
        WHERE s.id = NEW.scope_id AND s.firm_id = NEW.firm_id
          AND s.group_id = NEW.group_id AND s.status = 'active'
    ) THEN RAISE(ABORT, 'scope entity requires an active scope of the group') END;
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1 FROM firm_clients fc
        JOIN companies c ON c.id = fc.company_id AND c.status = 'active'
        WHERE fc.company_id = NEW.company_id AND fc.firm_id = NEW.firm_id AND fc.status = 'active'
    ) THEN RAISE(ABORT, 'scope entity company must belong to the firm') END;
    SELECT CASE WHEN NEW.parent_company_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM group_consolidation_scope_entities p
        WHERE p.id = NEW.parent_company_id AND p.scope_id = NEW.scope_id
          AND p.firm_id = NEW.firm_id
    ) THEN RAISE(ABORT, 'scope entity parent must exist in the same scope') END;
END;
CREATE TRIGGER IF NOT EXISTS group_consolidation_scope_entities_no_update
BEFORE UPDATE ON group_consolidation_scope_entities
BEGIN
    SELECT RAISE(ABORT, 'scope entities are immutable');
END;
CREATE TRIGGER IF NOT EXISTS group_consolidation_scope_entities_no_delete
BEFORE DELETE ON group_consolidation_scope_entities
BEGIN
    SELECT RAISE(ABORT, 'scope entities are never deleted');
END;

CREATE TABLE IF NOT EXISTS group_consolidation_mapping_versions (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    target_standard TEXT NOT NULL CHECK (target_standard IN ('enterprise', 'small_enterprise')),
    version INTEGER NOT NULL CHECK (version >= 1),
    status TEXT NOT NULL CHECK (status IN ('active', 'superseded')),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 1000),
    content_sha256 TEXT NOT NULL CHECK (length(content_sha256) = 64),
    supersedes_id TEXT REFERENCES group_consolidation_mapping_versions(id),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    UNIQUE (firm_id, target_standard, version)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_group_consolidation_mapping_active
    ON group_consolidation_mapping_versions (firm_id, target_standard)
    WHERE status = 'active';

CREATE TRIGGER IF NOT EXISTS group_consolidation_mapping_versions_insert_guard
BEFORE INSERT ON group_consolidation_mapping_versions
WHEN NEW.status <> 'active'
BEGIN
    SELECT RAISE(ABORT, 'mapping version must start active');
END;
CREATE TRIGGER IF NOT EXISTS group_consolidation_mapping_versions_no_delete
BEFORE DELETE ON group_consolidation_mapping_versions
BEGIN
    SELECT RAISE(ABORT, 'mapping versions are never deleted');
END;
CREATE TRIGGER IF NOT EXISTS group_consolidation_mapping_versions_content_guard
BEFORE UPDATE OF id, firm_id, target_standard, version, note, content_sha256, supersedes_id, created_by, created_at
ON group_consolidation_mapping_versions
WHEN NEW.id IS NOT OLD.id OR NEW.firm_id IS NOT OLD.firm_id
    OR NEW.target_standard IS NOT OLD.target_standard OR NEW.version IS NOT OLD.version
    OR NEW.note IS NOT OLD.note OR NEW.content_sha256 IS NOT OLD.content_sha256
    OR NEW.supersedes_id IS NOT OLD.supersedes_id
    OR NEW.created_by IS NOT OLD.created_by OR NEW.created_at IS NOT OLD.created_at
BEGIN
    SELECT RAISE(ABORT, 'mapping version content is immutable');
END;
CREATE TRIGGER IF NOT EXISTS group_consolidation_mapping_versions_status_guard
BEFORE UPDATE OF status ON group_consolidation_mapping_versions
WHEN NOT (OLD.status = 'active' AND NEW.status IN ('active', 'superseded'))
BEGIN
    SELECT RAISE(ABORT, 'mapping version status transition is not allowed');
END;

CREATE TABLE IF NOT EXISTS group_consolidation_mapping_lines (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    mapping_id TEXT NOT NULL REFERENCES group_consolidation_mapping_versions(id),
    source_standard TEXT NOT NULL CHECK (source_standard IN ('enterprise', 'small_enterprise')),
    source_section TEXT NOT NULL CHECK (source_section IN ('balance_sheet', 'profit_statement')),
    source_code TEXT NOT NULL CHECK (length(trim(source_code)) BETWEEN 1 AND 40),
    source_name TEXT NOT NULL CHECK (length(trim(source_name)) BETWEEN 1 AND 120),
    target_section TEXT NOT NULL CHECK (target_section IN ('asset', 'liability', 'equity', 'income', 'expense')),
    target_code TEXT NOT NULL CHECK (length(trim(target_code)) BETWEEN 1 AND 40),
    target_name TEXT NOT NULL CHECK (length(trim(target_name)) BETWEEN 1 AND 120),
    sign_multiplier INTEGER NOT NULL CHECK (sign_multiplier IN (1, -1)),
    created_at TEXT NOT NULL,
    UNIQUE (firm_id, mapping_id, source_standard, source_section, source_code),
    CHECK (
        (source_section = 'balance_sheet' AND target_section IN ('asset', 'liability', 'equity'))
        OR (source_section = 'profit_statement' AND target_section IN ('income', 'expense'))
    )
);
CREATE INDEX IF NOT EXISTS idx_group_consolidation_mapping_lines_mapping
    ON group_consolidation_mapping_lines (firm_id, mapping_id);

CREATE TRIGGER IF NOT EXISTS group_consolidation_mapping_lines_insert_guard
BEFORE INSERT ON group_consolidation_mapping_lines
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1 FROM group_consolidation_mapping_versions m
        WHERE m.id = NEW.mapping_id AND m.firm_id = NEW.firm_id AND m.status = 'active'
    ) THEN RAISE(ABORT, 'mapping line requires an active mapping version') END;
    SELECT CASE WHEN EXISTS (
        SELECT 1 FROM group_consolidation_mapping_versions m
        WHERE m.id = NEW.mapping_id AND m.target_standard = NEW.source_standard
    ) THEN RAISE(ABORT, 'mapping source and target standards must differ') END;
END;
CREATE TRIGGER IF NOT EXISTS group_consolidation_mapping_lines_no_update
BEFORE UPDATE ON group_consolidation_mapping_lines
BEGIN
    SELECT RAISE(ABORT, 'mapping lines are immutable');
END;
CREATE TRIGGER IF NOT EXISTS group_consolidation_mapping_lines_no_delete
BEFORE DELETE ON group_consolidation_mapping_lines
BEGIN
    SELECT RAISE(ABORT, 'mapping lines are never deleted');
END;

CREATE TABLE IF NOT EXISTS group_consolidation_adjustments (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    group_id TEXT NOT NULL REFERENCES group_consolidation_groups(id),
    period TEXT NOT NULL CHECK (period GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    kind TEXT NOT NULL CHECK (kind IN ('cross_standard', 'elimination')),
    description TEXT NOT NULL CHECK (length(trim(description)) BETWEEN 2 AND 500),
    basis_type TEXT NOT NULL CHECK (
        basis_type IN ('policy_mapping', 'intercompany_balance', 'intercompany_transaction', 'other_document')
    ),
    basis_ref TEXT NOT NULL CHECK (length(trim(basis_ref)) BETWEEN 4 AND 120),
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'approved', 'rejected')),
    state_version INTEGER NOT NULL DEFAULT 1 CHECK (state_version >= 1),
    content_sha256 TEXT NOT NULL CHECK (length(content_sha256) = 64),
    idempotency_key TEXT NOT NULL CHECK (length(idempotency_key) BETWEEN 8 AND 120),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    reviewed_by TEXT REFERENCES users(id),
    reviewed_at TEXT,
    review_note TEXT NOT NULL DEFAULT '' CHECK (length(review_note) <= 1000),
    UNIQUE (firm_id, group_id, period, idempotency_key)
);
CREATE INDEX IF NOT EXISTS idx_group_consolidation_adjustments_scope
    ON group_consolidation_adjustments (firm_id, group_id, period, status);

CREATE TRIGGER IF NOT EXISTS group_consolidation_adjustments_insert_guard
BEFORE INSERT ON group_consolidation_adjustments
WHEN NEW.status <> 'draft' OR NEW.state_version <> 1
    OR NEW.reviewed_by IS NOT NULL OR NEW.reviewed_at IS NOT NULL
BEGIN
    SELECT RAISE(ABORT, 'adjustment must start as draft without review');
END;
CREATE TRIGGER IF NOT EXISTS group_consolidation_adjustments_no_delete
BEFORE DELETE ON group_consolidation_adjustments
BEGIN
    SELECT RAISE(ABORT, 'consolidation adjustments are never deleted');
END;
CREATE TRIGGER IF NOT EXISTS group_consolidation_adjustments_content_guard
BEFORE UPDATE OF id, firm_id, group_id, period, kind, description, basis_type, basis_ref,
    content_sha256, idempotency_key, created_by, created_at
ON group_consolidation_adjustments
WHEN NEW.id IS NOT OLD.id OR NEW.firm_id IS NOT OLD.firm_id OR NEW.group_id IS NOT OLD.group_id
    OR NEW.period IS NOT OLD.period OR NEW.kind IS NOT OLD.kind
    OR NEW.description IS NOT OLD.description OR NEW.basis_type IS NOT OLD.basis_type
    OR NEW.basis_ref IS NOT OLD.basis_ref OR NEW.content_sha256 IS NOT OLD.content_sha256
    OR NEW.idempotency_key IS NOT OLD.idempotency_key
    OR NEW.created_by IS NOT OLD.created_by OR NEW.created_at IS NOT OLD.created_at
BEGIN
    SELECT RAISE(ABORT, 'consolidation adjustment content is immutable');
END;
CREATE TRIGGER IF NOT EXISTS group_consolidation_adjustments_status_guard
BEFORE UPDATE OF status, state_version, reviewed_by, reviewed_at, review_note
ON group_consolidation_adjustments
WHEN NEW.reviewed_by IS NOT OLD.reviewed_by OR NEW.reviewed_at IS NOT OLD.reviewed_at
    OR NEW.review_note IS NOT OLD.review_note OR NEW.state_version IS NOT OLD.state_version
    OR NEW.status IS NOT OLD.status
BEGIN
    SELECT CASE WHEN NEW.status = OLD.status THEN
        RAISE(ABORT, 'review fields may only change with a status transition')
    END;
    SELECT CASE WHEN NOT (OLD.status = 'draft' AND NEW.status IN ('approved', 'rejected')) THEN
        RAISE(ABORT, 'adjustment status transition is not allowed')
    END;
    SELECT CASE WHEN NEW.state_version <> OLD.state_version + 1 THEN
        RAISE(ABORT, 'adjustment state version must advance by one')
    END;
    SELECT CASE WHEN NEW.reviewed_by IS NULL OR NEW.reviewed_at IS NULL
        OR NEW.reviewed_by = OLD.created_by THEN
        RAISE(ABORT, 'adjustment review requires an independent reviewer and timestamp')
    END;
    SELECT CASE WHEN NEW.status = 'approved' AND (
        (SELECT COALESCE(SUM(debit_cents), 0) FROM group_consolidation_adjustment_lines WHERE adjustment_id = NEW.id) = 0
        OR (SELECT COALESCE(SUM(debit_cents), 0) FROM group_consolidation_adjustment_lines WHERE adjustment_id = NEW.id)
           <> (SELECT COALESCE(SUM(credit_cents), 0) FROM group_consolidation_adjustment_lines WHERE adjustment_id = NEW.id)
    ) THEN
        RAISE(ABORT, 'approved adjustment must have balanced lines')
    END;
    SELECT CASE WHEN NEW.status = 'approved' AND NEW.kind = 'elimination' AND NOT EXISTS (
        SELECT 1 FROM group_consolidation_adjustment_sources WHERE adjustment_id = NEW.id
    ) THEN
        RAISE(ABORT, 'elimination adjustment requires source vouchers')
    END;
END;

CREATE TABLE IF NOT EXISTS group_consolidation_adjustment_lines (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    adjustment_id TEXT NOT NULL REFERENCES group_consolidation_adjustments(id),
    line_no INTEGER NOT NULL CHECK (line_no >= 1),
    statement TEXT NOT NULL CHECK (statement IN ('balance_sheet', 'profit_statement')),
    section TEXT NOT NULL CHECK (section IN ('asset', 'liability', 'equity', 'income', 'expense')),
    line_code TEXT NOT NULL CHECK (length(trim(line_code)) BETWEEN 1 AND 40),
    line_name TEXT NOT NULL CHECK (length(trim(line_name)) BETWEEN 1 AND 120),
    debit_cents INTEGER NOT NULL CHECK (debit_cents >= 0),
    credit_cents INTEGER NOT NULL CHECK (credit_cents >= 0),
    entity_company_id TEXT REFERENCES companies(id),
    CHECK ((debit_cents > 0 AND credit_cents = 0) OR (credit_cents > 0 AND debit_cents = 0)),
    CHECK (
        (statement = 'balance_sheet' AND section IN ('asset', 'liability', 'equity'))
        OR (statement = 'profit_statement' AND section IN ('income', 'expense'))
    ),
    UNIQUE (adjustment_id, line_no)
);
CREATE INDEX IF NOT EXISTS idx_group_consolidation_adjustment_lines_adjustment
    ON group_consolidation_adjustment_lines (firm_id, adjustment_id);

CREATE TRIGGER IF NOT EXISTS group_consolidation_adjustment_lines_insert_guard
BEFORE INSERT ON group_consolidation_adjustment_lines
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1 FROM group_consolidation_adjustments a
        WHERE a.id = NEW.adjustment_id AND a.firm_id = NEW.firm_id AND a.status = 'draft'
    ) THEN RAISE(ABORT, 'adjustment line requires a draft adjustment of the firm') END;
    SELECT CASE WHEN NEW.entity_company_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM firm_clients fc
        JOIN companies c ON c.id = fc.company_id AND c.status = 'active'
        WHERE fc.company_id = NEW.entity_company_id AND fc.firm_id = NEW.firm_id AND fc.status = 'active'
    ) THEN RAISE(ABORT, 'adjustment line entity must belong to the firm') END;
END;
CREATE TRIGGER IF NOT EXISTS group_consolidation_adjustment_lines_no_update
BEFORE UPDATE ON group_consolidation_adjustment_lines
BEGIN
    SELECT RAISE(ABORT, 'adjustment lines are immutable');
END;
CREATE TRIGGER IF NOT EXISTS group_consolidation_adjustment_lines_no_delete
BEFORE DELETE ON group_consolidation_adjustment_lines
BEGIN
    SELECT RAISE(ABORT, 'adjustment lines are never deleted');
END;

CREATE TABLE IF NOT EXISTS group_consolidation_adjustment_sources (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    adjustment_id TEXT NOT NULL REFERENCES group_consolidation_adjustments(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    voucher_id TEXT NOT NULL REFERENCES vouchers(id),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 500),
    created_at TEXT NOT NULL,
    UNIQUE (adjustment_id, voucher_id)
);
CREATE INDEX IF NOT EXISTS idx_group_consolidation_adjustment_sources_adjustment
    ON group_consolidation_adjustment_sources (firm_id, adjustment_id);

CREATE TRIGGER IF NOT EXISTS group_consolidation_adjustment_sources_insert_guard
BEFORE INSERT ON group_consolidation_adjustment_sources
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1 FROM group_consolidation_adjustments a
        WHERE a.id = NEW.adjustment_id AND a.firm_id = NEW.firm_id AND a.status = 'draft'
    ) THEN RAISE(ABORT, 'adjustment source requires a draft adjustment of the firm') END;
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1 FROM vouchers v
        WHERE v.id = NEW.voucher_id AND v.firm_id = NEW.firm_id
          AND v.company_id = NEW.company_id
    ) THEN RAISE(ABORT, 'adjustment source voucher must belong to the company and firm') END;
END;
CREATE TRIGGER IF NOT EXISTS group_consolidation_adjustment_sources_no_update
BEFORE UPDATE ON group_consolidation_adjustment_sources
BEGIN
    SELECT RAISE(ABORT, 'adjustment sources are immutable');
END;
CREATE TRIGGER IF NOT EXISTS group_consolidation_adjustment_sources_no_delete
BEFORE DELETE ON group_consolidation_adjustment_sources
BEGIN
    SELECT RAISE(ABORT, 'adjustment sources are never deleted');
END;

CREATE TABLE IF NOT EXISTS group_consolidation_workpapers (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    group_id TEXT NOT NULL REFERENCES group_consolidation_groups(id),
    period TEXT NOT NULL CHECK (period GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    version INTEGER NOT NULL CHECK (version >= 1),
    status TEXT NOT NULL CHECK (status IN ('draft', 'reviewed', 'rejected', 'superseded')),
    scope_id TEXT NOT NULL REFERENCES group_consolidation_scopes(id),
    scope_version INTEGER NOT NULL CHECK (scope_version >= 1),
    scope_sha256 TEXT NOT NULL CHECK (length(scope_sha256) = 64),
    mapping_id TEXT REFERENCES group_consolidation_mapping_versions(id),
    mapping_version INTEGER,
    mapping_sha256 TEXT,
    content_json TEXT NOT NULL CHECK (length(content_json) BETWEEN 2 AND 2000000),
    content_sha256 TEXT NOT NULL CHECK (length(content_sha256) = 64),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 1000),
    idempotency_key TEXT NOT NULL CHECK (length(idempotency_key) BETWEEN 8 AND 120),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    reviewed_by TEXT REFERENCES users(id),
    reviewed_at TEXT,
    review_note TEXT NOT NULL DEFAULT '' CHECK (length(review_note) <= 1000),
    supersedes_id TEXT REFERENCES group_consolidation_workpapers(id),
    UNIQUE (firm_id, group_id, period, version),
    UNIQUE (firm_id, group_id, period, idempotency_key),
    CHECK (
        (mapping_id IS NULL AND mapping_version IS NULL AND mapping_sha256 IS NULL)
        OR (mapping_id IS NOT NULL AND mapping_version IS NOT NULL
            AND mapping_sha256 IS NOT NULL AND length(mapping_sha256) = 64)
    )
);
CREATE INDEX IF NOT EXISTS idx_group_consolidation_workpapers_scope
    ON group_consolidation_workpapers (firm_id, group_id, period, version DESC);

CREATE TRIGGER IF NOT EXISTS group_consolidation_workpapers_insert_guard
BEFORE INSERT ON group_consolidation_workpapers
WHEN NEW.status <> 'draft' OR NEW.reviewed_by IS NOT NULL OR NEW.reviewed_at IS NOT NULL
BEGIN
    SELECT RAISE(ABORT, 'workpaper must start as draft without review');
END;
CREATE TRIGGER IF NOT EXISTS group_consolidation_workpapers_no_delete
BEFORE DELETE ON group_consolidation_workpapers
BEGIN
    SELECT RAISE(ABORT, 'consolidation workpapers are never deleted');
END;
CREATE TRIGGER IF NOT EXISTS group_consolidation_workpapers_content_guard
BEFORE UPDATE OF id, firm_id, group_id, period, version, scope_id, scope_version, scope_sha256,
    mapping_id, mapping_version, mapping_sha256, content_json, content_sha256, note,
    idempotency_key, created_by, created_at, supersedes_id
ON group_consolidation_workpapers
WHEN NEW.id IS NOT OLD.id OR NEW.firm_id IS NOT OLD.firm_id OR NEW.group_id IS NOT OLD.group_id
    OR NEW.period IS NOT OLD.period OR NEW.version IS NOT OLD.version
    OR NEW.scope_id IS NOT OLD.scope_id OR NEW.scope_version IS NOT OLD.scope_version
    OR NEW.scope_sha256 IS NOT OLD.scope_sha256
    OR NEW.mapping_id IS NOT OLD.mapping_id OR NEW.mapping_version IS NOT OLD.mapping_version
    OR NEW.mapping_sha256 IS NOT OLD.mapping_sha256
    OR NEW.content_json IS NOT OLD.content_json OR NEW.content_sha256 IS NOT OLD.content_sha256
    OR NEW.note IS NOT OLD.note OR NEW.idempotency_key IS NOT OLD.idempotency_key
    OR NEW.created_by IS NOT OLD.created_by OR NEW.created_at IS NOT OLD.created_at
    OR NEW.supersedes_id IS NOT OLD.supersedes_id
BEGIN
    SELECT RAISE(ABORT, 'consolidation workpaper content is immutable');
END;
CREATE TRIGGER IF NOT EXISTS group_consolidation_workpapers_status_guard
BEFORE UPDATE OF status, reviewed_by, reviewed_at, review_note
ON group_consolidation_workpapers
WHEN NEW.reviewed_by IS NOT OLD.reviewed_by OR NEW.reviewed_at IS NOT OLD.reviewed_at
    OR NEW.review_note IS NOT OLD.review_note OR NEW.status IS NOT OLD.status
BEGIN
    SELECT CASE WHEN NOT (
        (OLD.status = 'draft' AND NEW.status IN ('reviewed', 'rejected', 'superseded'))
        OR (OLD.status IN ('reviewed', 'rejected') AND NEW.status = 'superseded')
    ) THEN RAISE(ABORT, 'workpaper status transition is not allowed') END;
    SELECT CASE WHEN NEW.status IN ('reviewed', 'rejected') AND NEW.status <> OLD.status
        AND (NEW.reviewed_by IS NULL OR NEW.reviewed_at IS NULL OR NEW.reviewed_by = OLD.created_by)
    THEN RAISE(ABORT, 'workpaper review requires an independent reviewer and timestamp') END;
    SELECT CASE WHEN NEW.status = OLD.status AND NEW.reviewed_by IS NOT OLD.reviewed_by
    THEN RAISE(ABORT, 'workpaper review fields may only change with a status transition') END;
END;

CREATE TABLE IF NOT EXISTS group_consolidation_events (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    group_id TEXT NOT NULL REFERENCES group_consolidation_groups(id),
    actor_id TEXT NOT NULL REFERENCES users(id),
    action TEXT NOT NULL CHECK (length(action) BETWEEN 3 AND 80),
    object_id TEXT NOT NULL DEFAULT '' CHECK (length(object_id) <= 80),
    details_json TEXT NOT NULL DEFAULT '{}' CHECK (length(details_json) <= 100000),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_group_consolidation_events_group
    ON group_consolidation_events (firm_id, group_id, created_at);
CREATE TRIGGER IF NOT EXISTS group_consolidation_events_no_update
BEFORE UPDATE ON group_consolidation_events
BEGIN
    SELECT RAISE(ABORT, 'consolidation events are append-only');
END;
CREATE TRIGGER IF NOT EXISTS group_consolidation_events_no_delete
BEFORE DELETE ON group_consolidation_events
BEGIN
    SELECT RAISE(ABORT, 'consolidation events are append-only');
END;
