-- compatibility: incremental
-- E1/E4: tax return templates, versioned filing-basis versions, return workpapers,
-- human-registered filing/payment receipts, import batches, recomputable variance
-- runs and the versioned tax policy library with deterministic, citation-only Q&A.
-- Nothing here contacts an e-tax bureau, files a return or pays tax; every external
-- fact is registered by a person (with an independent confirmation) and historical
-- migrations stay byte-for-byte untouched.
SET LOCAL search_path=accounting,pg_catalog;

CREATE TABLE IF NOT EXISTS accounting.tax_return_templates (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    template_key TEXT NOT NULL CHECK (char_length(btrim(template_key)) BETWEEN 2 AND 60),
    tax_kind TEXT NOT NULL CHECK (tax_kind IN ('vat','surtax')),
    version_no INTEGER NOT NULL CHECK (version_no >= 1),
    name TEXT NOT NULL CHECK (char_length(btrim(name)) BETWEEN 2 AND 100),
    effective_from TEXT NOT NULL CHECK (effective_from ~ '^[0-9]{4}-[0-9]{2}$'),
    effective_to TEXT CHECK (effective_to IS NULL OR effective_to ~ '^[0-9]{4}-[0-9]{2}$'),
    total_line_code TEXT NOT NULL CHECK (char_length(btrim(total_line_code)) BETWEEN 1 AND 20),
    lines_json TEXT NOT NULL CHECK (char_length(lines_json) BETWEEN 2 AND 50000),
    citation TEXT NOT NULL CHECK (char_length(btrim(citation)) BETWEEN 3 AND 500),
    reason TEXT NOT NULL CHECK (char_length(btrim(reason)) BETWEEN 3 AND 500),
    fingerprint TEXT NOT NULL CHECK (char_length(fingerprint) = 64),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    UNIQUE (company_id, template_key, version_no),
    CHECK (effective_to IS NULL OR effective_to >= effective_from)
);
CREATE INDEX IF NOT EXISTS idx_tax_return_templates_scope
    ON accounting.tax_return_templates (firm_id, company_id, tax_kind, template_key, version_no);

CREATE TABLE IF NOT EXISTS accounting.tax_basis_versions (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    tax_kind TEXT NOT NULL CHECK (tax_kind IN ('vat','surtax')),
    version_no INTEGER NOT NULL CHECK (version_no >= 1),
    name TEXT NOT NULL CHECK (char_length(btrim(name)) BETWEEN 2 AND 100),
    filing_cycle TEXT NOT NULL CHECK (filing_cycle IN ('monthly','quarterly')),
    template_id TEXT NOT NULL REFERENCES accounting.tax_return_templates(id),
    template_key TEXT NOT NULL,
    template_version_no INTEGER NOT NULL CHECK (template_version_no >= 1),
    template_fingerprint TEXT NOT NULL CHECK (char_length(template_fingerprint) = 64),
    policy_refs_json TEXT NOT NULL CHECK (char_length(policy_refs_json) BETWEEN 2 AND 100000),
    applicable_from TEXT NOT NULL CHECK (applicable_from ~ '^[0-9]{4}-[0-9]{2}$'),
    applicable_to TEXT CHECK (applicable_to IS NULL OR applicable_to ~ '^[0-9]{4}-[0-9]{2}$'),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','closed')),
    reason TEXT NOT NULL CHECK (char_length(btrim(reason)) BETWEEN 3 AND 500),
    fingerprint TEXT NOT NULL CHECK (char_length(fingerprint) = 64),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    closed_by TEXT REFERENCES accounting.users(id),
    closed_at TEXT,
    close_reason TEXT NOT NULL DEFAULT '' CHECK (char_length(close_reason) <= 500),
    UNIQUE (company_id, tax_kind, version_no),
    CHECK (applicable_to IS NULL OR applicable_to >= applicable_from),
    CHECK (
        (status = 'active' AND closed_by IS NULL AND closed_at IS NULL AND close_reason = '')
        OR (status = 'closed' AND closed_by IS NOT NULL AND closed_at IS NOT NULL
            AND char_length(btrim(close_reason)) BETWEEN 2 AND 500 AND applicable_to IS NOT NULL)
    )
);
CREATE INDEX IF NOT EXISTS idx_tax_basis_versions_scope
    ON accounting.tax_basis_versions (firm_id, company_id, tax_kind, status, applicable_from);
CREATE INDEX IF NOT EXISTS idx_tax_basis_versions_book
    ON accounting.tax_basis_versions (book_id, tax_kind, version_no);

