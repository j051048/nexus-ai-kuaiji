-- compatibility: incremental
-- G1: versioned industry template packs and staged application records.
-- Firm-scoped template packs hold declarative configuration only. Company
-- applications record validated/prepared/confirmed/pilot_passed/completed or
-- blocked stages; confirmation requires another manager. Forced RLS, minimal
-- grants and guard triggers mirror the SQLite forward migration 263.
SET LOCAL search_path=accounting,pg_catalog;

CREATE TABLE IF NOT EXISTS accounting.industry_template_packs (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    template_key TEXT NOT NULL CHECK (
        char_length(template_key) BETWEEN 3 AND 50
        AND template_key ~ '^[a-z][a-z0-9_]*$'
    ),
    version INTEGER NOT NULL CHECK (version >= 1),
    status TEXT NOT NULL CHECK (status IN ('draft', 'submitted', 'published', 'rejected', 'superseded')),
    title TEXT NOT NULL CHECK (char_length(btrim(title)) BETWEEN 2 AND 120),
    summary TEXT NOT NULL CHECK (char_length(btrim(summary)) BETWEEN 2 AND 500),
    data_classification TEXT NOT NULL CHECK (data_classification IN ('synthetic', 'desensitized')),
    authorization_ref TEXT NOT NULL DEFAULT '' CHECK (char_length(authorization_ref) <= 120),
    note TEXT NOT NULL DEFAULT '' CHECK (char_length(note) <= 1000),
    config_json TEXT NOT NULL CHECK (char_length(config_json) BETWEEN 2 AND 200000),
    config_sha256 TEXT NOT NULL CHECK (char_length(config_sha256) = 64),
    supersedes_version INTEGER CHECK (supersedes_version IS NULL OR supersedes_version >= 1),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    submitted_by TEXT REFERENCES accounting.users(id),
    submitted_at TEXT,
    reviewed_by TEXT REFERENCES accounting.users(id),
    reviewed_at TEXT,
    review_note TEXT NOT NULL DEFAULT '' CHECK (char_length(review_note) <= 1000),
    UNIQUE (firm_id, template_key, version),
    CHECK (data_classification = 'synthetic' OR char_length(btrim(authorization_ref)) >= 4)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_industry_template_packs_published
    ON accounting.industry_template_packs (firm_id, template_key)
    WHERE status = 'published';
CREATE UNIQUE INDEX IF NOT EXISTS uq_industry_template_packs_submitted
    ON accounting.industry_template_packs (firm_id, template_key)
    WHERE status = 'submitted';
CREATE INDEX IF NOT EXISTS idx_industry_template_packs_firm
    ON accounting.industry_template_packs (firm_id, template_key, version DESC);

ALTER TABLE accounting.industry_template_packs ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.industry_template_packs FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS industry_template_packs_read ON accounting.industry_template_packs;
CREATE POLICY industry_template_packs_read
    ON accounting.industry_template_packs
    FOR SELECT TO accounting_app
    USING (firm_id = accounting.actor_firm());
DROP POLICY IF EXISTS industry_template_packs_write ON accounting.industry_template_packs;
CREATE POLICY industry_template_packs_write
    ON accounting.industry_template_packs
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm())
    WITH CHECK (
        firm_id = accounting.actor_firm()
        AND accounting.firm_manager(accounting.actor_firm())
    );
REVOKE ALL ON accounting.industry_template_packs
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.industry_template_packs TO accounting_app;

