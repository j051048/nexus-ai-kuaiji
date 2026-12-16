-- compatibility: incremental
-- G1: versioned industry template packs and staged application records.
-- Packs hold declarative configuration only (accounts, document blueprints,
-- accrual dictionaries, tax references, role blueprints, opening lines and
-- reconciliation rule declarations). They never carry executable SQL/scripts
-- and never post journals on their own. Applications record each stage so a
-- second manager must review the pack and confirm the ledger configuration.
CREATE TABLE IF NOT EXISTS industry_template_packs (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    template_key TEXT NOT NULL CHECK (
        length(template_key) BETWEEN 3 AND 50
        AND template_key GLOB '[a-z]*'
        AND template_key NOT GLOB '*[^a-z0-9_]*'
    ),
    version INTEGER NOT NULL CHECK (version >= 1),
    status TEXT NOT NULL CHECK (status IN ('draft', 'submitted', 'published', 'rejected', 'superseded')),
    title TEXT NOT NULL CHECK (length(trim(title)) BETWEEN 2 AND 120),
    summary TEXT NOT NULL CHECK (length(trim(summary)) BETWEEN 2 AND 500),
    data_classification TEXT NOT NULL CHECK (data_classification IN ('synthetic', 'desensitized')),
    authorization_ref TEXT NOT NULL DEFAULT '' CHECK (length(authorization_ref) <= 120),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 1000),
    config_json TEXT NOT NULL CHECK (length(config_json) BETWEEN 2 AND 200000),
    config_sha256 TEXT NOT NULL CHECK (length(config_sha256) = 64),
    supersedes_version INTEGER CHECK (supersedes_version IS NULL OR supersedes_version >= 1),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    submitted_by TEXT REFERENCES users(id),
    submitted_at TEXT,
    reviewed_by TEXT REFERENCES users(id),
    reviewed_at TEXT,
    review_note TEXT NOT NULL DEFAULT '' CHECK (length(review_note) <= 1000),
    UNIQUE (firm_id, template_key, version),
    CHECK (data_classification = 'synthetic' OR length(trim(authorization_ref)) >= 4)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_industry_template_packs_published
    ON industry_template_packs (firm_id, template_key)
    WHERE status = 'published';
CREATE UNIQUE INDEX IF NOT EXISTS uq_industry_template_packs_submitted
    ON industry_template_packs (firm_id, template_key)
    WHERE status = 'submitted';
CREATE INDEX IF NOT EXISTS idx_industry_template_packs_firm
    ON industry_template_packs (firm_id, template_key, version DESC);

CREATE TRIGGER IF NOT EXISTS industry_template_packs_insert_guard
BEFORE INSERT ON industry_template_packs
WHEN NEW.status <> 'draft'
BEGIN
    SELECT RAISE(ABORT, 'industry template packs must start as draft');
END;

CREATE TRIGGER IF NOT EXISTS industry_template_packs_no_delete
BEFORE DELETE ON industry_template_packs
BEGIN
    SELECT RAISE(ABORT, 'industry template packs are never deleted');
END;

CREATE TRIGGER IF NOT EXISTS industry_template_packs_content_guard
BEFORE UPDATE OF id, firm_id, template_key, version, title, summary,
    data_classification, authorization_ref, note, config_json, config_sha256,
    supersedes_version, created_by, created_at
ON industry_template_packs
WHEN NEW.id IS NOT OLD.id OR NEW.firm_id IS NOT OLD.firm_id
    OR NEW.template_key IS NOT OLD.template_key OR NEW.version IS NOT OLD.version
    OR NEW.title IS NOT OLD.title OR NEW.summary IS NOT OLD.summary
    OR NEW.data_classification IS NOT OLD.data_classification
    OR NEW.authorization_ref IS NOT OLD.authorization_ref OR NEW.note IS NOT OLD.note
    OR NEW.config_json IS NOT OLD.config_json OR NEW.config_sha256 IS NOT OLD.config_sha256
    OR NEW.supersedes_version IS NOT OLD.supersedes_version
    OR NEW.created_by IS NOT OLD.created_by OR NEW.created_at IS NOT OLD.created_at
BEGIN
    SELECT RAISE(ABORT, 'industry template pack content is immutable');
END;

CREATE TRIGGER IF NOT EXISTS industry_template_packs_status_guard
BEFORE UPDATE OF status ON industry_template_packs
WHEN NOT (
    (OLD.status = 'draft' AND NEW.status = 'submitted')
    OR (OLD.status = 'submitted' AND NEW.status IN ('published', 'rejected'))
    OR (OLD.status = 'published' AND NEW.status = 'superseded')
)
BEGIN
    SELECT RAISE(ABORT, 'industry template pack status transition is not allowed');
END;

CREATE TRIGGER IF NOT EXISTS industry_template_packs_submit_guard
BEFORE UPDATE OF status ON industry_template_packs
WHEN NEW.status = 'submitted'
    AND (NEW.submitted_by IS NULL OR NEW.submitted_at IS NULL)
BEGIN
    SELECT RAISE(ABORT, 'submitted template pack requires submitter and timestamp');
END;

CREATE TRIGGER IF NOT EXISTS industry_template_packs_review_guard
BEFORE UPDATE OF status ON industry_template_packs
WHEN NEW.status IN ('published', 'rejected')
    AND (NEW.reviewed_by IS NULL OR NEW.reviewed_at IS NULL)
BEGIN
    SELECT RAISE(ABORT, 'reviewed template pack requires reviewer and timestamp');
END;