CREATE TABLE IF NOT EXISTS accounting.tax_return_runs (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    period TEXT NOT NULL CHECK (period ~ '^[0-9]{4}-[0-9]{2}$'),
    tax_kind TEXT NOT NULL CHECK (tax_kind IN ('vat','surtax')),
    version_no INTEGER NOT NULL CHECK (version_no >= 1),
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','confirmed')),
    profile_id TEXT NOT NULL,
    workpaper_id TEXT NOT NULL REFERENCES accounting.tax_workpapers(id),
    workpaper_version INTEGER NOT NULL CHECK (workpaper_version >= 1),
    workpaper_source_digest TEXT NOT NULL CHECK (char_length(workpaper_source_digest) = 64),
    basis_version_id TEXT NOT NULL REFERENCES accounting.tax_basis_versions(id),
    basis_version_no INTEGER NOT NULL CHECK (basis_version_no >= 1),
    basis_fingerprint TEXT NOT NULL CHECK (char_length(basis_fingerprint) = 64),
    template_id TEXT NOT NULL REFERENCES accounting.tax_return_templates(id),
    template_key TEXT NOT NULL,
    template_version_no INTEGER NOT NULL CHECK (template_version_no >= 1),
    template_fingerprint TEXT NOT NULL CHECK (char_length(template_fingerprint) = 64),
    policy_refs_json TEXT NOT NULL CHECK (char_length(policy_refs_json) BETWEEN 2 AND 100000),
    lines_json TEXT NOT NULL CHECK (char_length(lines_json) BETWEEN 2 AND 400000),
    line_count INTEGER NOT NULL CHECK (line_count >= 1),
    total_line_code TEXT NOT NULL,
    total_cents BIGINT NOT NULL CHECK (total_cents BETWEEN -1000000000000 AND 1000000000000),
    fingerprint TEXT NOT NULL CHECK (char_length(fingerprint) = 64),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    confirmed_by TEXT REFERENCES accounting.users(id),
    confirmed_at TEXT,
    confirm_note TEXT NOT NULL DEFAULT '' CHECK (char_length(confirm_note) <= 500),
    UNIQUE (book_id, period, tax_kind, version_no),
    CHECK (
        (status = 'draft' AND confirmed_by IS NULL AND confirmed_at IS NULL AND confirm_note = '')
        OR (status = 'confirmed' AND confirmed_by IS NOT NULL AND confirmed_at IS NOT NULL
            AND confirmed_by <> created_by)
    )
);
CREATE INDEX IF NOT EXISTS idx_tax_return_runs_scope
    ON accounting.tax_return_runs (firm_id, company_id, book_id, period, tax_kind, version_no);

CREATE TABLE IF NOT EXISTS accounting.tax_receipt_import_batches (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    filename TEXT NOT NULL CHECK (char_length(btrim(filename)) BETWEEN 1 AND 200),
    file_sha256 TEXT NOT NULL CHECK (char_length(file_sha256) = 64),
    idempotency_key TEXT NOT NULL CHECK (char_length(btrim(idempotency_key)) BETWEEN 1 AND 120),
    row_count INTEGER NOT NULL CHECK (row_count >= 0),
    receipt_count INTEGER NOT NULL CHECK (receipt_count >= 0 AND receipt_count <= row_count),
    result_json TEXT NOT NULL CHECK (char_length(result_json) BETWEEN 2 AND 1000000),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    UNIQUE (book_id, idempotency_key)
);
CREATE INDEX IF NOT EXISTS idx_tax_receipt_import_batches_book
    ON accounting.tax_receipt_import_batches (book_id, created_at);