CREATE TABLE IF NOT EXISTS accounting.industry_template_applications (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    pack_id TEXT NOT NULL REFERENCES accounting.industry_template_packs(id),
    template_key TEXT NOT NULL,
    pack_version INTEGER NOT NULL CHECK (pack_version >= 1),
    pack_sha256 TEXT NOT NULL CHECK (char_length(pack_sha256) = 64),
    status TEXT NOT NULL CHECK (
        status IN ('validated', 'prepared', 'confirmed', 'pilot_passed', 'completed', 'blocked')
    ),
    target_authority TEXT NOT NULL CHECK (target_authority IN ('ours', 'external')),
    idempotency_key TEXT NOT NULL CHECK (char_length(idempotency_key) BETWEEN 8 AND 120),
    validation_json TEXT NOT NULL DEFAULT '{}' CHECK (char_length(validation_json) <= 200000),
    prepare_json TEXT NOT NULL DEFAULT '{}' CHECK (char_length(prepare_json) <= 200000),
    pilot_json TEXT NOT NULL DEFAULT '{}' CHECK (char_length(pilot_json) <= 200000),
    authority_switch_json TEXT NOT NULL DEFAULT '{}' CHECK (char_length(authority_switch_json) <= 100000),
    blocked_reason TEXT NOT NULL DEFAULT '' CHECK (char_length(blocked_reason) <= 1000),
    note TEXT NOT NULL DEFAULT '' CHECK (char_length(note) <= 500),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    prepared_by TEXT REFERENCES accounting.users(id),
    prepared_at TEXT,
    confirmed_by TEXT REFERENCES accounting.users(id),
    confirmed_at TEXT,
    updated_at TEXT NOT NULL,
    UNIQUE (firm_id, book_id)
);
CREATE INDEX IF NOT EXISTS idx_industry_template_applications_firm
    ON accounting.industry_template_applications (firm_id, company_id, created_at);

ALTER TABLE accounting.industry_template_applications ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.industry_template_applications FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS industry_template_applications_read ON accounting.industry_template_applications;
CREATE POLICY industry_template_applications_read
    ON accounting.industry_template_applications
    FOR SELECT TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
DROP POLICY IF EXISTS industry_template_applications_write ON accounting.industry_template_applications;
CREATE POLICY industry_template_applications_write
    ON accounting.industry_template_applications
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (
        firm_id = accounting.actor_firm()
        AND accounting.company_visible(company_id)
        AND accounting.firm_manager(accounting.actor_firm())
    );
REVOKE ALL ON accounting.industry_template_applications
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.industry_template_applications TO accounting_app;

CREATE OR REPLACE FUNCTION accounting.industry_template_packs_guard()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'industry template packs are never deleted' USING ERRCODE='23514';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'draft' THEN
            RAISE EXCEPTION 'industry template packs must start as draft' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id
        OR NEW.firm_id IS DISTINCT FROM OLD.firm_id
        OR NEW.template_key IS DISTINCT FROM OLD.template_key
        OR NEW.version IS DISTINCT FROM OLD.version
        OR NEW.title IS DISTINCT FROM OLD.title
        OR NEW.summary IS DISTINCT FROM OLD.summary
        OR NEW.data_classification IS DISTINCT FROM OLD.data_classification
        OR NEW.authorization_ref IS DISTINCT FROM OLD.authorization_ref
        OR NEW.note IS DISTINCT FROM OLD.note
        OR NEW.config_json IS DISTINCT FROM OLD.config_json
        OR NEW.config_sha256 IS DISTINCT FROM OLD.config_sha256
        OR NEW.supersedes_version IS DISTINCT FROM OLD.supersedes_version
        OR NEW.created_by IS DISTINCT FROM OLD.created_by
        OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'industry template pack content is immutable' USING ERRCODE='23514';
    END IF;
    IF NEW.status IS DISTINCT FROM OLD.status THEN
        IF NOT (
            (OLD.status = 'draft' AND NEW.status = 'submitted')
            OR (OLD.status = 'submitted' AND NEW.status IN ('published', 'rejected'))
            OR (OLD.status = 'published' AND NEW.status = 'superseded')
        ) THEN
            RAISE EXCEPTION 'industry template pack status transition is not allowed'
                USING ERRCODE='23514';
        END IF;
        IF NEW.status = 'submitted'
            AND (NEW.submitted_by IS NULL OR NEW.submitted_at IS NULL) THEN
            RAISE EXCEPTION 'submitted template pack requires submitter and timestamp'
                USING ERRCODE='23514';
        END IF;
        IF NEW.status IN ('published', 'rejected')
            AND (NEW.reviewed_by IS NULL OR NEW.reviewed_at IS NULL) THEN
            RAISE EXCEPTION 'reviewed template pack requires reviewer and timestamp'
                USING ERRCODE='23514';
        END IF;
        IF NEW.status = 'published' AND NEW.reviewed_by = OLD.created_by THEN
            RAISE EXCEPTION 'industry template pack review requires another manager'
                USING ERRCODE='23514';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.industry_template_packs_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS industry_template_packs_guard_trg ON accounting.industry_template_packs;
