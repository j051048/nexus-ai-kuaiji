-- compatibility: incremental
-- E6: stamp duty closed loop. A per-book contract ledger, versioned contract
-- type -> tax policy item mappings (referencing the versioned tax policy
-- library, never a hard-coded rate), deterministic accrual runs calculated by
-- the existing engine, human-registered filing/payment records, recomputable
-- reconciliations and links to the existing manual-voucher review request.
-- Nothing here contacts an e-tax bureau, files a return, pays tax or posts a
-- voucher automatically; every external fact is registered by a person and
-- historical migrations stay byte-for-byte untouched.
CREATE TABLE stamp_duty_mappings (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    contract_type TEXT NOT NULL CHECK (length(trim(contract_type)) BETWEEN 2 AND 40),
    version_no INTEGER NOT NULL CHECK (version_no >= 1),
    policy_entry_id TEXT NOT NULL REFERENCES tax_policy_entries(id),
    policy_code TEXT NOT NULL CHECK (length(trim(policy_code)) BETWEEN 2 AND 40),
    policy_name TEXT NOT NULL CHECK (length(trim(policy_name)) BETWEEN 2 AND 100),
    policy_version_no INTEGER NOT NULL CHECK (policy_version_no >= 1),
    policy_rate_bp INTEGER NOT NULL CHECK (policy_rate_bp >= 0 AND policy_rate_bp <= 100000),
    policy_fingerprint TEXT NOT NULL CHECK (length(policy_fingerprint) = 64),
    policy_authority TEXT NOT NULL CHECK (length(trim(policy_authority)) BETWEEN 3 AND 200),
    policy_basis TEXT NOT NULL CHECK (length(trim(policy_basis)) BETWEEN 2 AND 200),
    policy_source_ref TEXT NOT NULL DEFAULT '' CHECK (length(policy_source_ref) <= 100),
    effective_from TEXT NOT NULL CHECK (effective_from GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    effective_to TEXT CHECK (effective_to IS NULL OR effective_to GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','superseded')),
    reason TEXT NOT NULL CHECK (length(trim(reason)) BETWEEN 3 AND 500),
    fingerprint TEXT NOT NULL CHECK (length(fingerprint) = 64),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    closed_by TEXT REFERENCES users(id),
    closed_at TEXT,
    UNIQUE (book_id, contract_type, version_no),
    CHECK (effective_to IS NULL OR effective_to >= effective_from),
    CHECK (
        (status = 'active' AND effective_to IS NULL AND closed_by IS NULL AND closed_at IS NULL)
        OR (status = 'superseded' AND effective_to IS NOT NULL
            AND closed_by IS NOT NULL AND closed_at IS NOT NULL)
    )
);
CREATE INDEX idx_stamp_duty_mappings_scope ON stamp_duty_mappings (firm_id, company_id, book_id, contract_type, status);

CREATE TABLE stamp_duty_contracts (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    period TEXT NOT NULL CHECK (period GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    contract_no TEXT NOT NULL CHECK (length(trim(contract_no)) BETWEEN 2 AND 60),
    contract_type TEXT NOT NULL CHECK (length(trim(contract_type)) BETWEEN 2 AND 40),
    counterparty TEXT NOT NULL CHECK (length(trim(counterparty)) BETWEEN 2 AND 100),
    amount_cents INTEGER NOT NULL CHECK (amount_cents BETWEEN 0 AND 1000000000000),
    signed_on TEXT NOT NULL CHECK (signed_on GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 300),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','void')),
    void_reason TEXT NOT NULL DEFAULT '' CHECK (length(void_reason) <= 500),
    voided_by TEXT REFERENCES users(id),
    voided_at TEXT,
    fingerprint TEXT NOT NULL CHECK (length(fingerprint) = 64),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    UNIQUE (book_id, contract_no),
    CHECK (substr(signed_on, 1, 7) = period),
    CHECK (
        (status = 'active' AND void_reason = '' AND voided_by IS NULL AND voided_at IS NULL)
        OR (status = 'void' AND length(trim(void_reason)) BETWEEN 3 AND 500
            AND voided_by IS NOT NULL AND voided_at IS NOT NULL)
    )
);
CREATE INDEX idx_stamp_duty_contracts_scope ON stamp_duty_contracts (firm_id, company_id, book_id, period, status);

CREATE TABLE stamp_duty_runs (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    period TEXT NOT NULL CHECK (period GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    version_no INTEGER NOT NULL CHECK (version_no >= 1),
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','reviewed')),
    contract_count INTEGER NOT NULL CHECK (contract_count >= 0),
    total_cents INTEGER NOT NULL CHECK (total_cents BETWEEN 0 AND 1000000000000),
    lines_json TEXT NOT NULL CHECK (length(lines_json) BETWEEN 2 AND 400000),
    policy_refs_json TEXT NOT NULL CHECK (length(policy_refs_json) BETWEEN 2 AND 200000),
    snapshot_json TEXT NOT NULL CHECK (length(snapshot_json) BETWEEN 2 AND 400000),
    source_digest TEXT NOT NULL CHECK (length(source_digest) = 64),
    fingerprint TEXT NOT NULL CHECK (length(fingerprint) = 64),
    reason TEXT NOT NULL CHECK (length(trim(reason)) BETWEEN 3 AND 500),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    reviewed_by TEXT REFERENCES users(id),
    reviewed_at TEXT,
    review_note TEXT NOT NULL DEFAULT '' CHECK (length(review_note) <= 500),
    UNIQUE (book_id, period, version_no),
    CHECK (
        (status = 'draft' AND reviewed_by IS NULL AND reviewed_at IS NULL AND review_note = '')
        OR (status = 'reviewed' AND reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL
            AND reviewed_by <> created_by)
    )
);
CREATE INDEX idx_stamp_duty_runs_scope ON stamp_duty_runs (firm_id, company_id, book_id, period, version_no);

CREATE TABLE stamp_duty_filings (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    run_id TEXT NOT NULL REFERENCES stamp_duty_runs(id),
    run_version_no INTEGER NOT NULL CHECK (run_version_no >= 1),
    run_fingerprint TEXT NOT NULL CHECK (length(run_fingerprint) = 64),
    period TEXT NOT NULL CHECK (period GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    record_type TEXT NOT NULL CHECK (record_type IN ('filing','payment')),
    external_ref TEXT NOT NULL CHECK (length(trim(external_ref)) BETWEEN 3 AND 100),
    occurred_on TEXT NOT NULL CHECK (occurred_on GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    amount_cents INTEGER NOT NULL CHECK (amount_cents BETWEEN 0 AND 1000000000000),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 300),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    UNIQUE (run_id, record_type, external_ref)
);
CREATE INDEX idx_stamp_duty_filings_scope ON stamp_duty_filings (firm_id, company_id, book_id, period, run_id, record_type);

CREATE TABLE stamp_duty_reconciliations (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    period TEXT NOT NULL CHECK (period GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    version_no INTEGER NOT NULL CHECK (version_no >= 1),
    run_id TEXT NOT NULL REFERENCES stamp_duty_runs(id),
    run_version_no INTEGER NOT NULL CHECK (run_version_no >= 1),
    run_fingerprint TEXT NOT NULL CHECK (length(run_fingerprint) = 64),
    filing_count INTEGER NOT NULL CHECK (filing_count >= 0),
    filing_total_cents INTEGER NOT NULL CHECK (filing_total_cents BETWEEN 0 AND 1000000000000),
    payment_count INTEGER NOT NULL CHECK (payment_count >= 0),
    payment_total_cents INTEGER NOT NULL CHECK (payment_total_cents BETWEEN 0 AND 1000000000000),
    filings_sha256 TEXT NOT NULL CHECK (length(filings_sha256) = 64),
    differences_json TEXT NOT NULL CHECK (length(differences_json) BETWEEN 2 AND 400000),
    difference_count INTEGER NOT NULL CHECK (difference_count >= 0),
    blocking_count INTEGER NOT NULL CHECK (blocking_count >= 0 AND blocking_count <= difference_count),
    status TEXT NOT NULL CHECK (status IN ('clean','differences')),
    content_sha256 TEXT NOT NULL CHECK (length(content_sha256) = 64),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    UNIQUE (book_id, period, version_no),
    CHECK ((status = 'clean' AND difference_count = 0) OR (status = 'differences' AND difference_count > 0))
);
CREATE INDEX idx_stamp_duty_reconciliations_scope ON stamp_duty_reconciliations (firm_id, company_id, book_id, period, version_no);

CREATE TABLE stamp_duty_voucher_links (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    period TEXT NOT NULL CHECK (period GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    run_id TEXT NOT NULL REFERENCES stamp_duty_runs(id),
    run_version_no INTEGER NOT NULL CHECK (run_version_no >= 1),
    run_fingerprint TEXT NOT NULL CHECK (length(run_fingerprint) = 64),
    command_key TEXT NOT NULL CHECK (length(trim(command_key)) BETWEEN 8 AND 120),
    request_id TEXT NOT NULL REFERENCES manual_review_requests(id),
    total_cents INTEGER NOT NULL CHECK (total_cents BETWEEN 0 AND 1000000000000),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    UNIQUE (book_id, run_id),
    UNIQUE (book_id, command_key)
);
CREATE INDEX idx_stamp_duty_voucher_links_scope ON stamp_duty_voucher_links (firm_id, company_id, book_id, period, run_id);

-- Guard triggers ---------------------------------------------------------------
CREATE TRIGGER stamp_duty_mappings_insert_guard
BEFORE INSERT ON stamp_duty_mappings
WHEN NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
)
OR NEW.status <> 'active'
OR NEW.effective_to IS NOT NULL
OR NEW.closed_by IS NOT NULL OR NEW.closed_at IS NOT NULL
OR NEW.version_no <> (
    SELECT COALESCE(MAX(version_no), 0) + 1 FROM stamp_duty_mappings
    WHERE book_id = NEW.book_id AND contract_type = NEW.contract_type
)
OR (
    SELECT COALESCE(MAX(effective_from), '') FROM stamp_duty_mappings
    WHERE book_id = NEW.book_id AND contract_type = NEW.contract_type
) >= NEW.effective_from
OR EXISTS (
    SELECT 1 FROM stamp_duty_mappings m
    WHERE m.book_id = NEW.book_id AND m.contract_type = NEW.contract_type AND m.status = 'active'
)
OR EXISTS (
    SELECT 1 FROM stamp_duty_mappings m
    WHERE m.book_id = NEW.book_id AND m.contract_type = NEW.contract_type
      AND m.status = 'superseded'
      AND (m.effective_to IS NULL OR m.effective_to >= NEW.effective_from)
)
OR NOT EXISTS (
    SELECT 1 FROM tax_policy_entries p
    WHERE p.id = NEW.policy_entry_id AND p.firm_id = NEW.firm_id AND p.company_id = NEW.company_id
      AND p.kind = 'stamp_duty' AND p.code = NEW.policy_code AND p.name = NEW.policy_name
      AND p.version_no = NEW.policy_version_no AND p.rate_bp = NEW.policy_rate_bp
      AND p.fingerprint = NEW.policy_fingerprint AND p.authority = NEW.policy_authority
      AND p.basis = NEW.policy_basis AND p.source_ref = NEW.policy_source_ref
      AND p.status = 'active'
      AND p.effective_from <= NEW.effective_from
      AND (p.effective_to IS NULL OR p.effective_to >= NEW.effective_from)
)
BEGIN
    SELECT RAISE(ABORT, 'stamp duty mapping must be the next active version bound to an effective policy entry');
END;

CREATE TRIGGER stamp_duty_mappings_close_guard
BEFORE UPDATE ON stamp_duty_mappings
WHEN OLD.status <> 'active'
  OR NEW.status <> 'superseded'
  OR NEW.id IS NOT OLD.id
  OR NEW.firm_id IS NOT OLD.firm_id
  OR NEW.company_id IS NOT OLD.company_id
  OR NEW.book_id IS NOT OLD.book_id
  OR NEW.contract_type IS NOT OLD.contract_type
  OR NEW.version_no IS NOT OLD.version_no
  OR NEW.policy_entry_id IS NOT OLD.policy_entry_id
  OR NEW.policy_code IS NOT OLD.policy_code
  OR NEW.policy_name IS NOT OLD.policy_name
  OR NEW.policy_version_no IS NOT OLD.policy_version_no
  OR NEW.policy_rate_bp IS NOT OLD.policy_rate_bp
  OR NEW.policy_fingerprint IS NOT OLD.policy_fingerprint
  OR NEW.policy_authority IS NOT OLD.policy_authority
  OR NEW.policy_basis IS NOT OLD.policy_basis
  OR NEW.policy_source_ref IS NOT OLD.policy_source_ref
  OR NEW.effective_from IS NOT OLD.effective_from
  OR NEW.reason IS NOT OLD.reason
  OR NEW.fingerprint IS NOT OLD.fingerprint
  OR NEW.created_by IS NOT OLD.created_by
  OR NEW.created_at IS NOT OLD.created_at
  OR NEW.effective_to IS NULL
  OR NEW.effective_to < OLD.effective_from
  OR NEW.closed_by IS NULL OR NEW.closed_at IS NULL
BEGIN
    SELECT RAISE(ABORT, 'stamp duty mapping can only be superseded once');
END;

CREATE TRIGGER stamp_duty_mappings_no_delete
BEFORE DELETE ON stamp_duty_mappings
BEGIN
    SELECT RAISE(ABORT, 'stamp duty mappings are never deleted');
END;

CREATE TRIGGER stamp_duty_contracts_insert_guard
BEFORE INSERT ON stamp_duty_contracts
WHEN NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
)
OR NEW.status <> 'active'
OR NEW.void_reason <> '' OR NEW.voided_by IS NOT NULL OR NEW.voided_at IS NOT NULL
OR NEW.period <> (SELECT b.period FROM books b WHERE b.id = NEW.book_id)
OR NEW.period <> substr(NEW.signed_on, 1, 7)
OR NOT EXISTS (
    SELECT 1 FROM periods p
    WHERE p.book_id = NEW.book_id AND p.period = NEW.period AND p.status = 'open'
)
OR EXISTS (
    SELECT 1 FROM internal_period_locks l
    WHERE l.book_id = NEW.book_id AND l.period = NEW.period
)
BEGIN
    SELECT RAISE(ABORT, 'stamp duty contract must bind to the open current book period');
END;

CREATE TRIGGER stamp_duty_contracts_void_guard
BEFORE UPDATE ON stamp_duty_contracts
WHEN OLD.status <> 'active'
  OR NEW.status <> 'void'
  OR NEW.id IS NOT OLD.id
  OR NEW.firm_id IS NOT OLD.firm_id
  OR NEW.company_id IS NOT OLD.company_id
  OR NEW.book_id IS NOT OLD.book_id
  OR NEW.period IS NOT OLD.period
  OR NEW.contract_no IS NOT OLD.contract_no
  OR NEW.contract_type IS NOT OLD.contract_type
  OR NEW.counterparty IS NOT OLD.counterparty
  OR NEW.amount_cents IS NOT OLD.amount_cents
  OR NEW.signed_on IS NOT OLD.signed_on
  OR NEW.note IS NOT OLD.note
  OR NEW.fingerprint IS NOT OLD.fingerprint
  OR NEW.created_by IS NOT OLD.created_by
  OR NEW.created_at IS NOT OLD.created_at
  OR NEW.voided_by IS NULL OR NEW.voided_at IS NULL
  OR length(trim(NEW.void_reason)) NOT BETWEEN 3 AND 500
  OR OLD.period <> (SELECT b.period FROM books b WHERE b.id = OLD.book_id)
  OR NOT EXISTS (
      SELECT 1 FROM periods p
      WHERE p.book_id = OLD.book_id AND p.period = OLD.period AND p.status = 'open'
  )
  OR EXISTS (
      SELECT 1 FROM internal_period_locks l
      WHERE l.book_id = OLD.book_id AND l.period = OLD.period
  )
BEGIN
    SELECT RAISE(ABORT, 'stamp duty contract can only be voided once in its open period');
END;

CREATE TRIGGER stamp_duty_contracts_no_delete
BEFORE DELETE ON stamp_duty_contracts
BEGIN
    SELECT RAISE(ABORT, 'stamp duty contracts are never deleted');
END;

CREATE TRIGGER stamp_duty_runs_insert_guard
BEFORE INSERT ON stamp_duty_runs
WHEN NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
)
OR NEW.status <> 'draft'
OR NEW.reviewed_by IS NOT NULL OR NEW.reviewed_at IS NOT NULL OR NEW.review_note <> ''
OR NEW.version_no <> (
    SELECT COALESCE(MAX(version_no), 0) + 1 FROM stamp_duty_runs
    WHERE book_id = NEW.book_id AND period = NEW.period
)
OR NEW.period <> (SELECT b.period FROM books b WHERE b.id = NEW.book_id)
OR NOT EXISTS (
    SELECT 1 FROM periods p
    WHERE p.book_id = NEW.book_id AND p.period = NEW.period AND p.status = 'open'
)
OR EXISTS (
    SELECT 1 FROM internal_period_locks l
    WHERE l.book_id = NEW.book_id AND l.period = NEW.period
)
BEGIN
    SELECT RAISE(ABORT, 'stamp duty run must be a new draft for the open current book period');
END;

CREATE TRIGGER stamp_duty_runs_review_guard
BEFORE UPDATE ON stamp_duty_runs
WHEN OLD.status <> 'draft'
  OR NEW.status <> 'reviewed'
  OR NEW.id IS NOT OLD.id
  OR NEW.firm_id IS NOT OLD.firm_id
  OR NEW.company_id IS NOT OLD.company_id
  OR NEW.book_id IS NOT OLD.book_id
  OR NEW.period IS NOT OLD.period
  OR NEW.version_no IS NOT OLD.version_no
  OR NEW.contract_count IS NOT OLD.contract_count
  OR NEW.total_cents IS NOT OLD.total_cents
  OR NEW.lines_json IS NOT OLD.lines_json
  OR NEW.policy_refs_json IS NOT OLD.policy_refs_json
  OR NEW.snapshot_json IS NOT OLD.snapshot_json
  OR NEW.source_digest IS NOT OLD.source_digest
  OR NEW.fingerprint IS NOT OLD.fingerprint
  OR NEW.reason IS NOT OLD.reason
  OR NEW.created_by IS NOT OLD.created_by
  OR NEW.created_at IS NOT OLD.created_at
  OR NEW.reviewed_by IS NULL OR NEW.reviewed_at IS NULL
  OR NEW.reviewed_by = OLD.created_by
BEGIN
    SELECT RAISE(ABORT, 'stamp duty run requires independent review');
END;

CREATE TRIGGER stamp_duty_runs_no_delete
BEFORE DELETE ON stamp_duty_runs
BEGIN
    SELECT RAISE(ABORT, 'stamp duty runs are never deleted');
END;

CREATE TRIGGER stamp_duty_filings_insert_guard
BEFORE INSERT ON stamp_duty_filings
WHEN NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
)
OR NOT EXISTS (
    SELECT 1 FROM stamp_duty_runs r
    WHERE r.id = NEW.run_id AND r.firm_id = NEW.firm_id AND r.company_id = NEW.company_id
      AND r.book_id = NEW.book_id AND r.period = NEW.period
      AND r.version_no = NEW.run_version_no AND r.fingerprint = NEW.run_fingerprint
      AND r.status = 'reviewed'
)
OR NEW.run_version_no <> (
    SELECT COALESCE(MAX(version_no), 0) FROM stamp_duty_runs r
    WHERE r.book_id = NEW.book_id AND r.period = NEW.period AND r.status = 'reviewed'
)
BEGIN
    SELECT RAISE(ABORT, 'stamp duty filing must bind to the latest reviewed run');
END;

CREATE TRIGGER stamp_duty_filings_no_update
BEFORE UPDATE ON stamp_duty_filings
BEGIN
    SELECT RAISE(ABORT, 'stamp duty filings are append-only');
END;

CREATE TRIGGER stamp_duty_filings_no_delete
BEFORE DELETE ON stamp_duty_filings
BEGIN
    SELECT RAISE(ABORT, 'stamp duty filings are append-only');
END;

CREATE TRIGGER stamp_duty_reconciliations_insert_guard
BEFORE INSERT ON stamp_duty_reconciliations
WHEN NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
)
OR NEW.version_no <> (
    SELECT COALESCE(MAX(version_no), 0) + 1 FROM stamp_duty_reconciliations
    WHERE book_id = NEW.book_id AND period = NEW.period
)
OR NOT EXISTS (
    SELECT 1 FROM stamp_duty_runs r
    WHERE r.id = NEW.run_id AND r.firm_id = NEW.firm_id AND r.company_id = NEW.company_id
      AND r.book_id = NEW.book_id AND r.period = NEW.period
      AND r.version_no = NEW.run_version_no AND r.fingerprint = NEW.run_fingerprint
      AND r.status = 'reviewed'
)
BEGIN
    SELECT RAISE(ABORT, 'stamp duty reconciliation must bind to a reviewed run');
END;

CREATE TRIGGER stamp_duty_reconciliations_no_update
BEFORE UPDATE ON stamp_duty_reconciliations
BEGIN
    SELECT RAISE(ABORT, 'stamp duty reconciliations are append-only');
END;

CREATE TRIGGER stamp_duty_reconciliations_no_delete
BEFORE DELETE ON stamp_duty_reconciliations
BEGIN
    SELECT RAISE(ABORT, 'stamp duty reconciliations are append-only');
END;

CREATE TRIGGER stamp_duty_voucher_links_insert_guard
BEFORE INSERT ON stamp_duty_voucher_links
WHEN NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
)
OR NOT EXISTS (
    SELECT 1 FROM stamp_duty_runs r
    WHERE r.id = NEW.run_id AND r.firm_id = NEW.firm_id AND r.company_id = NEW.company_id
      AND r.book_id = NEW.book_id AND r.period = NEW.period
      AND r.version_no = NEW.run_version_no AND r.fingerprint = NEW.run_fingerprint
      AND r.status = 'reviewed'
)
OR NOT EXISTS (
    SELECT 1 FROM manual_review_requests mr
    WHERE mr.id = NEW.request_id AND mr.book_id = NEW.book_id AND mr.command_key = NEW.command_key
)
BEGIN
    SELECT RAISE(ABORT, 'stamp duty voucher link must bind to its reviewed run and manual request');
END;

CREATE TRIGGER stamp_duty_voucher_links_no_update
BEFORE UPDATE ON stamp_duty_voucher_links
BEGIN
    SELECT RAISE(ABORT, 'stamp duty voucher links are append-only');
END;

CREATE TRIGGER stamp_duty_voucher_links_no_delete
BEFORE DELETE ON stamp_duty_voucher_links
BEGIN
    SELECT RAISE(ABORT, 'stamp duty voucher links are append-only');
END;