CREATE TABLE IF NOT EXISTS accounting.tax_filing_receipts (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    return_id TEXT NOT NULL REFERENCES accounting.tax_return_runs(id),
    period TEXT NOT NULL CHECK (period ~ '^[0-9]{4}-[0-9]{2}$'),
    tax_kind TEXT NOT NULL CHECK (tax_kind IN ('vat','surtax')),
    return_version_no INTEGER NOT NULL CHECK (return_version_no >= 1),
    return_fingerprint TEXT NOT NULL CHECK (char_length(return_fingerprint) = 64),
    receipt_type TEXT NOT NULL CHECK (receipt_type IN ('filing','payment')),
    external_ref TEXT NOT NULL CHECK (char_length(btrim(external_ref)) BETWEEN 3 AND 100),
    occurred_at TEXT NOT NULL CHECK (occurred_at ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'),
    amount_cents BIGINT NOT NULL CHECK (amount_cents BETWEEN 0 AND 1000000000000),
    note TEXT NOT NULL DEFAULT '' CHECK (char_length(note) <= 300),
    source TEXT NOT NULL CHECK (source IN ('manual','import')),
    import_batch_id TEXT REFERENCES accounting.tax_receipt_import_batches(id),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    UNIQUE (return_id, receipt_type, external_ref)
);
CREATE INDEX IF NOT EXISTS idx_tax_filing_receipts_return
    ON accounting.tax_filing_receipts (return_id, receipt_type, created_at);

CREATE TABLE IF NOT EXISTS accounting.tax_variance_runs (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    period TEXT NOT NULL CHECK (period ~ '^[0-9]{4}-[0-9]{2}$'),
    tax_kind TEXT NOT NULL CHECK (tax_kind IN ('vat','surtax')),
    version_no INTEGER NOT NULL CHECK (version_no >= 1),
    return_id TEXT NOT NULL REFERENCES accounting.tax_return_runs(id),
    return_version_no INTEGER NOT NULL CHECK (return_version_no >= 1),
    return_fingerprint TEXT NOT NULL CHECK (char_length(return_fingerprint) = 64),
    current_workpaper_id TEXT,
    current_workpaper_version INTEGER,
    current_workpaper_source_digest TEXT,
    current_basis_id TEXT,
    current_basis_version_no INTEGER,
    current_template_id TEXT,
    receipts_count INTEGER NOT NULL CHECK (receipts_count >= 0),
    receipts_sha256 TEXT NOT NULL CHECK (char_length(receipts_sha256) = 64),
    lines_json TEXT NOT NULL CHECK (char_length(lines_json) BETWEEN 2 AND 400000),
    differences_json TEXT NOT NULL CHECK (char_length(differences_json) BETWEEN 2 AND 400000),
    difference_count INTEGER NOT NULL CHECK (difference_count >= 0),
    blocking_count INTEGER NOT NULL CHECK (blocking_count >= 0 AND blocking_count <= difference_count),
    status TEXT NOT NULL CHECK (status IN ('clean','differences')),
    content_sha256 TEXT NOT NULL CHECK (char_length(content_sha256) = 64),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    UNIQUE (book_id, period, tax_kind, version_no),
    CHECK ((status = 'clean' AND difference_count = 0) OR (status = 'differences' AND difference_count > 0))
);
CREATE INDEX IF NOT EXISTS idx_tax_variance_runs_scope
    ON accounting.tax_variance_runs (firm_id, company_id, book_id, period, tax_kind, version_no);

CREATE TABLE IF NOT EXISTS accounting.tax_policy_entries (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    kind TEXT NOT NULL CHECK (kind IN ('vat_output','surtax','culture_fee','agriculture_deduction','cit_prepayment','stamp_duty')),
    code TEXT NOT NULL CHECK (char_length(btrim(code)) BETWEEN 2 AND 40),
    name TEXT NOT NULL CHECK (char_length(btrim(name)) BETWEEN 2 AND 100),
    version_no INTEGER NOT NULL CHECK (version_no >= 1),
    rate_bp INTEGER NOT NULL CHECK (rate_bp >= 0 AND rate_bp <= 100000),
    basis TEXT NOT NULL CHECK (char_length(btrim(basis)) BETWEEN 2 AND 200),
    authority TEXT NOT NULL CHECK (char_length(btrim(authority)) BETWEEN 3 AND 200),
    source_ref TEXT NOT NULL DEFAULT '' CHECK (char_length(source_ref) <= 100),
    taxpayer_type TEXT NOT NULL CHECK (taxpayer_type IN ('all','small_scale','general')),
    effective_from TEXT NOT NULL CHECK (effective_from ~ '^[0-9]{4}-[0-9]{2}$'),
    effective_to TEXT CHECK (effective_to IS NULL OR effective_to ~ '^[0-9]{4}-[0-9]{2}$'),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','superseded','retired')),
    note TEXT NOT NULL DEFAULT '' CHECK (char_length(note) <= 500),
    reason TEXT NOT NULL CHECK (char_length(btrim(reason)) BETWEEN 3 AND 500),
    fingerprint TEXT NOT NULL CHECK (char_length(fingerprint) = 64),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    ended_by TEXT REFERENCES accounting.users(id),
    ended_at TEXT,
    UNIQUE (company_id, kind, code, version_no),
    CHECK (effective_to IS NULL OR effective_to >= effective_from),
    CHECK (
        (status = 'active' AND ended_by IS NULL AND ended_at IS NULL)
        OR (status IN ('superseded','retired') AND ended_by IS NOT NULL AND ended_at IS NOT NULL
            AND effective_to IS NOT NULL)
    )
);
CREATE INDEX IF NOT EXISTS idx_tax_policy_entries_scope
    ON accounting.tax_policy_entries (firm_id, company_id, kind, code, status, effective_from);

-- Row level security and grants ------------------------------------------------
ALTER TABLE accounting.tax_return_templates ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.tax_return_templates FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tax_return_templates_tenant ON accounting.tax_return_templates;
CREATE POLICY tax_return_templates_tenant
    ON accounting.tax_return_templates
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.tax_return_templates
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.tax_return_templates TO accounting_app;

ALTER TABLE accounting.tax_basis_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.tax_basis_versions FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tax_basis_versions_tenant ON accounting.tax_basis_versions;
CREATE POLICY tax_basis_versions_tenant
    ON accounting.tax_basis_versions
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.tax_basis_versions
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.tax_basis_versions TO accounting_app;

ALTER TABLE accounting.tax_return_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.tax_return_runs FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tax_return_runs_tenant ON accounting.tax_return_runs;
CREATE POLICY tax_return_runs_tenant
    ON accounting.tax_return_runs
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.tax_return_runs
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.tax_return_runs TO accounting_app;

ALTER TABLE accounting.tax_receipt_import_batches ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.tax_receipt_import_batches FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tax_receipt_import_batches_tenant ON accounting.tax_receipt_import_batches;
CREATE POLICY tax_receipt_import_batches_tenant
    ON accounting.tax_receipt_import_batches
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.tax_receipt_import_batches
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.tax_receipt_import_batches TO accounting_app;

ALTER TABLE accounting.tax_filing_receipts ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.tax_filing_receipts FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tax_filing_receipts_tenant ON accounting.tax_filing_receipts;
CREATE POLICY tax_filing_receipts_tenant
    ON accounting.tax_filing_receipts
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.tax_filing_receipts
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.tax_filing_receipts TO accounting_app;

ALTER TABLE accounting.tax_variance_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.tax_variance_runs FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tax_variance_runs_tenant ON accounting.tax_variance_runs;
CREATE POLICY tax_variance_runs_tenant
    ON accounting.tax_variance_runs
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.tax_variance_runs
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.tax_variance_runs TO accounting_app;

ALTER TABLE accounting.tax_policy_entries ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.tax_policy_entries FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tax_policy_entries_tenant ON accounting.tax_policy_entries;
CREATE POLICY tax_policy_entries_tenant
    ON accounting.tax_policy_entries
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.tax_policy_entries
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.tax_policy_entries TO accounting_app;

-- Guard functions --------------------------------------------------------------
CREATE OR REPLACE FUNCTION accounting.tax_return_templates_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'tax return templates are never deleted'
            USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NOT EXISTS (
            SELECT 1 FROM accounting.firm_clients fc
            WHERE fc.company_id = NEW.company_id AND fc.firm_id = NEW.firm_id
        ) THEN
            RAISE EXCEPTION 'tax return template company scope mismatch'
                USING ERRCODE='55000';
        END IF;
        IF NEW.version_no <> (
            SELECT COALESCE(MAX(version_no), 0) + 1 FROM accounting.tax_return_templates
            WHERE company_id = NEW.company_id AND template_key = NEW.template_key
        ) THEN
            RAISE EXCEPTION 'tax return template must be the next version'
                USING ERRCODE='55000';
        END IF;
        IF (
            SELECT COALESCE(MAX(effective_from), '') FROM accounting.tax_return_templates
            WHERE company_id = NEW.company_id AND template_key = NEW.template_key
        ) >= NEW.effective_from THEN
            RAISE EXCEPTION 'tax return template effective_from must increase'
                USING ERRCODE='55000';
        END IF;
        IF EXISTS (
            SELECT 1 FROM accounting.tax_return_templates t
            WHERE t.company_id = NEW.company_id AND t.template_key = NEW.template_key
              AND (t.effective_to IS NULL OR t.effective_to >= NEW.effective_from)
        ) THEN
            RAISE EXCEPTION 'tax return template versions must not overlap'
                USING ERRCODE='55000';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id
        OR NEW.firm_id IS DISTINCT FROM OLD.firm_id
        OR NEW.company_id IS DISTINCT FROM OLD.company_id
        OR NEW.template_key IS DISTINCT FROM OLD.template_key
        OR NEW.tax_kind IS DISTINCT FROM OLD.tax_kind
        OR NEW.version_no IS DISTINCT FROM OLD.version_no
        OR NEW.name IS DISTINCT FROM OLD.name
        OR NEW.effective_from IS DISTINCT FROM OLD.effective_from
        OR NEW.total_line_code IS DISTINCT FROM OLD.total_line_code
        OR NEW.lines_json IS DISTINCT FROM OLD.lines_json
        OR NEW.citation IS DISTINCT FROM OLD.citation
        OR NEW.reason IS DISTINCT FROM OLD.reason
        OR NEW.fingerprint IS DISTINCT FROM OLD.fingerprint
        OR NEW.created_by IS DISTINCT FROM OLD.created_by
        OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'tax return template identity is immutable'
            USING ERRCODE='55000';
    END IF;
    IF NOT (
        NEW.effective_to IS NOT NULL
        AND NEW.effective_to >= NEW.effective_from
        AND (OLD.effective_to IS NULL OR NEW.effective_to <= OLD.effective_to)
    ) THEN
        RAISE EXCEPTION 'tax return template only narrows effective_to'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.tax_return_templates_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS tax_return_templates_guard_trg ON accounting.tax_return_templates;
CREATE TRIGGER tax_return_templates_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tax_return_templates
    FOR EACH ROW EXECUTE FUNCTION accounting.tax_return_templates_guard();

CREATE OR REPLACE FUNCTION accounting.tax_basis_versions_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'tax basis versions are never deleted'
            USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NOT EXISTS (
            SELECT 1 FROM accounting.firm_clients fc
            WHERE fc.company_id = NEW.company_id AND fc.firm_id = NEW.firm_id
        ) OR NOT EXISTS (
            SELECT 1 FROM accounting.books b
            WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
        ) THEN
            RAISE EXCEPTION 'tax basis version scope mismatch'
                USING ERRCODE='55000';
        END IF;
        IF NOT EXISTS (
            SELECT 1 FROM accounting.tax_return_templates t
            WHERE t.id = NEW.template_id AND t.firm_id = NEW.firm_id
              AND t.company_id = NEW.company_id AND t.tax_kind = NEW.tax_kind
              AND t.template_key = NEW.template_key
              AND t.version_no = NEW.template_version_no
              AND t.fingerprint = NEW.template_fingerprint
              AND t.effective_from <= NEW.applicable_from
              AND (t.effective_to IS NULL OR t.effective_to >= NEW.applicable_from)
        ) THEN
            RAISE EXCEPTION 'tax basis version must reference an effective template version'
                USING ERRCODE='55000';
        END IF;
        IF NEW.status <> 'active' OR NEW.closed_by IS NOT NULL OR NEW.closed_at IS NOT NULL
            OR NEW.close_reason <> '' THEN
            RAISE EXCEPTION 'tax basis version must be inserted active'
                USING ERRCODE='55000';
        END IF;
        IF NEW.version_no <> (
            SELECT COALESCE(MAX(version_no), 0) + 1 FROM accounting.tax_basis_versions
            WHERE company_id = NEW.company_id AND tax_kind = NEW.tax_kind
        ) THEN
            RAISE EXCEPTION 'tax basis version must be the next version'
                USING ERRCODE='55000';
        END IF;
        IF (
            SELECT COALESCE(MAX(applicable_from), '') FROM accounting.tax_basis_versions
            WHERE company_id = NEW.company_id AND tax_kind = NEW.tax_kind
        ) >= NEW.applicable_from THEN
            RAISE EXCEPTION 'tax basis applicable_from must increase'
                USING ERRCODE='55000';
        END IF;
        IF EXISTS (
            SELECT 1 FROM accounting.tax_basis_versions v
            WHERE v.company_id = NEW.company_id AND v.tax_kind = NEW.tax_kind
              AND v.status = 'active'
        ) THEN
            RAISE EXCEPTION 'tax basis already has an active version'
                USING ERRCODE='55000';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.status <> 'active' OR NEW.status <> 'closed'
        OR NEW.id IS DISTINCT FROM OLD.id
        OR NEW.firm_id IS DISTINCT FROM OLD.firm_id
        OR NEW.company_id IS DISTINCT FROM OLD.company_id
        OR NEW.book_id IS DISTINCT FROM OLD.book_id
        OR NEW.tax_kind IS DISTINCT FROM OLD.tax_kind
        OR NEW.version_no IS DISTINCT FROM OLD.version_no
        OR NEW.name IS DISTINCT FROM OLD.name
        OR NEW.filing_cycle IS DISTINCT FROM OLD.filing_cycle
        OR NEW.template_id IS DISTINCT FROM OLD.template_id
        OR NEW.template_key IS DISTINCT FROM OLD.template_key
        OR NEW.template_version_no IS DISTINCT FROM OLD.template_version_no
        OR NEW.template_fingerprint IS DISTINCT FROM OLD.template_fingerprint
        OR NEW.policy_refs_json IS DISTINCT FROM OLD.policy_refs_json
        OR NEW.applicable_from IS DISTINCT FROM OLD.applicable_from
        OR NEW.reason IS DISTINCT FROM OLD.reason
        OR NEW.fingerprint IS DISTINCT FROM OLD.fingerprint
        OR NEW.created_by IS DISTINCT FROM OLD.created_by
        OR NEW.created_at IS DISTINCT FROM OLD.created_at
        OR NEW.closed_by IS NULL OR NEW.closed_at IS NULL
        OR char_length(btrim(NEW.close_reason)) NOT BETWEEN 2 AND 500
        OR NEW.applicable_to IS NULL
        OR NEW.applicable_to < NEW.applicable_from
        OR (OLD.applicable_to IS NOT NULL AND NEW.applicable_to > OLD.applicable_to) THEN
        RAISE EXCEPTION 'tax basis version can only be closed once'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.tax_basis_versions_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS tax_basis_versions_guard_trg ON accounting.tax_basis_versions;
CREATE TRIGGER tax_basis_versions_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tax_basis_versions
    FOR EACH ROW EXECUTE FUNCTION accounting.tax_basis_versions_guard();

CREATE OR REPLACE FUNCTION accounting.tax_return_runs_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'tax returns are never deleted'
            USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NOT EXISTS (
            SELECT 1 FROM accounting.books b
            WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
        ) THEN
            RAISE EXCEPTION 'tax return book scope mismatch'
                USING ERRCODE='55000';
        END IF;
        IF NEW.status <> 'draft' OR NEW.confirmed_by IS NOT NULL
            OR NEW.confirmed_at IS NOT NULL OR NEW.confirm_note <> '' THEN
            RAISE EXCEPTION 'tax return must be inserted as draft'
                USING ERRCODE='55000';
        END IF;
        IF NEW.version_no <> (
            SELECT COALESCE(MAX(version_no), 0) + 1 FROM accounting.tax_return_runs
            WHERE book_id = NEW.book_id AND period = NEW.period AND tax_kind = NEW.tax_kind
        ) THEN
            RAISE EXCEPTION 'tax return must be the next version'
                USING ERRCODE='55000';
        END IF;
        IF NOT EXISTS (
            SELECT 1 FROM accounting.tax_workpapers w
            WHERE w.id = NEW.workpaper_id AND w.firm_id = NEW.firm_id
              AND w.company_id = NEW.company_id AND w.book_id = NEW.book_id
              AND w.period = NEW.period AND w.version = NEW.workpaper_version
              AND w.status = 'reviewed' AND w.profile_id = NEW.profile_id
              AND w.source_digest = NEW.workpaper_source_digest
        ) THEN
            RAISE EXCEPTION 'tax return must reference its reviewed workpaper version'
                USING ERRCODE='55000';
        END IF;
        IF NOT EXISTS (
            SELECT 1 FROM accounting.tax_basis_versions v
            WHERE v.id = NEW.basis_version_id AND v.firm_id = NEW.firm_id
              AND v.company_id = NEW.company_id AND v.book_id = NEW.book_id
              AND v.tax_kind = NEW.tax_kind AND v.version_no = NEW.basis_version_no
              AND v.fingerprint = NEW.basis_fingerprint AND v.status = 'active'
              AND v.applicable_from <= NEW.period
              AND (v.applicable_to IS NULL OR v.applicable_to >= NEW.period)
        ) THEN
            RAISE EXCEPTION 'tax return must reference the active basis version for its period'
                USING ERRCODE='55000';
        END IF;
        IF NOT EXISTS (
            SELECT 1 FROM accounting.tax_return_templates t
            WHERE t.id = NEW.template_id AND t.firm_id = NEW.firm_id
              AND t.company_id = NEW.company_id AND t.tax_kind = NEW.tax_kind
              AND t.template_key = NEW.template_key
              AND t.version_no = NEW.template_version_no
              AND t.fingerprint = NEW.template_fingerprint
              AND t.effective_from <= NEW.period
              AND (t.effective_to IS NULL OR t.effective_to >= NEW.period)
        ) THEN
            RAISE EXCEPTION 'tax return must reference the effective template version'
                USING ERRCODE='55000';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id
        OR NEW.firm_id IS DISTINCT FROM OLD.firm_id
        OR NEW.company_id IS DISTINCT FROM OLD.company_id
        OR NEW.book_id IS DISTINCT FROM OLD.book_id
        OR NEW.period IS DISTINCT FROM OLD.period
        OR NEW.tax_kind IS DISTINCT FROM OLD.tax_kind
        OR NEW.version_no IS DISTINCT FROM OLD.version_no
        OR NEW.profile_id IS DISTINCT FROM OLD.profile_id
        OR NEW.workpaper_id IS DISTINCT FROM OLD.workpaper_id
        OR NEW.workpaper_version IS DISTINCT FROM OLD.workpaper_version
        OR NEW.workpaper_source_digest IS DISTINCT FROM OLD.workpaper_source_digest
        OR NEW.basis_version_id IS DISTINCT FROM OLD.basis_version_id
        OR NEW.basis_version_no IS DISTINCT FROM OLD.basis_version_no
        OR NEW.basis_fingerprint IS DISTINCT FROM OLD.basis_fingerprint
        OR NEW.template_id IS DISTINCT FROM OLD.template_id
        OR NEW.template_key IS DISTINCT FROM OLD.template_key
        OR NEW.template_version_no IS DISTINCT FROM OLD.template_version_no
        OR NEW.template_fingerprint IS DISTINCT FROM OLD.template_fingerprint
        OR NEW.policy_refs_json IS DISTINCT FROM OLD.policy_refs_json
        OR NEW.lines_json IS DISTINCT FROM OLD.lines_json
        OR NEW.line_count IS DISTINCT FROM OLD.line_count
        OR NEW.total_line_code IS DISTINCT FROM OLD.total_line_code
        OR NEW.total_cents IS DISTINCT FROM OLD.total_cents
        OR NEW.fingerprint IS DISTINCT FROM OLD.fingerprint
        OR NEW.created_by IS DISTINCT FROM OLD.created_by
        OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'tax return identity and content are immutable'
            USING ERRCODE='55000';
    END IF;
    IF NOT (
        OLD.status = 'draft' AND NEW.status = 'confirmed'
        AND NEW.confirmed_by IS NOT NULL AND NEW.confirmed_at IS NOT NULL
        AND NEW.confirmed_by <> OLD.created_by
    ) THEN
        RAISE EXCEPTION 'tax return confirmation requires an independent reviewer'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.tax_return_runs_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS tax_return_runs_guard_trg ON accounting.tax_return_runs;
CREATE TRIGGER tax_return_runs_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tax_return_runs
    FOR EACH ROW EXECUTE FUNCTION accounting.tax_return_runs_guard();

CREATE OR REPLACE FUNCTION accounting.tax_receipt_import_batches_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'tax receipt import batches are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.books b
        WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'tax receipt import batch book scope mismatch'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.tax_receipt_import_batches_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS tax_receipt_import_batches_guard_trg ON accounting.tax_receipt_import_batches;
CREATE TRIGGER tax_receipt_import_batches_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tax_receipt_import_batches
    FOR EACH ROW EXECUTE FUNCTION accounting.tax_receipt_import_batches_guard();

CREATE OR REPLACE FUNCTION accounting.tax_filing_receipts_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'tax filing receipts are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.books b
        WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'tax receipt book scope mismatch'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.tax_return_runs r
        WHERE r.id = NEW.return_id AND r.firm_id = NEW.firm_id
          AND r.company_id = NEW.company_id AND r.book_id = NEW.book_id
          AND r.period = NEW.period AND r.tax_kind = NEW.tax_kind
          AND r.version_no = NEW.return_version_no
          AND r.fingerprint = NEW.return_fingerprint AND r.status = 'confirmed'
    ) THEN
        RAISE EXCEPTION 'tax receipt must bind to its confirmed return'
            USING ERRCODE='55000';
    END IF;
    IF NEW.import_batch_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM accounting.tax_receipt_import_batches b
        WHERE b.id = NEW.import_batch_id AND b.firm_id = NEW.firm_id
          AND b.company_id = NEW.company_id AND b.book_id = NEW.book_id
    ) THEN
        RAISE EXCEPTION 'tax receipt import batch scope mismatch'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.tax_filing_receipts_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS tax_filing_receipts_guard_trg ON accounting.tax_filing_receipts;