CREATE TRIGGER industry_template_packs_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.industry_template_packs
    FOR EACH ROW EXECUTE FUNCTION accounting.industry_template_packs_guard();

CREATE OR REPLACE FUNCTION accounting.industry_template_applications_guard()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'industry template applications are never deleted' USING ERRCODE='23514';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'validated' THEN
            RAISE EXCEPTION 'industry template application must start validated' USING ERRCODE='23514';
        END IF;
        IF NOT EXISTS (
            SELECT 1 FROM accounting.industry_template_packs p
            WHERE p.id = NEW.pack_id AND p.firm_id = NEW.firm_id
              AND p.template_key = NEW.template_key AND p.version = NEW.pack_version
              AND p.config_sha256 = NEW.pack_sha256 AND p.status = 'published'
        ) THEN
            RAISE EXCEPTION 'industry template application pack must be published in its firm'
                USING ERRCODE='23514';
        END IF;
        IF NOT EXISTS (
            SELECT 1 FROM accounting.books b
            WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id
              AND b.company_id = NEW.company_id
        ) THEN
            RAISE EXCEPTION 'industry template application book must belong to its company'
                USING ERRCODE='23514';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id
        OR NEW.firm_id IS DISTINCT FROM OLD.firm_id
        OR NEW.company_id IS DISTINCT FROM OLD.company_id
        OR NEW.book_id IS DISTINCT FROM OLD.book_id
        OR NEW.pack_id IS DISTINCT FROM OLD.pack_id
        OR NEW.template_key IS DISTINCT FROM OLD.template_key
        OR NEW.pack_version IS DISTINCT FROM OLD.pack_version
        OR NEW.pack_sha256 IS DISTINCT FROM OLD.pack_sha256
        OR NEW.idempotency_key IS DISTINCT FROM OLD.idempotency_key
        OR NEW.created_by IS DISTINCT FROM OLD.created_by
        OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'industry template application identity is immutable'
            USING ERRCODE='23514';
    END IF;
    IF NEW.status IS DISTINCT FROM OLD.status THEN
        IF NOT (
            (OLD.status = 'validated' AND NEW.status = 'prepared')
            OR (OLD.status = 'prepared' AND NEW.status = 'confirmed')
            OR (OLD.status = 'confirmed' AND NEW.status = 'pilot_passed')
            OR (OLD.status = 'pilot_passed' AND NEW.status IN ('completed', 'blocked'))
            OR (OLD.status = 'blocked' AND NEW.status IN ('completed', 'blocked'))
        ) THEN
            RAISE EXCEPTION 'industry template application status transition is not allowed'
                USING ERRCODE='23514';
        END IF;
        IF NEW.status = 'prepared'
            AND (NEW.prepared_by IS NULL OR NEW.prepared_at IS NULL) THEN
            RAISE EXCEPTION 'prepared application requires preparer and timestamp'
                USING ERRCODE='23514';
        END IF;
        IF NEW.status = 'confirmed'
            AND (
                NEW.confirmed_by IS NULL OR NEW.confirmed_at IS NULL
                OR NEW.confirmed_by = OLD.created_by OR NEW.confirmed_by = OLD.prepared_by
            ) THEN
            RAISE EXCEPTION 'application confirmation requires another manager from create and prepare'
                USING ERRCODE='23514';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.industry_template_applications_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS industry_template_applications_guard_trg ON accounting.industry_template_applications;
CREATE TRIGGER industry_template_applications_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.industry_template_applications
    FOR EACH ROW EXECUTE FUNCTION accounting.industry_template_applications_guard();

DROP TRIGGER IF EXISTS industry_template_applications_company_write ON accounting.industry_template_applications;
CREATE TRIGGER industry_template_applications_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.industry_template_applications
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