CREATE TRIGGER IF NOT EXISTS industry_template_packs_review_separation
BEFORE UPDATE OF status ON industry_template_packs
WHEN NEW.status = 'published' AND NEW.reviewed_by = OLD.created_by
BEGIN
    SELECT RAISE(ABORT, 'industry template pack review requires another manager');
END;

CREATE TABLE IF NOT EXISTS industry_template_applications (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    pack_id TEXT NOT NULL REFERENCES industry_template_packs(id),
    template_key TEXT NOT NULL,
    pack_version INTEGER NOT NULL CHECK (pack_version >= 1),
    pack_sha256 TEXT NOT NULL CHECK (length(pack_sha256) = 64),
    status TEXT NOT NULL CHECK (
        status IN ('validated', 'prepared', 'confirmed', 'pilot_passed', 'completed', 'blocked')
    ),
    target_authority TEXT NOT NULL CHECK (target_authority IN ('ours', 'external')),
    idempotency_key TEXT NOT NULL CHECK (length(idempotency_key) BETWEEN 8 AND 120),
    validation_json TEXT NOT NULL DEFAULT '{}' CHECK (length(validation_json) <= 200000),
    prepare_json TEXT NOT NULL DEFAULT '{}' CHECK (length(prepare_json) <= 200000),
    pilot_json TEXT NOT NULL DEFAULT '{}' CHECK (length(pilot_json) <= 200000),
    authority_switch_json TEXT NOT NULL DEFAULT '{}' CHECK (length(authority_switch_json) <= 100000),
    blocked_reason TEXT NOT NULL DEFAULT '' CHECK (length(blocked_reason) <= 1000),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 500),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    prepared_by TEXT REFERENCES users(id),
    prepared_at TEXT,
    confirmed_by TEXT REFERENCES users(id),
    confirmed_at TEXT,
    updated_at TEXT NOT NULL,
    UNIQUE (firm_id, book_id)
);
CREATE INDEX IF NOT EXISTS idx_industry_template_applications_firm
    ON industry_template_applications (firm_id, company_id, created_at);

CREATE TRIGGER IF NOT EXISTS industry_template_applications_insert_guard
BEFORE INSERT ON industry_template_applications
WHEN NEW.status <> 'validated'
    OR NOT EXISTS (
        SELECT 1 FROM industry_template_packs p
        WHERE p.id = NEW.pack_id AND p.firm_id = NEW.firm_id
          AND p.template_key = NEW.template_key AND p.version = NEW.pack_version
          AND p.config_sha256 = NEW.pack_sha256 AND p.status = 'published'
    )
    OR NOT EXISTS (
        SELECT 1 FROM books b
        WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id
          AND b.company_id = NEW.company_id
    )
BEGIN
    SELECT RAISE(ABORT, 'industry template application must start validated against a published pack of its firm');
END;

CREATE TRIGGER IF NOT EXISTS industry_template_applications_no_delete
BEFORE DELETE ON industry_template_applications
BEGIN
    SELECT RAISE(ABORT, 'industry template applications are never deleted');
END;

CREATE TRIGGER IF NOT EXISTS industry_template_applications_identity_guard
BEFORE UPDATE OF id, firm_id, company_id, book_id, pack_id, template_key, pack_version,
    pack_sha256, idempotency_key, created_by, created_at
ON industry_template_applications
WHEN NEW.id IS NOT OLD.id OR NEW.firm_id IS NOT OLD.firm_id
    OR NEW.company_id IS NOT OLD.company_id OR NEW.book_id IS NOT OLD.book_id
    OR NEW.pack_id IS NOT OLD.pack_id OR NEW.template_key IS NOT OLD.template_key
    OR NEW.pack_version IS NOT OLD.pack_version OR NEW.pack_sha256 IS NOT OLD.pack_sha256
    OR NEW.idempotency_key IS NOT OLD.idempotency_key
    OR NEW.created_by IS NOT OLD.created_by OR NEW.created_at IS NOT OLD.created_at
BEGIN
    SELECT RAISE(ABORT, 'industry template application identity is immutable');
END;

CREATE TRIGGER IF NOT EXISTS industry_template_applications_status_guard
BEFORE UPDATE OF status ON industry_template_applications
WHEN NOT (
    (OLD.status = 'validated' AND NEW.status = 'prepared')
    OR (OLD.status = 'prepared' AND NEW.status = 'confirmed')
    OR (OLD.status = 'confirmed' AND NEW.status = 'pilot_passed')
    OR (OLD.status = 'pilot_passed' AND NEW.status IN ('completed', 'blocked'))
    OR (OLD.status = 'blocked' AND NEW.status IN ('completed', 'blocked'))
)
BEGIN
    SELECT RAISE(ABORT, 'industry template application status transition is not allowed');
END;

CREATE TRIGGER IF NOT EXISTS industry_template_applications_prepare_guard
BEFORE UPDATE OF status ON industry_template_applications
WHEN NEW.status = 'prepared'
    AND (NEW.prepared_by IS NULL OR NEW.prepared_at IS NULL)
BEGIN
    SELECT RAISE(ABORT, 'prepared application requires preparer and timestamp');
END;

CREATE TRIGGER IF NOT EXISTS industry_template_applications_confirm_guard
BEFORE UPDATE OF status ON industry_template_applications
WHEN NEW.status = 'confirmed'
    AND (
        NEW.confirmed_by IS NULL OR NEW.confirmed_at IS NULL
        OR NEW.confirmed_by = OLD.created_by OR NEW.confirmed_by = OLD.prepared_by
    )
BEGIN
    SELECT RAISE(ABORT, 'application confirmation requires another manager from create and prepare');
END;