CREATE TRIGGER tax_filing_receipts_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tax_filing_receipts
    FOR EACH ROW EXECUTE FUNCTION accounting.tax_filing_receipts_guard();

CREATE OR REPLACE FUNCTION accounting.tax_variance_runs_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'tax variance runs are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.books b
        WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'tax variance run book scope mismatch'
            USING ERRCODE='55000';
    END IF;
    IF NEW.version_no <> (
        SELECT COALESCE(MAX(version_no), 0) + 1 FROM accounting.tax_variance_runs
        WHERE book_id = NEW.book_id AND period = NEW.period AND tax_kind = NEW.tax_kind
    ) THEN
        RAISE EXCEPTION 'tax variance run must be the next version'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.tax_return_runs r
        WHERE r.id = NEW.return_id AND r.firm_id = NEW.firm_id
          AND r.company_id = NEW.company_id AND r.book_id = NEW.book_id
          AND r.period = NEW.period AND r.tax_kind = NEW.tax_kind
          AND r.version_no = NEW.return_version_no
          AND r.fingerprint = NEW.return_fingerprint AND r.status = 'confirmed'
    ) THEN
        RAISE EXCEPTION 'tax variance run must bind to a confirmed return'
            USING ERRCODE='55000';
    END IF;
    IF NEW.current_basis_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM accounting.tax_basis_versions v
        WHERE v.id = NEW.current_basis_id AND v.firm_id = NEW.firm_id
          AND v.company_id = NEW.company_id AND v.tax_kind = NEW.tax_kind
    ) THEN
        RAISE EXCEPTION 'tax variance run basis reference mismatch'
            USING ERRCODE='55000';
    END IF;
    IF NEW.current_template_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM accounting.tax_return_templates t
        WHERE t.id = NEW.current_template_id AND t.firm_id = NEW.firm_id
          AND t.company_id = NEW.company_id AND t.tax_kind = NEW.tax_kind
    ) THEN
        RAISE EXCEPTION 'tax variance run template reference mismatch'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.tax_variance_runs_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS tax_variance_runs_guard_trg ON accounting.tax_variance_runs;
