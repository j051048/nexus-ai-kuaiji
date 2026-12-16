-- compatibility: incremental
-- F3: agent evaluation sets/versions/runs, deterministic recomputation,
-- independent sampling QA, monthly quality reports and fact-only operations
-- metrics. All tables are firm/company/book scoped with forced RLS, minimal
-- grants and guard triggers. No model calls, no customer data, no automatic
-- permission changes. Historical migrations stay byte-for-byte untouched.
SET LOCAL search_path=accounting,pg_catalog;

-- Evaluation sets --------------------------------------------------------------
CREATE TABLE IF NOT EXISTS accounting.agent_eval_sets (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    name TEXT NOT NULL CHECK (char_length(btrim(name)) BETWEEN 2 AND 120),
    description TEXT NOT NULL DEFAULT '' CHECK (char_length(description) <= 500),
    source TEXT NOT NULL CHECK (source IN ('synthetic', 'redacted_samples')),
    authorization_ref TEXT NOT NULL DEFAULT '' CHECK (char_length(authorization_ref) <= 120),
    idempotency_key TEXT CHECK (
        idempotency_key IS NULL OR char_length(idempotency_key) BETWEEN 8 AND 120
    ),
    request_hash TEXT NOT NULL CHECK (char_length(request_hash) = 64),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    UNIQUE (firm_id, company_id, book_id, name),
    CHECK (source = 'synthetic' OR char_length(btrim(authorization_ref)) >= 4)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_agent_eval_sets_idempotency
    ON accounting.agent_eval_sets (firm_id, company_id, book_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_agent_eval_sets_scope
    ON accounting.agent_eval_sets (firm_id, company_id, book_id, created_at, id);

-- Evaluation set versions (append-only) ---------------------------------------
CREATE TABLE IF NOT EXISTS accounting.agent_eval_set_versions (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    set_id TEXT NOT NULL REFERENCES accounting.agent_eval_sets(id),
    version INTEGER NOT NULL CHECK (version >= 1),
    case_count INTEGER NOT NULL CHECK (case_count BETWEEN 1 AND 200),
    cases_json TEXT NOT NULL CHECK (char_length(cases_json) BETWEEN 2 AND 4000000),
    cases_sha256 TEXT NOT NULL CHECK (char_length(cases_sha256) = 64),
    redaction_json TEXT NOT NULL DEFAULT '{}' CHECK (char_length(redaction_json) <= 20000),
    note TEXT NOT NULL DEFAULT '' CHECK (char_length(note) <= 500),
    idempotency_key TEXT CHECK (
        idempotency_key IS NULL OR char_length(idempotency_key) BETWEEN 8 AND 120
    ),
    request_hash TEXT NOT NULL CHECK (char_length(request_hash) = 64),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    UNIQUE (set_id, version)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_agent_eval_versions_idempotency
    ON accounting.agent_eval_set_versions (firm_id, company_id, book_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_agent_eval_versions_set
    ON accounting.agent_eval_set_versions (set_id, version);

-- Evaluation runs (append-only, deterministic recomputation) -------------------
CREATE TABLE IF NOT EXISTS accounting.agent_eval_runs (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    set_id TEXT NOT NULL REFERENCES accounting.agent_eval_sets(id),
    set_version_id TEXT NOT NULL REFERENCES accounting.agent_eval_set_versions(id),
    set_version INTEGER NOT NULL CHECK (set_version >= 1),
    status TEXT NOT NULL CHECK (status IN ('passed', 'failed', 'insufficient_data')),
    case_count INTEGER NOT NULL CHECK (case_count BETWEEN 1 AND 200),
    accuracy DOUBLE PRECISION CHECK (accuracy IS NULL OR (accuracy >= 0 AND accuracy <= 1)),
    recall DOUBLE PRECISION CHECK (recall IS NULL OR (recall >= 0 AND recall <= 1)),
    false_block_rate DOUBLE PRECISION CHECK (
        false_block_rate IS NULL OR (false_block_rate >= 0 AND false_block_rate <= 1)
    ),
    false_accept_rate DOUBLE PRECISION CHECK (
        false_accept_rate IS NULL OR (false_accept_rate >= 0 AND false_accept_rate <= 1)
    ),
    thresholds_json TEXT NOT NULL DEFAULT '{}' CHECK (char_length(thresholds_json) <= 20000),
    result_json TEXT NOT NULL CHECK (char_length(result_json) BETWEEN 2 AND 6000000),
    result_sha256 TEXT NOT NULL CHECK (char_length(result_sha256) = 64),
    redaction_json TEXT NOT NULL DEFAULT '{}' CHECK (char_length(redaction_json) <= 20000),
    idempotency_key TEXT CHECK (
        idempotency_key IS NULL OR char_length(idempotency_key) BETWEEN 8 AND 120
    ),
    request_hash TEXT NOT NULL CHECK (char_length(request_hash) = 64),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_agent_eval_runs_idempotency
    ON accounting.agent_eval_runs (firm_id, company_id, book_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_agent_eval_runs_scope
    ON accounting.agent_eval_runs (firm_id, company_id, book_id, created_at, id);
CREATE INDEX IF NOT EXISTS idx_agent_eval_runs_book_time
    ON accounting.agent_eval_runs (firm_id, company_id, book_id, status, created_at);

-- Sampling QA batches ----------------------------------------------------------
CREATE TABLE IF NOT EXISTS accounting.agent_quality_batches (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    period TEXT NOT NULL CHECK (period ~ '^[0-9]{4}-[0-1][0-9]$'),
    seed INTEGER NOT NULL DEFAULT 0 CHECK (seed BETWEEN 0 AND 999999),
    sample_size INTEGER NOT NULL CHECK (sample_size BETWEEN 1 AND 100),
    sampled_count INTEGER NOT NULL CHECK (sampled_count >= 0 AND sampled_count <= sample_size),
    population_count INTEGER NOT NULL CHECK (population_count >= 1),
    status TEXT NOT NULL CHECK (status IN ('open', 'completed')),
    redaction_json TEXT NOT NULL DEFAULT '{}' CHECK (char_length(redaction_json) <= 20000),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    completed_at TEXT,
    CHECK (
        (status = 'open' AND completed_at IS NULL)
        OR (status = 'completed' AND completed_at IS NOT NULL)
    )
);
CREATE INDEX IF NOT EXISTS idx_agent_quality_batches_scope
    ON accounting.agent_quality_batches (firm_id, company_id, book_id, period, created_at, id);

CREATE TABLE IF NOT EXISTS accounting.agent_quality_samples (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    batch_id TEXT NOT NULL REFERENCES accounting.agent_quality_batches(id),
    finding_id TEXT NOT NULL REFERENCES accounting.agent_findings(id),
    sequence INTEGER NOT NULL CHECK (sequence >= 1),
    snapshot_json TEXT NOT NULL CHECK (char_length(snapshot_json) BETWEEN 2 AND 60000),
    redaction_json TEXT NOT NULL DEFAULT '{}' CHECK (char_length(redaction_json) <= 20000),
    grade TEXT CHECK (grade IS NULL OR grade IN ('good', 'needs_correction', 'bad')),
    note TEXT NOT NULL DEFAULT '' CHECK (char_length(note) <= 500),
    reviewer_id TEXT REFERENCES accounting.users(id),
    reviewed_at TEXT,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (batch_id, sequence),
    UNIQUE (batch_id, finding_id),
    CHECK (
        (grade IS NULL AND reviewer_id IS NULL AND reviewed_at IS NULL
            AND note = '' AND version = 1)
        OR (grade IS NOT NULL AND reviewer_id IS NOT NULL AND reviewed_at IS NOT NULL
            AND char_length(btrim(note)) >= 2 AND version >= 2)
    )
);
CREATE INDEX IF NOT EXISTS idx_agent_quality_samples_batch
    ON accounting.agent_quality_samples (batch_id, sequence, id);
CREATE INDEX IF NOT EXISTS idx_agent_quality_samples_finding
    ON accounting.agent_quality_samples (finding_id, created_at);

-- Monthly quality reports (append-only, versioned) -----------------------------
CREATE TABLE IF NOT EXISTS accounting.agent_quality_reports (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    period TEXT NOT NULL CHECK (period ~ '^[0-9]{4}-[0-1][0-9]$'),
    version INTEGER NOT NULL CHECK (version >= 1),
    status TEXT NOT NULL CHECK (status IN ('passed', 'failed', 'insufficient_data')),
    thresholds_json TEXT NOT NULL DEFAULT '{}' CHECK (char_length(thresholds_json) <= 20000),
    report_json TEXT NOT NULL CHECK (char_length(report_json) BETWEEN 2 AND 4000000),
    report_sha256 TEXT NOT NULL CHECK (char_length(report_sha256) = 64),
    idempotency_key TEXT CHECK (
        idempotency_key IS NULL OR char_length(idempotency_key) BETWEEN 8 AND 120
    ),
    request_hash TEXT NOT NULL CHECK (char_length(request_hash) = 64),
    generated_by TEXT NOT NULL REFERENCES accounting.users(id),
    generated_at TEXT NOT NULL,
    UNIQUE (firm_id, company_id, book_id, period, version)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_agent_quality_reports_idempotency
    ON accounting.agent_quality_reports (firm_id, company_id, book_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_agent_quality_reports_scope
    ON accounting.agent_quality_reports (firm_id, company_id, book_id, period, generated_at, id);

-- Row level security -----------------------------------------------------------
ALTER TABLE accounting.agent_eval_sets ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.agent_eval_sets FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS agent_eval_sets_tenant ON accounting.agent_eval_sets;
CREATE POLICY agent_eval_sets_tenant
    ON accounting.agent_eval_sets
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.agent_eval_sets
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.agent_eval_sets TO accounting_app;

ALTER TABLE accounting.agent_eval_set_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.agent_eval_set_versions FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS agent_eval_set_versions_tenant ON accounting.agent_eval_set_versions;
CREATE POLICY agent_eval_set_versions_tenant
    ON accounting.agent_eval_set_versions
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.agent_eval_set_versions
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.agent_eval_set_versions TO accounting_app;

ALTER TABLE accounting.agent_eval_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.agent_eval_runs FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS agent_eval_runs_tenant ON accounting.agent_eval_runs;
CREATE POLICY agent_eval_runs_tenant
    ON accounting.agent_eval_runs
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.agent_eval_runs
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.agent_eval_runs TO accounting_app;

ALTER TABLE accounting.agent_quality_batches ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.agent_quality_batches FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS agent_quality_batches_tenant ON accounting.agent_quality_batches;
CREATE POLICY agent_quality_batches_tenant
    ON accounting.agent_quality_batches
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.agent_quality_batches
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.agent_quality_batches TO accounting_app;

ALTER TABLE accounting.agent_quality_samples ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.agent_quality_samples FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS agent_quality_samples_tenant ON accounting.agent_quality_samples;
CREATE POLICY agent_quality_samples_tenant
    ON accounting.agent_quality_samples
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.agent_quality_samples
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.agent_quality_samples TO accounting_app;

ALTER TABLE accounting.agent_quality_reports ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.agent_quality_reports FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS agent_quality_reports_tenant ON accounting.agent_quality_reports;
CREATE POLICY agent_quality_reports_tenant
    ON accounting.agent_quality_reports
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.agent_quality_reports
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.agent_quality_reports TO accounting_app;

-- Guard functions --------------------------------------------------------------
CREATE OR REPLACE FUNCTION accounting.agent_eval_sets_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'agent eval sets are immutable and append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.books b
        WHERE b.id = NEW.book_id
          AND b.firm_id = NEW.firm_id
          AND b.company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'agent eval set book must belong to its company'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.agent_eval_sets_guard() FROM PUBLIC;

DROP TRIGGER IF EXISTS agent_eval_sets_guard_trg ON accounting.agent_eval_sets;
CREATE TRIGGER agent_eval_sets_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.agent_eval_sets
    FOR EACH ROW EXECUTE FUNCTION accounting.agent_eval_sets_guard();

CREATE OR REPLACE FUNCTION accounting.agent_eval_set_versions_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'agent eval set versions are immutable and append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.agent_eval_sets s
        WHERE s.id = NEW.set_id
          AND s.firm_id = NEW.firm_id
          AND s.company_id = NEW.company_id
          AND s.book_id = NEW.book_id
    ) THEN
        RAISE EXCEPTION 'agent eval version must belong to its set scope'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.agent_eval_set_versions_guard() FROM PUBLIC;

DROP TRIGGER IF EXISTS agent_eval_set_versions_guard_trg ON accounting.agent_eval_set_versions;
CREATE TRIGGER agent_eval_set_versions_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.agent_eval_set_versions
    FOR EACH ROW EXECUTE FUNCTION accounting.agent_eval_set_versions_guard();

CREATE OR REPLACE FUNCTION accounting.agent_eval_runs_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'agent eval runs are immutable and append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.agent_eval_set_versions v
        JOIN accounting.agent_eval_sets s ON s.id = v.set_id
        WHERE v.id = NEW.set_version_id
          AND v.set_id = NEW.set_id
          AND v.version = NEW.set_version
          AND s.firm_id = NEW.firm_id
          AND s.company_id = NEW.company_id
          AND s.book_id = NEW.book_id
    ) THEN
        RAISE EXCEPTION 'agent eval run must reference a version of the same set scope'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.agent_eval_runs_guard() FROM PUBLIC;

DROP TRIGGER IF EXISTS agent_eval_runs_guard_trg ON accounting.agent_eval_runs;
CREATE TRIGGER agent_eval_runs_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.agent_eval_runs
    FOR EACH ROW EXECUTE FUNCTION accounting.agent_eval_runs_guard();

CREATE OR REPLACE FUNCTION accounting.agent_quality_batches_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'agent quality batches are append-only'
            USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NOT EXISTS (
            SELECT 1 FROM accounting.books b
            WHERE b.id = NEW.book_id
              AND b.firm_id = NEW.firm_id
              AND b.company_id = NEW.company_id
        ) THEN
            RAISE EXCEPTION 'agent quality batch book must belong to its company'
                USING ERRCODE='55000';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id <> OLD.id
        OR NEW.firm_id <> OLD.firm_id
        OR NEW.company_id <> OLD.company_id
        OR NEW.book_id <> OLD.book_id
        OR NEW.period <> OLD.period
        OR NEW.seed <> OLD.seed
        OR NEW.sample_size <> OLD.sample_size
        OR NEW.sampled_count <> OLD.sampled_count
        OR NEW.population_count <> OLD.population_count
        OR NEW.redaction_json <> OLD.redaction_json
        OR NEW.created_by <> OLD.created_by
        OR NEW.created_at <> OLD.created_at
        OR OLD.status = 'completed'
        OR NEW.status <> 'completed'
    THEN
        RAISE EXCEPTION 'agent quality batch identity is immutable and completion is one-way'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.agent_quality_batches_guard() FROM PUBLIC;

DROP TRIGGER IF EXISTS agent_quality_batches_guard_trg ON accounting.agent_quality_batches;
CREATE TRIGGER agent_quality_batches_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.agent_quality_batches
    FOR EACH ROW EXECUTE FUNCTION accounting.agent_quality_batches_guard();

CREATE OR REPLACE FUNCTION accounting.agent_quality_samples_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'agent quality samples are append-only'
            USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NOT EXISTS (
            SELECT 1 FROM accounting.agent_quality_batches b
            JOIN accounting.agent_findings f ON f.id = NEW.finding_id
            WHERE b.id = NEW.batch_id
              AND b.firm_id = NEW.firm_id
              AND b.company_id = NEW.company_id
              AND b.book_id = NEW.book_id
              AND f.firm_id = NEW.firm_id
              AND f.company_id = NEW.company_id
              AND f.book_id = NEW.book_id
        ) THEN
            RAISE EXCEPTION 'agent quality sample batch and finding must share scope'
                USING ERRCODE='55000';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.grade IS NOT NULL
        OR NEW.grade IS NULL
        OR NEW.id <> OLD.id
        OR NEW.firm_id <> OLD.firm_id
        OR NEW.company_id <> OLD.company_id
        OR NEW.book_id <> OLD.book_id
        OR NEW.batch_id <> OLD.batch_id
        OR NEW.finding_id <> OLD.finding_id
        OR NEW.sequence <> OLD.sequence
        OR NEW.snapshot_json <> OLD.snapshot_json
        OR NEW.created_at <> OLD.created_at
        OR NEW.version <> OLD.version + 1
        OR NEW.reviewer_id IS NULL
        OR NEW.reviewed_at IS NULL
        OR char_length(btrim(NEW.note)) < 2
    THEN
        RAISE EXCEPTION 'agent quality sample allows exactly one independent human grading'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.agent_quality_samples_guard() FROM PUBLIC;

DROP TRIGGER IF EXISTS agent_quality_samples_guard_trg ON accounting.agent_quality_samples;
CREATE TRIGGER agent_quality_samples_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.agent_quality_samples
    FOR EACH ROW EXECUTE FUNCTION accounting.agent_quality_samples_guard();

CREATE OR REPLACE FUNCTION accounting.agent_quality_reports_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'agent quality reports are immutable and append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.books b
        WHERE b.id = NEW.book_id
          AND b.firm_id = NEW.firm_id
          AND b.company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'agent quality report book must belong to its company'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.agent_quality_reports_guard() FROM PUBLIC;

DROP TRIGGER IF EXISTS agent_quality_reports_guard_trg ON accounting.agent_quality_reports;
CREATE TRIGGER agent_quality_reports_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.agent_quality_reports
    FOR EACH ROW EXECUTE FUNCTION accounting.agent_quality_reports_guard();

-- Company write gate -----------------------------------------------------------
DROP TRIGGER IF EXISTS agent_eval_sets_company_write ON accounting.agent_eval_sets;
CREATE TRIGGER agent_eval_sets_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.agent_eval_sets
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS agent_eval_set_versions_company_write ON accounting.agent_eval_set_versions;
CREATE TRIGGER agent_eval_set_versions_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.agent_eval_set_versions
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS agent_eval_runs_company_write ON accounting.agent_eval_runs;
CREATE TRIGGER agent_eval_runs_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.agent_eval_runs
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS agent_quality_batches_company_write ON accounting.agent_quality_batches;
CREATE TRIGGER agent_quality_batches_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.agent_quality_batches
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS agent_quality_samples_company_write ON accounting.agent_quality_samples;
CREATE TRIGGER agent_quality_samples_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.agent_quality_samples
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS agent_quality_reports_company_write ON accounting.agent_quality_reports;
CREATE TRIGGER agent_quality_reports_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.agent_quality_reports
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
