-- compatibility: incremental
-- E1/E4: tax return templates, versioned filing-basis versions, return workpapers,
-- human-registered filing/payment receipts, import batches, recomputable variance
-- runs and the versioned tax policy library with deterministic, citation-only Q&A.
-- Nothing here contacts an e-tax bureau, files a return or pays tax; every external
-- fact is registered by a person (with an independent confirmation) and historical
-- migrations stay byte-for-byte untouched.
CREATE TABLE tax_return_templates (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    template_key TEXT NOT NULL CHECK (length(trim(template_key)) BETWEEN 2 AND 60),
    tax_kind TEXT NOT NULL CHECK (tax_kind IN ('vat','surtax')),
    version_no INTEGER NOT NULL CHECK (version_no >= 1),
    name TEXT NOT NULL CHECK (length(trim(name)) BETWEEN 2 AND 100),
    effective_from TEXT NOT NULL CHECK (effective_from GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    effective_to TEXT CHECK (effective_to IS NULL OR effective_to GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    total_line_code TEXT NOT NULL CHECK (length(trim(total_line_code)) BETWEEN 1 AND 20),
    lines_json TEXT NOT NULL CHECK (length(lines_json) BETWEEN 2 AND 50000),
    citation TEXT NOT NULL CHECK (length(trim(citation)) BETWEEN 3 AND 500),
    reason TEXT NOT NULL CHECK (length(trim(reason)) BETWEEN 3 AND 500),
    fingerprint TEXT NOT NULL CHECK (length(fingerprint) = 64),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    UNIQUE (company_id, template_key, version_no),
    CHECK (effective_to IS NULL OR effective_to >= effective_from)
);
CREATE INDEX idx_tax_return_templates_scope ON tax_return_templates (firm_id, company_id, tax_kind, template_key, version_no);

CREATE TABLE tax_basis_versions (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    tax_kind TEXT NOT NULL CHECK (tax_kind IN ('vat','surtax')),
    version_no INTEGER NOT NULL CHECK (version_no >= 1),
    name TEXT NOT NULL CHECK (length(trim(name)) BETWEEN 2 AND 100),
    filing_cycle TEXT NOT NULL CHECK (filing_cycle IN ('monthly','quarterly')),
    template_id TEXT NOT NULL REFERENCES tax_return_templates(id),
    template_key TEXT NOT NULL,
    template_version_no INTEGER NOT NULL CHECK (template_version_no >= 1),
    template_fingerprint TEXT NOT NULL CHECK (length(template_fingerprint) = 64),
    policy_refs_json TEXT NOT NULL CHECK (length(policy_refs_json) BETWEEN 2 AND 100000),
    applicable_from TEXT NOT NULL CHECK (applicable_from GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    applicable_to TEXT CHECK (applicable_to IS NULL OR applicable_to GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','closed')),
    reason TEXT NOT NULL CHECK (length(trim(reason)) BETWEEN 3 AND 500),
    fingerprint TEXT NOT NULL CHECK (length(fingerprint) = 64),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    closed_by TEXT REFERENCES users(id),
    closed_at TEXT,
    close_reason TEXT NOT NULL DEFAULT '' CHECK (length(close_reason) <= 500),
    UNIQUE (company_id, tax_kind, version_no),
    CHECK (applicable_to IS NULL OR applicable_to >= applicable_from),
    CHECK (
        (status = 'active' AND closed_by IS NULL AND closed_at IS NULL AND close_reason = '')
        OR (status = 'closed' AND closed_by IS NOT NULL AND closed_at IS NOT NULL
            AND length(trim(close_reason)) BETWEEN 2 AND 500 AND applicable_to IS NOT NULL)
    )
);
CREATE INDEX idx_tax_basis_versions_scope ON tax_basis_versions (firm_id, company_id, tax_kind, status, applicable_from);
CREATE INDEX idx_tax_basis_versions_book ON tax_basis_versions (book_id, tax_kind, version_no);

CREATE TABLE tax_return_runs (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    period TEXT NOT NULL CHECK (period GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    tax_kind TEXT NOT NULL CHECK (tax_kind IN ('vat','surtax')),
    version_no INTEGER NOT NULL CHECK (version_no >= 1),
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','confirmed')),
    profile_id TEXT NOT NULL,
    workpaper_id TEXT NOT NULL REFERENCES tax_workpapers(id),
    workpaper_version INTEGER NOT NULL CHECK (workpaper_version >= 1),
    workpaper_source_digest TEXT NOT NULL CHECK (length(workpaper_source_digest) = 64),
    basis_version_id TEXT NOT NULL REFERENCES tax_basis_versions(id),
    basis_version_no INTEGER NOT NULL CHECK (basis_version_no >= 1),
    basis_fingerprint TEXT NOT NULL CHECK (length(basis_fingerprint) = 64),
    template_id TEXT NOT NULL REFERENCES tax_return_templates(id),
    template_key TEXT NOT NULL,
    template_version_no INTEGER NOT NULL CHECK (template_version_no >= 1),
    template_fingerprint TEXT NOT NULL CHECK (length(template_fingerprint) = 64),
    policy_refs_json TEXT NOT NULL CHECK (length(policy_refs_json) BETWEEN 2 AND 100000),
    lines_json TEXT NOT NULL CHECK (length(lines_json) BETWEEN 2 AND 400000),
    line_count INTEGER NOT NULL CHECK (line_count >= 1),
    total_line_code TEXT NOT NULL,
    total_cents INTEGER NOT NULL CHECK (total_cents BETWEEN -1000000000000 AND 1000000000000),
    fingerprint TEXT NOT NULL CHECK (length(fingerprint) = 64),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    confirmed_by TEXT REFERENCES users(id),
    confirmed_at TEXT,
    confirm_note TEXT NOT NULL DEFAULT '' CHECK (length(confirm_note) <= 500),
    UNIQUE (book_id, period, tax_kind, version_no),
    CHECK (
        (status = 'draft' AND confirmed_by IS NULL AND confirmed_at IS NULL AND confirm_note = '')
        OR (status = 'confirmed' AND confirmed_by IS NOT NULL AND confirmed_at IS NOT NULL
            AND confirmed_by <> created_by)
    )
);
CREATE INDEX idx_tax_return_runs_scope ON tax_return_runs (firm_id, company_id, book_id, period, tax_kind, version_no);

CREATE TABLE tax_receipt_import_batches (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    filename TEXT NOT NULL CHECK (length(trim(filename)) BETWEEN 1 AND 200),
    file_sha256 TEXT NOT NULL CHECK (length(file_sha256) = 64),
    idempotency_key TEXT NOT NULL CHECK (length(trim(idempotency_key)) BETWEEN 1 AND 120),
    row_count INTEGER NOT NULL CHECK (row_count >= 0),
    receipt_count INTEGER NOT NULL CHECK (receipt_count >= 0 AND receipt_count <= row_count),
    result_json TEXT NOT NULL CHECK (length(result_json) BETWEEN 2 AND 1000000),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    UNIQUE (book_id, idempotency_key)
);
CREATE INDEX idx_tax_receipt_import_batches_book ON tax_receipt_import_batches (book_id, created_at);

CREATE TABLE tax_filing_receipts (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    return_id TEXT NOT NULL REFERENCES tax_return_runs(id),
    period TEXT NOT NULL CHECK (period GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    tax_kind TEXT NOT NULL CHECK (tax_kind IN ('vat','surtax')),
    return_version_no INTEGER NOT NULL CHECK (return_version_no >= 1),
    return_fingerprint TEXT NOT NULL CHECK (length(return_fingerprint) = 64),
    receipt_type TEXT NOT NULL CHECK (receipt_type IN ('filing','payment')),
    external_ref TEXT NOT NULL CHECK (length(trim(external_ref)) BETWEEN 3 AND 100),
    occurred_at TEXT NOT NULL CHECK (occurred_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    amount_cents INTEGER NOT NULL CHECK (amount_cents BETWEEN 0 AND 1000000000000),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 300),
    source TEXT NOT NULL CHECK (source IN ('manual','import')),
    import_batch_id TEXT REFERENCES tax_receipt_import_batches(id),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    UNIQUE (return_id, receipt_type, external_ref)
);
CREATE INDEX idx_tax_filing_receipts_return ON tax_filing_receipts (return_id, receipt_type, created_at);

CREATE TABLE tax_variance_runs (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    period TEXT NOT NULL CHECK (period GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    tax_kind TEXT NOT NULL CHECK (tax_kind IN ('vat','surtax')),
    version_no INTEGER NOT NULL CHECK (version_no >= 1),
    return_id TEXT NOT NULL REFERENCES tax_return_runs(id),
    return_version_no INTEGER NOT NULL CHECK (return_version_no >= 1),
    return_fingerprint TEXT NOT NULL CHECK (length(return_fingerprint) = 64),
    current_workpaper_id TEXT,
    current_workpaper_version INTEGER,
    current_workpaper_source_digest TEXT,
    current_basis_id TEXT,
    current_basis_version_no INTEGER,
    current_template_id TEXT,
    receipts_count INTEGER NOT NULL CHECK (receipts_count >= 0),
    receipts_sha256 TEXT NOT NULL CHECK (length(receipts_sha256) = 64),
    lines_json TEXT NOT NULL CHECK (length(lines_json) BETWEEN 2 AND 400000),
    differences_json TEXT NOT NULL CHECK (length(differences_json) BETWEEN 2 AND 400000),
    difference_count INTEGER NOT NULL CHECK (difference_count >= 0),
    blocking_count INTEGER NOT NULL CHECK (blocking_count >= 0 AND blocking_count <= difference_count),
    status TEXT NOT NULL CHECK (status IN ('clean','differences')),
    content_sha256 TEXT NOT NULL CHECK (length(content_sha256) = 64),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    UNIQUE (book_id, period, tax_kind, version_no),
    CHECK ((status = 'clean' AND difference_count = 0) OR (status = 'differences' AND difference_count > 0))
);
CREATE INDEX idx_tax_variance_runs_scope ON tax_variance_runs (firm_id, company_id, book_id, period, tax_kind, version_no);

CREATE TABLE tax_policy_entries (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    kind TEXT NOT NULL CHECK (kind IN ('vat_output','surtax','culture_fee','agriculture_deduction','cit_prepayment','stamp_duty')),
    code TEXT NOT NULL CHECK (length(trim(code)) BETWEEN 2 AND 40),
    name TEXT NOT NULL CHECK (length(trim(name)) BETWEEN 2 AND 100),
    version_no INTEGER NOT NULL CHECK (version_no >= 1),
    rate_bp INTEGER NOT NULL CHECK (rate_bp >= 0 AND rate_bp <= 100000),
    basis TEXT NOT NULL CHECK (length(trim(basis)) BETWEEN 2 AND 200),
    authority TEXT NOT NULL CHECK (length(trim(authority)) BETWEEN 3 AND 200),
    source_ref TEXT NOT NULL DEFAULT '' CHECK (length(source_ref) <= 100),
    taxpayer_type TEXT NOT NULL CHECK (taxpayer_type IN ('all','small_scale','general')),
    effective_from TEXT NOT NULL CHECK (effective_from GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    effective_to TEXT CHECK (effective_to IS NULL OR effective_to GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','superseded','retired')),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 500),
    reason TEXT NOT NULL CHECK (length(trim(reason)) BETWEEN 3 AND 500),
    fingerprint TEXT NOT NULL CHECK (length(fingerprint) = 64),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    ended_by TEXT REFERENCES users(id),
    ended_at TEXT,
    UNIQUE (company_id, kind, code, version_no),
    CHECK (effective_to IS NULL OR effective_to >= effective_from),
    CHECK (
        (status = 'active' AND ended_by IS NULL AND ended_at IS NULL)
        OR (status IN ('superseded','retired') AND ended_by IS NOT NULL AND ended_at IS NOT NULL
            AND effective_to IS NOT NULL)
    )
);
CREATE INDEX idx_tax_policy_entries_scope ON tax_policy_entries (firm_id, company_id, kind, code, status, effective_from);

-- Guard triggers ---------------------------------------------------------------
CREATE TRIGGER tax_return_templates_insert_guard
BEFORE INSERT ON tax_return_templates
WHEN NOT EXISTS (
    SELECT 1 FROM firm_clients fc
    WHERE fc.company_id = NEW.company_id AND fc.firm_id = NEW.firm_id
)
OR NEW.version_no <> (
    SELECT COALESCE(MAX(version_no), 0) + 1 FROM tax_return_templates
    WHERE company_id = NEW.company_id AND template_key = NEW.template_key
)
OR (
    SELECT COALESCE(MAX(effective_from), '') FROM tax_return_templates
    WHERE company_id = NEW.company_id AND template_key = NEW.template_key
) >= NEW.effective_from
OR EXISTS (
    SELECT 1 FROM tax_return_templates t
    WHERE t.company_id = NEW.company_id AND t.template_key = NEW.template_key
      AND (t.effective_to IS NULL OR t.effective_to >= NEW.effective_from)
)
BEGIN
    SELECT RAISE(ABORT, 'tax return template must be a new non-overlapping version');
END;

CREATE TRIGGER tax_return_templates_update_guard
BEFORE UPDATE ON tax_return_templates
WHEN NEW.id IS NOT OLD.id
  OR NEW.firm_id IS NOT OLD.firm_id
  OR NEW.company_id IS NOT OLD.company_id
  OR NEW.template_key IS NOT OLD.template_key
  OR NEW.tax_kind IS NOT OLD.tax_kind
  OR NEW.version_no IS NOT OLD.version_no
  OR NEW.name IS NOT OLD.name
  OR NEW.effective_from IS NOT OLD.effective_from
  OR NEW.total_line_code IS NOT OLD.total_line_code
  OR NEW.lines_json IS NOT OLD.lines_json
  OR NEW.citation IS NOT OLD.citation
  OR NEW.reason IS NOT OLD.reason
  OR NEW.fingerprint IS NOT OLD.fingerprint
  OR NEW.created_by IS NOT OLD.created_by
  OR NEW.created_at IS NOT OLD.created_at
  OR NOT (
      NEW.effective_to IS NOT NULL
      AND NEW.effective_to >= NEW.effective_from
      AND (OLD.effective_to IS NULL OR NEW.effective_to <= OLD.effective_to)
  )
BEGIN
    SELECT RAISE(ABORT, 'tax return template only narrows effective_to');
END;

CREATE TRIGGER tax_return_templates_no_delete
BEFORE DELETE ON tax_return_templates
BEGIN
    SELECT RAISE(ABORT, 'tax return templates are never deleted');
END;

CREATE TRIGGER tax_basis_versions_insert_guard
BEFORE INSERT ON tax_basis_versions
WHEN NOT EXISTS (
    SELECT 1 FROM firm_clients fc
    WHERE fc.company_id = NEW.company_id AND fc.firm_id = NEW.firm_id
)
OR NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
)
OR NOT EXISTS (
    SELECT 1 FROM tax_return_templates t
    WHERE t.id = NEW.template_id AND t.firm_id = NEW.firm_id AND t.company_id = NEW.company_id
      AND t.tax_kind = NEW.tax_kind AND t.template_key = NEW.template_key
      AND t.version_no = NEW.template_version_no AND t.fingerprint = NEW.template_fingerprint
      AND t.effective_from <= NEW.applicable_from
      AND (t.effective_to IS NULL OR t.effective_to >= NEW.applicable_from)
)
OR NEW.status <> 'active'
OR NEW.closed_by IS NOT NULL OR NEW.closed_at IS NOT NULL OR NEW.close_reason <> ''
OR NEW.version_no <> (
    SELECT COALESCE(MAX(version_no), 0) + 1 FROM tax_basis_versions
    WHERE company_id = NEW.company_id AND tax_kind = NEW.tax_kind
)
OR (
    SELECT COALESCE(MAX(applicable_from), '') FROM tax_basis_versions
    WHERE company_id = NEW.company_id AND tax_kind = NEW.tax_kind
) >= NEW.applicable_from
OR EXISTS (
    SELECT 1 FROM tax_basis_versions v
    WHERE v.company_id = NEW.company_id AND v.tax_kind = NEW.tax_kind AND v.status = 'active'
)
BEGIN
    SELECT RAISE(ABORT, 'tax basis version must be the next active version with a valid template');
END;

CREATE TRIGGER tax_basis_versions_close_guard
BEFORE UPDATE ON tax_basis_versions
WHEN OLD.status <> 'active'
  OR NEW.status <> 'closed'
  OR NEW.id IS NOT OLD.id
  OR NEW.firm_id IS NOT OLD.firm_id
  OR NEW.company_id IS NOT OLD.company_id
  OR NEW.book_id IS NOT OLD.book_id
  OR NEW.tax_kind IS NOT OLD.tax_kind
  OR NEW.version_no IS NOT OLD.version_no
  OR NEW.name IS NOT OLD.name
  OR NEW.filing_cycle IS NOT OLD.filing_cycle
  OR NEW.template_id IS NOT OLD.template_id
  OR NEW.template_key IS NOT OLD.template_key
  OR NEW.template_version_no IS NOT OLD.template_version_no
  OR NEW.template_fingerprint IS NOT OLD.template_fingerprint
  OR NEW.policy_refs_json IS NOT OLD.policy_refs_json
  OR NEW.applicable_from IS NOT OLD.applicable_from
  OR NEW.reason IS NOT OLD.reason
  OR NEW.fingerprint IS NOT OLD.fingerprint
  OR NEW.created_by IS NOT OLD.created_by
  OR NEW.created_at IS NOT OLD.created_at
  OR NEW.closed_by IS NULL OR NEW.closed_at IS NULL
  OR length(trim(NEW.close_reason)) NOT BETWEEN 2 AND 500
  OR NEW.applicable_to IS NULL
  OR NEW.applicable_to < NEW.applicable_from
  OR (OLD.applicable_to IS NOT NULL AND NEW.applicable_to > OLD.applicable_to)
BEGIN
    SELECT RAISE(ABORT, 'tax basis version can only be closed once');
END;

CREATE TRIGGER tax_basis_versions_no_delete
BEFORE DELETE ON tax_basis_versions
BEGIN
    SELECT RAISE(ABORT, 'tax basis versions are never deleted');
END;

CREATE TRIGGER tax_return_runs_insert_guard
BEFORE INSERT ON tax_return_runs
WHEN NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
)
OR NEW.status <> 'draft'
OR NEW.confirmed_by IS NOT NULL OR NEW.confirmed_at IS NOT NULL OR NEW.confirm_note <> ''
OR NEW.version_no <> (
    SELECT COALESCE(MAX(version_no), 0) + 1 FROM tax_return_runs
    WHERE book_id = NEW.book_id AND period = NEW.period AND tax_kind = NEW.tax_kind
)
OR NOT EXISTS (
    SELECT 1 FROM tax_workpapers w
    WHERE w.id = NEW.workpaper_id AND w.firm_id = NEW.firm_id AND w.company_id = NEW.company_id
      AND w.book_id = NEW.book_id AND w.period = NEW.period
      AND w.version = NEW.workpaper_version AND w.status = 'reviewed'
      AND w.profile_id = NEW.profile_id
      AND w.source_digest = NEW.workpaper_source_digest
)
OR NOT EXISTS (
    SELECT 1 FROM tax_basis_versions v
    WHERE v.id = NEW.basis_version_id AND v.firm_id = NEW.firm_id AND v.company_id = NEW.company_id
      AND v.book_id = NEW.book_id AND v.tax_kind = NEW.tax_kind
      AND v.version_no = NEW.basis_version_no AND v.fingerprint = NEW.basis_fingerprint
      AND v.status = 'active'
      AND v.applicable_from <= NEW.period
      AND (v.applicable_to IS NULL OR v.applicable_to >= NEW.period)
)
OR NOT EXISTS (
    SELECT 1 FROM tax_return_templates t
    WHERE t.id = NEW.template_id AND t.firm_id = NEW.firm_id AND t.company_id = NEW.company_id
      AND t.tax_kind = NEW.tax_kind AND t.template_key = NEW.template_key
      AND t.version_no = NEW.template_version_no AND t.fingerprint = NEW.template_fingerprint
      AND t.effective_from <= NEW.period
      AND (t.effective_to IS NULL OR t.effective_to >= NEW.period)
)
BEGIN
    SELECT RAISE(ABORT, 'tax return must reference a reviewed workpaper and the active basis and template');
END;

CREATE TRIGGER tax_return_runs_identity_guard
BEFORE UPDATE ON tax_return_runs
WHEN NEW.id IS NOT OLD.id
  OR NEW.firm_id IS NOT OLD.firm_id
  OR NEW.company_id IS NOT OLD.company_id
  OR NEW.book_id IS NOT OLD.book_id
  OR NEW.period IS NOT OLD.period
  OR NEW.tax_kind IS NOT OLD.tax_kind
  OR NEW.version_no IS NOT OLD.version_no
  OR NEW.profile_id IS NOT OLD.profile_id
  OR NEW.workpaper_id IS NOT OLD.workpaper_id
  OR NEW.workpaper_version IS NOT OLD.workpaper_version
  OR NEW.workpaper_source_digest IS NOT OLD.workpaper_source_digest
  OR NEW.basis_version_id IS NOT OLD.basis_version_id
  OR NEW.basis_version_no IS NOT OLD.basis_version_no
  OR NEW.basis_fingerprint IS NOT OLD.basis_fingerprint
  OR NEW.template_id IS NOT OLD.template_id
  OR NEW.template_key IS NOT OLD.template_key
  OR NEW.template_version_no IS NOT OLD.template_version_no
  OR NEW.template_fingerprint IS NOT OLD.template_fingerprint
  OR NEW.policy_refs_json IS NOT OLD.policy_refs_json
  OR NEW.lines_json IS NOT OLD.lines_json
  OR NEW.line_count IS NOT OLD.line_count
  OR NEW.total_line_code IS NOT OLD.total_line_code
  OR NEW.total_cents IS NOT OLD.total_cents
  OR NEW.fingerprint IS NOT OLD.fingerprint
  OR NEW.created_by IS NOT OLD.created_by
  OR NEW.created_at IS NOT OLD.created_at
BEGIN
    SELECT RAISE(ABORT, 'tax return identity and content are immutable');
END;

CREATE TRIGGER tax_return_runs_confirm_guard
BEFORE UPDATE ON tax_return_runs
WHEN NOT (
    OLD.status = 'draft' AND NEW.status = 'confirmed'
    AND NEW.confirmed_by IS NOT NULL AND NEW.confirmed_at IS NOT NULL
    AND NEW.confirmed_by <> OLD.created_by
)
BEGIN
    SELECT RAISE(ABORT, 'tax return confirmation requires an independent reviewer');
END;

CREATE TRIGGER tax_return_runs_no_delete
BEFORE DELETE ON tax_return_runs
BEGIN
    SELECT RAISE(ABORT, 'tax returns are never deleted');
END;

CREATE TRIGGER tax_receipt_import_batches_insert_guard
BEFORE INSERT ON tax_receipt_import_batches
WHEN NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
)
BEGIN
    SELECT RAISE(ABORT, 'tax receipt import batch book scope mismatch');
END;

CREATE TRIGGER tax_receipt_import_batches_no_update
BEFORE UPDATE ON tax_receipt_import_batches
BEGIN
    SELECT RAISE(ABORT, 'tax receipt import batches are append-only');
END;

CREATE TRIGGER tax_receipt_import_batches_no_delete
BEFORE DELETE ON tax_receipt_import_batches
BEGIN
    SELECT RAISE(ABORT, 'tax receipt import batches are append-only');
END;

CREATE TRIGGER tax_filing_receipts_insert_guard
BEFORE INSERT ON tax_filing_receipts
WHEN NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
)
OR NOT EXISTS (
    SELECT 1 FROM tax_return_runs r
    WHERE r.id = NEW.return_id AND r.firm_id = NEW.firm_id AND r.company_id = NEW.company_id
      AND r.book_id = NEW.book_id AND r.period = NEW.period AND r.tax_kind = NEW.tax_kind
      AND r.version_no = NEW.return_version_no AND r.fingerprint = NEW.return_fingerprint
      AND r.status = 'confirmed'
)
OR (NEW.import_batch_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM tax_receipt_import_batches b
    WHERE b.id = NEW.import_batch_id AND b.firm_id = NEW.firm_id
      AND b.company_id = NEW.company_id AND b.book_id = NEW.book_id
))
BEGIN
    SELECT RAISE(ABORT, 'tax receipt must bind to its confirmed return and book');
END;

CREATE TRIGGER tax_filing_receipts_no_update
BEFORE UPDATE ON tax_filing_receipts
BEGIN
    SELECT RAISE(ABORT, 'tax filing receipts are append-only');
END;

CREATE TRIGGER tax_filing_receipts_no_delete
BEFORE DELETE ON tax_filing_receipts
BEGIN
    SELECT RAISE(ABORT, 'tax filing receipts are append-only');
END;

CREATE TRIGGER tax_variance_runs_insert_guard
BEFORE INSERT ON tax_variance_runs
WHEN NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
)
OR NEW.version_no <> (
    SELECT COALESCE(MAX(version_no), 0) + 1 FROM tax_variance_runs
    WHERE book_id = NEW.book_id AND period = NEW.period AND tax_kind = NEW.tax_kind
)
OR NOT EXISTS (
    SELECT 1 FROM tax_return_runs r
    WHERE r.id = NEW.return_id AND r.firm_id = NEW.firm_id AND r.company_id = NEW.company_id
      AND r.book_id = NEW.book_id AND r.period = NEW.period AND r.tax_kind = NEW.tax_kind
      AND r.version_no = NEW.return_version_no AND r.fingerprint = NEW.return_fingerprint
      AND r.status = 'confirmed'
)
OR (NEW.current_basis_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM tax_basis_versions v
    WHERE v.id = NEW.current_basis_id AND v.firm_id = NEW.firm_id
      AND v.company_id = NEW.company_id AND v.tax_kind = NEW.tax_kind
))
OR (NEW.current_template_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM tax_return_templates t
    WHERE t.id = NEW.current_template_id AND t.firm_id = NEW.firm_id
      AND t.company_id = NEW.company_id AND t.tax_kind = NEW.tax_kind
))
BEGIN
    SELECT RAISE(ABORT, 'tax variance run must bind to a confirmed return and valid references');
END;

CREATE TRIGGER tax_variance_runs_no_update
BEFORE UPDATE ON tax_variance_runs
BEGIN
    SELECT RAISE(ABORT, 'tax variance runs are append-only');
END;

CREATE TRIGGER tax_variance_runs_no_delete
BEFORE DELETE ON tax_variance_runs
BEGIN
    SELECT RAISE(ABORT, 'tax variance runs are append-only');
END;

CREATE TRIGGER tax_policy_entries_insert_guard
BEFORE INSERT ON tax_policy_entries
WHEN NOT EXISTS (
    SELECT 1 FROM firm_clients fc
    WHERE fc.company_id = NEW.company_id AND fc.firm_id = NEW.firm_id
)
OR NEW.status <> 'active'
OR NEW.ended_by IS NOT NULL OR NEW.ended_at IS NOT NULL
OR NEW.version_no <> (
    SELECT COALESCE(MAX(version_no), 0) + 1 FROM tax_policy_entries
    WHERE company_id = NEW.company_id AND kind = NEW.kind AND code = NEW.code
)
OR (
    SELECT COALESCE(MAX(effective_from), '') FROM tax_policy_entries
    WHERE company_id = NEW.company_id AND kind = NEW.kind AND code = NEW.code
) >= NEW.effective_from
OR EXISTS (
    SELECT 1 FROM tax_policy_entries e
    WHERE e.company_id = NEW.company_id AND e.kind = NEW.kind AND e.code = NEW.code
      AND e.status = 'active'
)
BEGIN
    SELECT RAISE(ABORT, 'tax policy entry must be the next active non-overlapping version');
END;

CREATE TRIGGER tax_policy_entries_close_guard
BEFORE UPDATE ON tax_policy_entries
WHEN OLD.status <> 'active'
  OR NEW.status NOT IN ('superseded','retired')
  OR NEW.id IS NOT OLD.id
  OR NEW.firm_id IS NOT OLD.firm_id
  OR NEW.company_id IS NOT OLD.company_id
  OR NEW.kind IS NOT OLD.kind
  OR NEW.code IS NOT OLD.code
  OR NEW.name IS NOT OLD.name
  OR NEW.version_no IS NOT OLD.version_no
  OR NEW.rate_bp IS NOT OLD.rate_bp
  OR NEW.basis IS NOT OLD.basis
  OR NEW.authority IS NOT OLD.authority
  OR NEW.source_ref IS NOT OLD.source_ref
  OR NEW.taxpayer_type IS NOT OLD.taxpayer_type
  OR NEW.effective_from IS NOT OLD.effective_from
  OR NEW.note IS NOT OLD.note
  OR NEW.reason IS NOT OLD.reason
  OR NEW.fingerprint IS NOT OLD.fingerprint
  OR NEW.created_by IS NOT OLD.created_by
  OR NEW.created_at IS NOT OLD.created_at
  OR NEW.ended_by IS NULL OR NEW.ended_at IS NULL
  OR NEW.effective_to IS NULL
  OR NEW.effective_to < NEW.effective_from
  OR (OLD.effective_to IS NOT NULL AND NEW.effective_to > OLD.effective_to)
BEGIN
    SELECT RAISE(ABORT, 'tax policy entry can only be superseded or retired once');
END;

CREATE TRIGGER tax_policy_entries_no_delete
BEFORE DELETE ON tax_policy_entries
BEGIN
    SELECT RAISE(ABORT, 'tax policy entries are never deleted');
END;