CREATE TRIGGER tax_variance_runs_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tax_variance_runs
    FOR EACH ROW EXECUTE FUNCTION accounting.tax_variance_runs_guard();

CREATE OR REPLACE FUNCTION accounting.tax_policy_entries_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'tax policy entries are never deleted'
            USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NOT EXISTS (
            SELECT 1 FROM accounting.firm_clients fc
            WHERE fc.company_id = NEW.company_id AND fc.firm_id = NEW.firm_id
        ) THEN
            RAISE EXCEPTION 'tax policy entry company scope mismatch'
                USING ERRCODE='55000';
        END IF;
        IF NEW.status <> 'active' OR NEW.ended_by IS NOT NULL OR NEW.ended_at IS NOT NULL THEN
            RAISE EXCEPTION 'tax policy entry must be inserted active'
                USING ERRCODE='55000';
        END IF;
        IF NEW.version_no <> (
            SELECT COALESCE(MAX(version_no), 0) + 1 FROM accounting.tax_policy_entries
            WHERE company_id = NEW.company_id AND kind = NEW.kind AND code = NEW.code
        ) THEN
            RAISE EXCEPTION 'tax policy entry must be the next version'
                USING ERRCODE='55000';
        END IF;
        IF (
            SELECT COALESCE(MAX(effective_from), '') FROM accounting.tax_policy_entries
            WHERE company_id = NEW.company_id AND kind = NEW.kind AND code = NEW.code
        ) >= NEW.effective_from THEN
            RAISE EXCEPTION 'tax policy effective_from must increase'
                USING ERRCODE='55000';
        END IF;
        IF EXISTS (
            SELECT 1 FROM accounting.tax_policy_entries e
            WHERE e.company_id = NEW.company_id AND e.kind = NEW.kind AND e.code = NEW.code
              AND e.status = 'active'
        ) THEN
            RAISE EXCEPTION 'tax policy entry already has an active version'
                USING ERRCODE='55000';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.status <> 'active'
        OR NEW.status NOT IN ('superseded','retired')
        OR NEW.id IS DISTINCT FROM OLD.id
        OR NEW.firm_id IS DISTINCT FROM OLD.firm_id
        OR NEW.company_id IS DISTINCT FROM OLD.company_id
        OR NEW.kind IS DISTINCT FROM OLD.kind
        OR NEW.code IS DISTINCT FROM OLD.code
        OR NEW.name IS DISTINCT FROM OLD.name
        OR NEW.version_no IS DISTINCT FROM OLD.version_no
        OR NEW.rate_bp IS DISTINCT FROM OLD.rate_bp
        OR NEW.basis IS DISTINCT FROM OLD.basis
        OR NEW.authority IS DISTINCT FROM OLD.authority
        OR NEW.source_ref IS DISTINCT FROM OLD.source_ref
        OR NEW.taxpayer_type IS DISTINCT FROM OLD.taxpayer_type
        OR NEW.effective_from IS DISTINCT FROM OLD.effective_from
        OR NEW.note IS DISTINCT FROM OLD.note
        OR NEW.reason IS DISTINCT FROM OLD.reason
        OR NEW.fingerprint IS DISTINCT FROM OLD.fingerprint
        OR NEW.created_by IS DISTINCT FROM OLD.created_by
        OR NEW.created_at IS DISTINCT FROM OLD.created_at
        OR NEW.ended_by IS NULL OR NEW.ended_at IS NULL
        OR NEW.effective_to IS NULL
        OR NEW.effective_to < NEW.effective_from
        OR (OLD.effective_to IS NOT NULL AND NEW.effective_to > OLD.effective_to) THEN
        RAISE EXCEPTION 'tax policy entry can only be superseded or retired once'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.tax_policy_entries_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS tax_policy_entries_guard_trg ON accounting.tax_policy_entries;
