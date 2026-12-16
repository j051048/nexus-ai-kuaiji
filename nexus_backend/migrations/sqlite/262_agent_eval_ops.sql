-- compatibility: incremental
-- F3: agent evaluation sets/versions/runs, sampling QA batches/samples,
-- monthly quality reports. All tables are firm/company/book scoped and
-- append-only where they record evidence (sets, versions, runs, reports);
-- quality batches and samples have guarded, one-way human grading updates.
-- No model calls, no customer data and no automatic permission changes.
CREATE TABLE IF NOT EXISTS agent_eval_sets (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    name TEXT NOT NULL CHECK (length(trim(name)) BETWEEN 2 AND 120),
    description TEXT NOT NULL DEFAULT '' CHECK (length(description) <= 500),
    source TEXT NOT NULL CHECK (source IN ('synthetic', 'redacted_samples')),
    authorization_ref TEXT NOT NULL DEFAULT '' CHECK (length(authorization_ref) <= 120),
    idempotency_key TEXT CHECK (idempotency_key IS NULL OR length(idempotency_key) BETWEEN 8 AND 120),
    request_hash TEXT NOT NULL CHECK (length(request_hash) = 64),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    UNIQUE (firm_id, company_id, book_id, name),
    CHECK (
        source = 'synthetic'
        OR (length(trim(authorization_ref)) >= 4)
    )
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_agent_eval_sets_idempotency
    ON agent_eval_sets (firm_id, company_id, book_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_agent_eval_sets_scope
    ON agent_eval_sets (firm_id, company_id, book_id, created_at, id);

CREATE TABLE IF NOT EXISTS agent_eval_set_versions (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    set_id TEXT NOT NULL REFERENCES agent_eval_sets(id),
    version INTEGER NOT NULL CHECK (version >= 1),
    case_count INTEGER NOT NULL CHECK (case_count BETWEEN 1 AND 200),
    cases_json TEXT NOT NULL CHECK (length(cases_json) BETWEEN 2 AND 4000000),
    cases_sha256 TEXT NOT NULL CHECK (length(cases_sha256) = 64),
    redaction_json TEXT NOT NULL DEFAULT '{}' CHECK (length(redaction_json) <= 20000),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 500),
    idempotency_key TEXT CHECK (idempotency_key IS NULL OR length(idempotency_key) BETWEEN 8 AND 120),
    request_hash TEXT NOT NULL CHECK (length(request_hash) = 64),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    UNIQUE (set_id, version)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_agent_eval_versions_idempotency
    ON agent_eval_set_versions (firm_id, company_id, book_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_agent_eval_versions_set
    ON agent_eval_set_versions (set_id, version);

CREATE TABLE IF NOT EXISTS agent_eval_runs (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    set_id TEXT NOT NULL REFERENCES agent_eval_sets(id),
    set_version_id TEXT NOT NULL REFERENCES agent_eval_set_versions(id),
    set_version INTEGER NOT NULL CHECK (set_version >= 1),
    status TEXT NOT NULL CHECK (status IN ('passed', 'failed', 'insufficient_data')),
    case_count INTEGER NOT NULL CHECK (case_count BETWEEN 1 AND 200),
    accuracy REAL CHECK (accuracy IS NULL OR (accuracy >= 0 AND accuracy <= 1)),
    recall REAL CHECK (recall IS NULL OR (recall >= 0 AND recall <= 1)),
    false_block_rate REAL CHECK (false_block_rate IS NULL OR (false_block_rate >= 0 AND false_block_rate <= 1)),
    false_accept_rate REAL CHECK (false_accept_rate IS NULL OR (false_accept_rate >= 0 AND false_accept_rate <= 1)),
    thresholds_json TEXT NOT NULL DEFAULT '{}' CHECK (length(thresholds_json) <= 20000),
    result_json TEXT NOT NULL CHECK (length(result_json) BETWEEN 2 AND 6000000),
    result_sha256 TEXT NOT NULL CHECK (length(result_sha256) = 64),
    redaction_json TEXT NOT NULL DEFAULT '{}' CHECK (length(redaction_json) <= 20000),
    idempotency_key TEXT CHECK (idempotency_key IS NULL OR length(idempotency_key) BETWEEN 8 AND 120),
    request_hash TEXT NOT NULL CHECK (length(request_hash) = 64),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_agent_eval_runs_idempotency
    ON agent_eval_runs (firm_id, company_id, book_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_agent_eval_runs_scope
    ON agent_eval_runs (firm_id, company_id, book_id, created_at, id);
CREATE INDEX IF NOT EXISTS idx_agent_eval_runs_book_time
    ON agent_eval_runs (firm_id, company_id, book_id, status, created_at);

CREATE TABLE IF NOT EXISTS agent_quality_batches (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    period TEXT NOT NULL CHECK (period GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]'),
    seed INTEGER NOT NULL DEFAULT 0 CHECK (seed BETWEEN 0 AND 999999),
    sample_size INTEGER NOT NULL CHECK (sample_size BETWEEN 1 AND 100),
    sampled_count INTEGER NOT NULL CHECK (sampled_count >= 0 AND sampled_count <= sample_size),
    population_count INTEGER NOT NULL CHECK (population_count >= 1),
    status TEXT NOT NULL CHECK (status IN ('open', 'completed')),
    redaction_json TEXT NOT NULL DEFAULT '{}' CHECK (length(redaction_json) <= 20000),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    completed_at TEXT,
    CHECK (
        (status = 'open' AND completed_at IS NULL)
        OR (status = 'completed' AND completed_at IS NOT NULL)
    )
);
CREATE INDEX IF NOT EXISTS idx_agent_quality_batches_scope
    ON agent_quality_batches (firm_id, company_id, book_id, period, created_at, id);

CREATE TABLE IF NOT EXISTS agent_quality_samples (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    batch_id TEXT NOT NULL REFERENCES agent_quality_batches(id),
    finding_id TEXT NOT NULL REFERENCES agent_findings(id),
    sequence INTEGER NOT NULL CHECK (sequence >= 1),
    snapshot_json TEXT NOT NULL CHECK (length(snapshot_json) BETWEEN 2 AND 60000),
    redaction_json TEXT NOT NULL DEFAULT '{}' CHECK (length(redaction_json) <= 20000),
    grade TEXT CHECK (grade IS NULL OR grade IN ('good', 'needs_correction', 'bad')),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 500),
    reviewer_id TEXT REFERENCES users(id),
    reviewed_at TEXT,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (batch_id, sequence),
    UNIQUE (batch_id, finding_id),
    CHECK (
        (grade IS NULL AND reviewer_id IS NULL AND reviewed_at IS NULL AND note = '' AND version = 1)
        OR (grade IS NOT NULL AND reviewer_id IS NOT NULL AND reviewed_at IS NOT NULL
            AND length(trim(note)) >= 2 AND version >= 2)
    )
);
CREATE INDEX IF NOT EXISTS idx_agent_quality_samples_batch
    ON agent_quality_samples (batch_id, sequence, id);
CREATE INDEX IF NOT EXISTS idx_agent_quality_samples_finding
    ON agent_quality_samples (finding_id, created_at);

CREATE TABLE IF NOT EXISTS agent_quality_reports (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    period TEXT NOT NULL CHECK (period GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]'),
    version INTEGER NOT NULL CHECK (version >= 1),
    status TEXT NOT NULL CHECK (status IN ('passed', 'failed', 'insufficient_data')),
    thresholds_json TEXT NOT NULL DEFAULT '{}' CHECK (length(thresholds_json) <= 20000),
    report_json TEXT NOT NULL CHECK (length(report_json) BETWEEN 2 AND 4000000),
    report_sha256 TEXT NOT NULL CHECK (length(report_sha256) = 64),
    idempotency_key TEXT CHECK (idempotency_key IS NULL OR length(idempotency_key) BETWEEN 8 AND 120),
    request_hash TEXT NOT NULL CHECK (length(request_hash) = 64),
    generated_by TEXT NOT NULL REFERENCES users(id),
    generated_at TEXT NOT NULL,
    UNIQUE (firm_id, company_id, book_id, period, version)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_agent_quality_reports_idempotency
    ON agent_quality_reports (firm_id, company_id, book_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_agent_quality_reports_scope
    ON agent_quality_reports (firm_id, company_id, book_id, period, generated_at, id);

-- Insert guards: every record belongs to the same firm/company/book ----------
CREATE TRIGGER IF NOT EXISTS agent_eval_sets_insert_guard
BEFORE INSERT ON agent_eval_sets
WHEN NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id
      AND b.firm_id = NEW.firm_id
      AND b.company_id = NEW.company_id
)
BEGIN
    SELECT RAISE(ABORT, 'agent eval set must belong to the same firm/company/book');
END;

CREATE TRIGGER IF NOT EXISTS agent_eval_set_versions_insert_guard
BEFORE INSERT ON agent_eval_set_versions
WHEN NOT EXISTS (
    SELECT 1 FROM agent_eval_sets s
    WHERE s.id = NEW.set_id
      AND s.firm_id = NEW.firm_id
      AND s.company_id = NEW.company_id
      AND s.book_id = NEW.book_id
)
BEGIN
    SELECT RAISE(ABORT, 'agent eval set version must belong to the same set scope');
END;

CREATE TRIGGER IF NOT EXISTS agent_eval_runs_insert_guard
BEFORE INSERT ON agent_eval_runs
WHEN NOT EXISTS (
    SELECT 1 FROM agent_eval_set_versions v
    JOIN agent_eval_sets s ON s.id = v.set_id
    WHERE v.id = NEW.set_version_id
      AND v.set_id = NEW.set_id
      AND v.version = NEW.set_version
      AND s.firm_id = NEW.firm_id
      AND s.company_id = NEW.company_id
      AND s.book_id = NEW.book_id
)
BEGIN
    SELECT RAISE(ABORT, 'agent eval run must reference a version of the same set scope');
END;

CREATE TRIGGER IF NOT EXISTS agent_quality_batches_insert_guard
BEFORE INSERT ON agent_quality_batches
WHEN NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id
      AND b.firm_id = NEW.firm_id
      AND b.company_id = NEW.company_id
)
BEGIN
    SELECT RAISE(ABORT, 'agent quality batch must belong to the same firm/company/book');
END;

CREATE TRIGGER IF NOT EXISTS agent_quality_samples_insert_guard
BEFORE INSERT ON agent_quality_samples
WHEN NOT EXISTS (
    SELECT 1 FROM agent_quality_batches b
    JOIN agent_findings f ON f.id = NEW.finding_id
    WHERE b.id = NEW.batch_id
      AND b.firm_id = NEW.firm_id
      AND b.company_id = NEW.company_id
      AND b.book_id = NEW.book_id
      AND f.firm_id = NEW.firm_id
      AND f.company_id = NEW.company_id
      AND f.book_id = NEW.book_id
)
BEGIN
    SELECT RAISE(ABORT, 'agent quality sample must reference a batch and finding in the same scope');
END;

CREATE TRIGGER IF NOT EXISTS agent_quality_reports_insert_guard
BEFORE INSERT ON agent_quality_reports
WHEN NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id
      AND b.firm_id = NEW.firm_id
      AND b.company_id = NEW.company_id
)
BEGIN
    SELECT RAISE(ABORT, 'agent quality report must belong to the same firm/company/book');
END;

-- Evaluation sets, versions, runs and reports are append-only evidence -------
CREATE TRIGGER IF NOT EXISTS agent_eval_sets_no_update
BEFORE UPDATE ON agent_eval_sets
BEGIN
    SELECT RAISE(ABORT, 'agent eval sets are immutable');
END;
CREATE TRIGGER IF NOT EXISTS agent_eval_sets_no_delete
BEFORE DELETE ON agent_eval_sets
BEGIN
    SELECT RAISE(ABORT, 'agent eval sets are append-only');
END;

CREATE TRIGGER IF NOT EXISTS agent_eval_set_versions_no_update
BEFORE UPDATE ON agent_eval_set_versions
BEGIN
    SELECT RAISE(ABORT, 'agent eval set versions are immutable');
END;
CREATE TRIGGER IF NOT EXISTS agent_eval_set_versions_no_delete
BEFORE DELETE ON agent_eval_set_versions
BEGIN
    SELECT RAISE(ABORT, 'agent eval set versions are append-only');
END;

CREATE TRIGGER IF NOT EXISTS agent_eval_runs_no_update
BEFORE UPDATE ON agent_eval_runs
BEGIN
    SELECT RAISE(ABORT, 'agent eval runs are immutable');
END;
CREATE TRIGGER IF NOT EXISTS agent_eval_runs_no_delete
BEFORE DELETE ON agent_eval_runs
BEGIN
    SELECT RAISE(ABORT, 'agent eval runs are append-only');
END;

CREATE TRIGGER IF NOT EXISTS agent_quality_reports_no_update
BEFORE UPDATE ON agent_quality_reports
BEGIN
    SELECT RAISE(ABORT, 'agent quality reports are immutable');
END;
CREATE TRIGGER IF NOT EXISTS agent_quality_reports_no_delete
BEFORE DELETE ON agent_quality_reports
BEGIN
    SELECT RAISE(ABORT, 'agent quality reports are append-only');
END;

-- Quality batches: only one-way completion, identity fields immutable ---------
CREATE TRIGGER IF NOT EXISTS agent_quality_batches_update_guard
BEFORE UPDATE ON agent_quality_batches
WHEN NEW.id <> OLD.id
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
BEGIN
    SELECT RAISE(ABORT, 'agent quality batch identity is immutable and completion is one-way');
END;
CREATE TRIGGER IF NOT EXISTS agent_quality_batches_no_delete
BEFORE DELETE ON agent_quality_batches
BEGIN
    SELECT RAISE(ABORT, 'agent quality batches are append-only');
END;

-- Quality samples: one independent human grading, no regrade, no delete ------
CREATE TRIGGER IF NOT EXISTS agent_quality_samples_update_guard
BEFORE UPDATE ON agent_quality_samples
WHEN OLD.grade IS NOT NULL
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
  OR length(trim(NEW.note)) < 2
BEGIN
    SELECT RAISE(ABORT, 'agent quality sample allows exactly one independent human grading');
END;
CREATE TRIGGER IF NOT EXISTS agent_quality_samples_no_delete
BEFORE DELETE ON agent_quality_samples
BEGIN
    SELECT RAISE(ABORT, 'agent quality samples are append-only');
END;