CREATE TRIGGER tax_policy_entries_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tax_policy_entries
    FOR EACH ROW EXECUTE FUNCTION accounting.tax_policy_entries_guard();

-- Company write gate triggers --------------------------------------------------
DROP TRIGGER IF EXISTS tax_return_templates_company_write ON accounting.tax_return_templates;
CREATE TRIGGER tax_return_templates_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tax_return_templates
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS tax_basis_versions_company_write ON accounting.tax_basis_versions;
CREATE TRIGGER tax_basis_versions_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tax_basis_versions
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS tax_return_runs_company_write ON accounting.tax_return_runs;
CREATE TRIGGER tax_return_runs_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tax_return_runs
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS tax_receipt_import_batches_company_write ON accounting.tax_receipt_import_batches;
CREATE TRIGGER tax_receipt_import_batches_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tax_receipt_import_batches
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS tax_filing_receipts_company_write ON accounting.tax_filing_receipts;
CREATE TRIGGER tax_filing_receipts_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tax_filing_receipts
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS tax_variance_runs_company_write ON accounting.tax_variance_runs;
CREATE TRIGGER tax_variance_runs_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tax_variance_runs
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS tax_policy_entries_company_write ON accounting.tax_policy_entries;
CREATE TRIGGER tax_policy_entries_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tax_policy_entries
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
