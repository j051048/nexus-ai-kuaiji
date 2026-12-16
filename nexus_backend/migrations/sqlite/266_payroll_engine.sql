-- compatibility: incremental
-- H1: payroll and social-insurance engine (synthetic employee data only).
-- Versioned, independently confirmed policy parameters and wage-item rules are
-- stored per book; no statutory rate, bracketing, threshold or contribution
-- ratio is hard-coded here or in the service. Runs are calculated in integer
-- cents by the deterministic engine, reviewed by a person, optionally linked to
-- a manual voucher request that still needs independent review and posting, and
-- payment registration is a manual fact. Nothing is paid or posted automatically.

CREATE TABLE payroll_policy_versions (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    version_no INTEGER NOT NULL CHECK (version_no >= 1),
    title TEXT NOT NULL CHECK (length(trim(title)) BETWEEN 2 AND 200),
    effective_from TEXT NOT NULL CHECK (effective_from GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    effective_to TEXT CHECK (effective_to IS NULL OR effective_to GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'superseded')),
    iit_json TEXT NOT NULL CHECK (json_valid(iit_json) AND length(iit_json) BETWEEN 2 AND 200000),
    social_insurance_json TEXT NOT NULL CHECK (json_valid(social_insurance_json) AND length(social_insurance_json) BETWEEN 2 AND 200000),
    authority TEXT NOT NULL CHECK (length(trim(authority)) BETWEEN 3 AND 300),
    source_ref TEXT NOT NULL DEFAULT '' CHECK (length(source_ref) <= 300),
    basis TEXT NOT NULL CHECK (length(trim(basis)) BETWEEN 3 AND 300),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 500),
    policy_sha256 TEXT NOT NULL CHECK (length(policy_sha256) = 64),
    reason TEXT NOT NULL CHECK (length(trim(reason)) BETWEEN 3 AND 500),
    confirmed_by TEXT REFERENCES users(id),
    confirmed_at TEXT,
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    UNIQUE (book_id, version_no),
    CHECK (
        (status = 'draft' AND confirmed_by IS NULL AND confirmed_at IS NULL AND effective_to IS NULL)
        OR (status = 'active' AND confirmed_by IS NOT NULL AND confirmed_at IS NOT NULL AND effective_to IS NULL)
        OR (status = 'superseded' AND confirmed_by IS NOT NULL AND confirmed_at IS NOT NULL AND effective_to IS NOT NULL)
    ),
    CHECK (effective_to IS NULL OR effective_to >= effective_from),
    CHECK (confirmed_by IS NULL OR confirmed_by <> created_by)
);
CREATE INDEX idx_payroll_policy_versions_scope ON payroll_policy_versions (firm_id, company_id, book_id, status);

CREATE TABLE payroll_items (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    code TEXT NOT NULL CHECK (length(trim(code)) BETWEEN 2 AND 40),
    name TEXT NOT NULL CHECK (length(trim(name)) BETWEEN 2 AND 100),
    category TEXT NOT NULL CHECK (category IN ('earning', 'deduction')),
    calc_kind TEXT NOT NULL CHECK (calc_kind IN ('fixed', 'per_unit', 'percent')),
    description TEXT NOT NULL DEFAULT '' CHECK (length(description) <= 300),
    version_no INTEGER NOT NULL CHECK (version_no >= 1),
    effective_from TEXT NOT NULL CHECK (effective_from GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    effective_to TEXT CHECK (effective_to IS NULL OR effective_to GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'superseded')),
    fixed_cents INTEGER CHECK (fixed_cents IS NULL OR fixed_cents >= 0),
    unit_price_cents INTEGER CHECK (unit_price_cents IS NULL OR unit_price_cents >= 0),
    rate_bp INTEGER CHECK (rate_bp IS NULL OR rate_bp BETWEEN 0 AND 100000),
    reason TEXT NOT NULL CHECK (length(trim(reason)) BETWEEN 3 AND 500),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    ended_by TEXT REFERENCES users(id),
    ended_at TEXT,
    UNIQUE (book_id, code, version_no),
    CHECK ((status = 'active' AND effective_to IS NULL AND ended_by IS NULL AND ended_at IS NULL)
        OR (status = 'superseded' AND effective_to IS NOT NULL AND ended_by IS NOT NULL AND ended_at IS NOT NULL)),
    CHECK (effective_to IS NULL OR effective_to >= effective_from),
    CHECK (
        (calc_kind = 'fixed' AND fixed_cents IS NOT NULL AND unit_price_cents IS NULL AND rate_bp IS NULL)
        OR (calc_kind = 'per_unit' AND unit_price_cents IS NOT NULL AND fixed_cents IS NULL AND rate_bp IS NULL)
        OR (calc_kind = 'percent' AND rate_bp IS NOT NULL AND fixed_cents IS NULL AND unit_price_cents IS NULL)
    )
);
CREATE INDEX idx_payroll_items_scope ON payroll_items (firm_id, company_id, book_id, code, status);

CREATE TABLE payroll_employees (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    code TEXT NOT NULL CHECK (length(trim(code)) BETWEEN 2 AND 60),
    name TEXT NOT NULL CHECK (length(trim(name)) BETWEEN 2 AND 100),
    department TEXT NOT NULL DEFAULT '' CHECK (length(department) <= 100),
    position TEXT NOT NULL DEFAULT '' CHECK (length(position) <= 100),
    hired_on TEXT NOT NULL CHECK (hired_on GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    id_number_masked TEXT NOT NULL DEFAULT '' CHECK (length(id_number_masked) <= 40),
    bank_account_masked TEXT NOT NULL DEFAULT '' CHECK (length(bank_account_masked) <= 40),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 300),
    data_basis TEXT NOT NULL CHECK (data_basis = 'synthetic'),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    UNIQUE (book_id, code)
);
CREATE INDEX idx_payroll_employees_scope ON payroll_employees (firm_id, company_id, book_id);

CREATE TABLE payroll_runs (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    period TEXT NOT NULL CHECK (period GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    version_no INTEGER NOT NULL CHECK (version_no >= 1),
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'reviewed')),
    policy_version_id TEXT NOT NULL REFERENCES payroll_policy_versions(id),
    policy_version_no INTEGER NOT NULL CHECK (policy_version_no >= 1),
    policy_sha256 TEXT NOT NULL CHECK (length(policy_sha256) = 64),
    employee_count INTEGER NOT NULL CHECK (employee_count >= 0),
    gross_cents INTEGER NOT NULL CHECK (gross_cents >= 0),
    deduction_cents INTEGER NOT NULL CHECK (deduction_cents >= 0),
    employee_si_cents INTEGER NOT NULL CHECK (employee_si_cents >= 0),
    taxable_cents INTEGER NOT NULL CHECK (taxable_cents >= 0),
    iit_cents INTEGER NOT NULL CHECK (iit_cents >= 0),
    net_pay_cents INTEGER NOT NULL CHECK (net_pay_cents >= 0),
    employer_si_cents INTEGER NOT NULL CHECK (employer_si_cents >= 0),
    employer_cost_cents INTEGER NOT NULL CHECK (employer_cost_cents >= 0),
    lines_sha256 TEXT NOT NULL CHECK (length(lines_sha256) = 64),
    snapshot_json TEXT NOT NULL CHECK (json_valid(snapshot_json) AND length(snapshot_json) BETWEEN 2 AND 2000000),
    fingerprint TEXT NOT NULL CHECK (length(fingerprint) = 64),
    reason TEXT NOT NULL CHECK (length(trim(reason)) BETWEEN 3 AND 500),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    reviewed_by TEXT REFERENCES users(id),
    reviewed_at TEXT,
    review_note TEXT NOT NULL DEFAULT '' CHECK (length(review_note) <= 500),
    UNIQUE (book_id, period, version_no),
    CHECK ((status = 'draft' AND reviewed_by IS NULL AND reviewed_at IS NULL AND review_note = '')
        OR (status = 'reviewed' AND reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL AND reviewed_by <> created_by)),
    CHECK (employer_cost_cents = gross_cents + employer_si_cents),
    CHECK (net_pay_cents = gross_cents - deduction_cents - employee_si_cents - iit_cents)
);
CREATE INDEX idx_payroll_runs_scope ON payroll_runs (firm_id, company_id, book_id, period, version_no);

CREATE TABLE payroll_run_lines (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    run_id TEXT NOT NULL REFERENCES payroll_runs(id),
    line_no INTEGER NOT NULL CHECK (line_no >= 1),
    employee_id TEXT NOT NULL REFERENCES payroll_employees(id),
    employee_code TEXT NOT NULL CHECK (length(trim(employee_code)) BETWEEN 2 AND 60),
    employee_name TEXT NOT NULL CHECK (length(trim(employee_name)) BETWEEN 2 AND 100),
    department TEXT NOT NULL DEFAULT '' CHECK (length(department) <= 100),
    base_salary_cents INTEGER NOT NULL CHECK (base_salary_cents >= 0),
    earnings_json TEXT NOT NULL CHECK (json_valid(earnings_json) AND length(earnings_json) BETWEEN 2 AND 200000),
    deductions_json TEXT NOT NULL CHECK (json_valid(deductions_json) AND length(deductions_json) BETWEEN 2 AND 200000),
    gross_cents INTEGER NOT NULL CHECK (gross_cents >= 0),
    deduction_cents INTEGER NOT NULL CHECK (deduction_cents >= 0),
    si_base_cents INTEGER NOT NULL CHECK (si_base_cents >= 0),
    si_lines_json TEXT NOT NULL CHECK (json_valid(si_lines_json) AND length(si_lines_json) BETWEEN 2 AND 200000),
    employee_si_cents INTEGER NOT NULL CHECK (employee_si_cents >= 0),
    employer_si_cents INTEGER NOT NULL CHECK (employer_si_cents >= 0),
    taxable_cents INTEGER NOT NULL CHECK (taxable_cents >= 0),
    bracket_seq INTEGER CHECK (bracket_seq IS NULL OR bracket_seq >= 1),
    iit_rate_bp INTEGER CHECK (iit_rate_bp IS NULL OR iit_rate_bp BETWEEN 0 AND 100000),
    iit_quick_deduction_cents INTEGER CHECK (iit_quick_deduction_cents IS NULL OR iit_quick_deduction_cents >= 0),
    iit_cents INTEGER NOT NULL CHECK (iit_cents >= 0),
    net_pay_cents INTEGER NOT NULL CHECK (net_pay_cents >= 0),
    employer_cost_cents INTEGER NOT NULL CHECK (employer_cost_cents >= 0),
    fingerprint TEXT NOT NULL CHECK (length(fingerprint) = 64),
    created_at TEXT NOT NULL,
    UNIQUE (run_id, employee_id),
    UNIQUE (run_id, line_no),
    CHECK (employer_cost_cents = gross_cents + employer_si_cents),
    CHECK (net_pay_cents = gross_cents - deduction_cents - employee_si_cents - iit_cents)
);
CREATE INDEX idx_payroll_run_lines_scope ON payroll_run_lines (firm_id, company_id, book_id, run_id);

CREATE TABLE payroll_payments (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    run_id TEXT NOT NULL REFERENCES payroll_runs(id),
    run_version_no INTEGER NOT NULL CHECK (run_version_no >= 1),
    run_fingerprint TEXT NOT NULL CHECK (length(run_fingerprint) = 64),
    period TEXT NOT NULL CHECK (period GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
    paid_on TEXT NOT NULL CHECK (paid_on GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    external_ref TEXT NOT NULL CHECK (length(trim(external_ref)) BETWEEN 3 AND 100),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 300),
    confirmed INTEGER NOT NULL CHECK (confirmed = 1),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    UNIQUE (book_id, run_id),
    UNIQUE (book_id, external_ref)
);
CREATE INDEX idx_payroll_payments_scope ON payroll_payments (firm_id, company_id, book_id, period, run_id);

CREATE TABLE payroll_voucher_links (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    period TEXT NOT NULL CHECK (period GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    run_id TEXT NOT NULL REFERENCES payroll_runs(id),
    run_version_no INTEGER NOT NULL CHECK (run_version_no >= 1),
    run_fingerprint TEXT NOT NULL CHECK (length(run_fingerprint) = 64),
    voucher_kind TEXT NOT NULL CHECK (voucher_kind IN ('accrual', 'payment')),
    command_key TEXT NOT NULL CHECK (length(trim(command_key)) BETWEEN 8 AND 120),
    request_id TEXT NOT NULL REFERENCES manual_review_requests(id),
    total_cents INTEGER NOT NULL CHECK (total_cents >= 0),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    UNIQUE (book_id, run_id, voucher_kind),
    UNIQUE (book_id, command_key)
);
CREATE INDEX idx_payroll_voucher_links_scope ON payroll_voucher_links (firm_id, company_id, book_id, period, run_id);

CREATE TABLE payroll_events (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    object_kind TEXT NOT NULL CHECK (object_kind IN ('policy', 'item', 'employee', 'run', 'payment', 'voucher_link')),
    object_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK (length(trim(action)) BETWEEN 2 AND 80),
    actor_id TEXT NOT NULL REFERENCES users(id),
    details_json TEXT NOT NULL CHECK (json_valid(details_json) AND length(details_json) BETWEEN 2 AND 200000),
    created_at TEXT NOT NULL
);
CREATE INDEX idx_payroll_events_scope ON payroll_events (firm_id, company_id, book_id, object_kind, object_id, created_at);

-- Guards ----------------------------------------------------------------------

CREATE TRIGGER payroll_policy_versions_insert_guard
BEFORE INSERT ON payroll_policy_versions
WHEN NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
)
OR NEW.status <> 'draft' OR NEW.effective_to IS NOT NULL
OR NEW.confirmed_by IS NOT NULL OR NEW.confirmed_at IS NOT NULL
OR NEW.version_no <> (
    SELECT COALESCE(MAX(version_no), 0) + 1 FROM payroll_policy_versions WHERE book_id = NEW.book_id
)
OR EXISTS (
    SELECT 1 FROM payroll_policy_versions
    WHERE book_id = NEW.book_id AND status = 'draft'
)
OR NEW.effective_from <= COALESCE(
    (SELECT MAX(effective_from) FROM payroll_policy_versions WHERE book_id = NEW.book_id), ''
)
BEGIN
    SELECT RAISE(ABORT, 'payroll policy version must be a new draft with a later effective month');
END;

CREATE TRIGGER payroll_policy_versions_update_guard
BEFORE UPDATE ON payroll_policy_versions
WHEN (
    OLD.status = 'draft' AND (
        NEW.status <> 'active'
        OR NEW.confirmed_by IS NULL OR NEW.confirmed_at IS NULL
        OR NEW.confirmed_by = OLD.created_by
        OR NEW.effective_to IS NOT NULL
        OR NEW.id IS NOT OLD.id
        OR NEW.firm_id IS NOT OLD.firm_id
        OR NEW.company_id IS NOT OLD.company_id
        OR NEW.book_id IS NOT OLD.book_id
        OR NEW.version_no IS NOT OLD.version_no
        OR NEW.title IS NOT OLD.title
        OR NEW.effective_from IS NOT OLD.effective_from
        OR NEW.iit_json IS NOT OLD.iit_json
        OR NEW.social_insurance_json IS NOT OLD.social_insurance_json
        OR NEW.authority IS NOT OLD.authority
        OR NEW.source_ref IS NOT OLD.source_ref
        OR NEW.basis IS NOT OLD.basis
        OR NEW.note IS NOT OLD.note
        OR NEW.policy_sha256 IS NOT OLD.policy_sha256
        OR NEW.reason IS NOT OLD.reason
        OR NEW.created_by IS NOT OLD.created_by
        OR NEW.created_at IS NOT OLD.created_at
    )
) OR (
    OLD.status = 'active' AND (
        NEW.status <> 'superseded'
        OR NEW.confirmed_by IS NOT OLD.confirmed_by
        OR NEW.confirmed_at IS NOT OLD.confirmed_at
        OR NEW.effective_to IS NULL
        OR NEW.effective_to < OLD.effective_from
        OR NEW.id IS NOT OLD.id
        OR NEW.firm_id IS NOT OLD.firm_id
        OR NEW.company_id IS NOT OLD.company_id
        OR NEW.book_id IS NOT OLD.book_id
        OR NEW.version_no IS NOT OLD.version_no
        OR NEW.title IS NOT OLD.title
        OR NEW.effective_from IS NOT OLD.effective_from
        OR NEW.iit_json IS NOT OLD.iit_json
        OR NEW.social_insurance_json IS NOT OLD.social_insurance_json
        OR NEW.authority IS NOT OLD.authority
        OR NEW.source_ref IS NOT OLD.source_ref
        OR NEW.basis IS NOT OLD.basis
        OR NEW.note IS NOT OLD.note
        OR NEW.policy_sha256 IS NOT OLD.policy_sha256
        OR NEW.reason IS NOT OLD.reason
        OR NEW.created_by IS NOT OLD.created_by
        OR NEW.created_at IS NOT OLD.created_at
    )
) OR OLD.status = 'superseded'
BEGIN
    SELECT RAISE(ABORT, 'payroll policy version can only be confirmed or superseded once with immutable content');
END;

CREATE TRIGGER payroll_policy_versions_no_delete
BEFORE DELETE ON payroll_policy_versions
BEGIN
    SELECT RAISE(ABORT, 'payroll policy versions are never deleted');
END;

CREATE TRIGGER payroll_items_insert_guard
BEFORE INSERT ON payroll_items
WHEN NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
)
OR NEW.status <> 'active' OR NEW.effective_to IS NOT NULL
OR NEW.ended_by IS NOT NULL OR NEW.ended_at IS NOT NULL
OR NEW.version_no <> (
    SELECT COALESCE(MAX(version_no), 0) + 1 FROM payroll_items
    WHERE book_id = NEW.book_id AND code = NEW.code
)
OR EXISTS (SELECT 1 FROM payroll_items WHERE book_id = NEW.book_id AND code = NEW.code AND status = 'active')
OR NEW.effective_from <= COALESCE(
    (SELECT MAX(effective_from) FROM payroll_items WHERE book_id = NEW.book_id AND code = NEW.code), ''
)
BEGIN
    SELECT RAISE(ABORT, 'payroll item rule must be a new active version with a later effective month');
END;

CREATE TRIGGER payroll_items_supersede_guard
BEFORE UPDATE ON payroll_items
WHEN OLD.status <> 'active' OR NEW.status <> 'superseded'
  OR NEW.id IS NOT OLD.id
  OR NEW.firm_id IS NOT OLD.firm_id
  OR NEW.company_id IS NOT OLD.company_id
  OR NEW.book_id IS NOT OLD.book_id
  OR NEW.code IS NOT OLD.code
  OR NEW.name IS NOT OLD.name
  OR NEW.category IS NOT OLD.category
  OR NEW.calc_kind IS NOT OLD.calc_kind
  OR NEW.description IS NOT OLD.description
  OR NEW.version_no IS NOT OLD.version_no
  OR NEW.effective_from IS NOT OLD.effective_from
  OR NEW.fixed_cents IS NOT OLD.fixed_cents
  OR NEW.unit_price_cents IS NOT OLD.unit_price_cents
  OR NEW.rate_bp IS NOT OLD.rate_bp
  OR NEW.reason IS NOT OLD.reason
  OR NEW.created_by IS NOT OLD.created_by
  OR NEW.created_at IS NOT OLD.created_at
  OR NEW.effective_to IS NULL OR NEW.effective_to < OLD.effective_from
  OR NEW.ended_by IS NULL OR NEW.ended_at IS NULL
BEGIN
    SELECT RAISE(ABORT, 'payroll item rule can only be superseded once with immutable content');
END;

CREATE TRIGGER payroll_items_no_delete
BEFORE DELETE ON payroll_items
BEGIN
    SELECT RAISE(ABORT, 'payroll item rules are never deleted');
END;

CREATE TRIGGER payroll_employees_insert_guard
BEFORE INSERT ON payroll_employees
WHEN NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
)
OR NEW.data_basis <> 'synthetic'
BEGIN
    SELECT RAISE(ABORT, 'payroll employees must belong to the book and be synthetic data');
END;

CREATE TRIGGER payroll_employees_no_update
BEFORE UPDATE ON payroll_employees
BEGIN
    SELECT RAISE(ABORT, 'payroll employees are immutable');
END;

CREATE TRIGGER payroll_employees_no_delete
BEFORE DELETE ON payroll_employees
BEGIN
    SELECT RAISE(ABORT, 'payroll employees are never deleted');
END;

CREATE TRIGGER payroll_runs_insert_guard
BEFORE INSERT ON payroll_runs
WHEN NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
)
OR NEW.status <> 'draft'
OR NEW.reviewed_by IS NOT NULL OR NEW.reviewed_at IS NOT NULL OR NEW.review_note <> ''
OR NEW.version_no <> (
    SELECT COALESCE(MAX(version_no), 0) + 1 FROM payroll_runs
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
OR NOT EXISTS (
    SELECT 1 FROM payroll_policy_versions p
    WHERE p.id = NEW.policy_version_id AND p.firm_id = NEW.firm_id
      AND p.company_id = NEW.company_id AND p.book_id = NEW.book_id
      AND p.version_no = NEW.policy_version_no AND p.policy_sha256 = NEW.policy_sha256
      AND p.effective_from <= NEW.period
      AND (p.effective_to IS NULL OR p.effective_to >= NEW.period)
)
BEGIN
    SELECT RAISE(ABORT, 'payroll run must be a new draft for the open book period with an effective policy version');
END;

CREATE TRIGGER payroll_runs_review_guard
BEFORE UPDATE ON payroll_runs
WHEN OLD.status <> 'draft' OR NEW.status <> 'reviewed'
  OR NEW.id IS NOT OLD.id
  OR NEW.firm_id IS NOT OLD.firm_id
  OR NEW.company_id IS NOT OLD.company_id
  OR NEW.book_id IS NOT OLD.book_id
  OR NEW.period IS NOT OLD.period
  OR NEW.version_no IS NOT OLD.version_no
  OR NEW.policy_version_id IS NOT OLD.policy_version_id
  OR NEW.policy_version_no IS NOT OLD.policy_version_no
  OR NEW.policy_sha256 IS NOT OLD.policy_sha256
  OR NEW.employee_count IS NOT OLD.employee_count
  OR NEW.gross_cents IS NOT OLD.gross_cents
  OR NEW.deduction_cents IS NOT OLD.deduction_cents
  OR NEW.employee_si_cents IS NOT OLD.employee_si_cents
  OR NEW.taxable_cents IS NOT OLD.taxable_cents
  OR NEW.iit_cents IS NOT OLD.iit_cents
  OR NEW.net_pay_cents IS NOT OLD.net_pay_cents
  OR NEW.employer_si_cents IS NOT OLD.employer_si_cents
  OR NEW.employer_cost_cents IS NOT OLD.employer_cost_cents
  OR NEW.lines_sha256 IS NOT OLD.lines_sha256
  OR NEW.snapshot_json IS NOT OLD.snapshot_json
  OR NEW.fingerprint IS NOT OLD.fingerprint
  OR NEW.reason IS NOT OLD.reason
  OR NEW.created_by IS NOT OLD.created_by
  OR NEW.created_at IS NOT OLD.created_at
  OR NEW.reviewed_by IS NULL OR NEW.reviewed_at IS NULL
  OR NEW.reviewed_by = OLD.created_by
BEGIN
    SELECT RAISE(ABORT, 'payroll run can only be reviewed once by an independent reviewer');
END;

CREATE TRIGGER payroll_runs_no_delete
BEFORE DELETE ON payroll_runs
BEGIN
    SELECT RAISE(ABORT, 'payroll runs are never deleted');
END;

CREATE TRIGGER payroll_run_lines_insert_guard
BEFORE INSERT ON payroll_run_lines
WHEN NOT EXISTS (
    SELECT 1 FROM payroll_runs r
    WHERE r.id = NEW.run_id AND r.firm_id = NEW.firm_id
      AND r.company_id = NEW.company_id AND r.book_id = NEW.book_id
      AND r.status = 'draft'
)
OR NOT EXISTS (
    SELECT 1 FROM payroll_employees e
    WHERE e.id = NEW.employee_id AND e.firm_id = NEW.firm_id
      AND e.company_id = NEW.company_id AND e.book_id = NEW.book_id
      AND e.code = NEW.employee_code
)
BEGIN
    SELECT RAISE(ABORT, 'payroll run lines must belong to a draft run and a synthetic employee of the book');
END;

CREATE TRIGGER payroll_run_lines_no_update
BEFORE UPDATE ON payroll_run_lines
BEGIN
    SELECT RAISE(ABORT, 'payroll run lines are immutable');
END;

CREATE TRIGGER payroll_run_lines_no_delete
BEFORE DELETE ON payroll_run_lines
BEGIN
    SELECT RAISE(ABORT, 'payroll run lines are never deleted');
END;

CREATE TRIGGER payroll_payments_insert_guard
BEFORE INSERT ON payroll_payments
WHEN NOT EXISTS (
    SELECT 1 FROM payroll_runs r
    WHERE r.id = NEW.run_id AND r.firm_id = NEW.firm_id
      AND r.company_id = NEW.company_id AND r.book_id = NEW.book_id
      AND r.period = NEW.period AND r.version_no = NEW.run_version_no
      AND r.fingerprint = NEW.run_fingerprint AND r.status = 'reviewed'
      AND r.net_pay_cents = NEW.amount_cents
)
OR NEW.confirmed <> 1
OR substr(NEW.paid_on, 1, 7) <> NEW.period
OR NEW.period <> (SELECT b.period FROM books b WHERE b.id = NEW.book_id)
OR NEW.run_version_no <> (
    SELECT COALESCE(MAX(version_no), 0) FROM payroll_runs
    WHERE book_id = NEW.book_id AND period = NEW.period AND status = 'reviewed'
)
OR NOT EXISTS (
    SELECT 1 FROM periods p
    WHERE p.book_id = NEW.book_id AND p.period = NEW.period AND p.status = 'open'
)
OR EXISTS (
    SELECT 1 FROM internal_period_locks l
    WHERE l.book_id = NEW.book_id AND l.period = NEW.period
)
BEGIN
    SELECT RAISE(ABORT, 'payroll payment must register the exact latest reviewed run net amount in the open period');
END;

CREATE TRIGGER payroll_payments_no_update
BEFORE UPDATE ON payroll_payments
BEGIN
    SELECT RAISE(ABORT, 'payroll payments are append-only');
END;

CREATE TRIGGER payroll_payments_no_delete
BEFORE DELETE ON payroll_payments
BEGIN
    SELECT RAISE(ABORT, 'payroll payments are never deleted');
END;

CREATE TRIGGER payroll_voucher_links_insert_guard
BEFORE INSERT ON payroll_voucher_links
WHEN NOT EXISTS (
    SELECT 1 FROM payroll_runs r
    WHERE r.id = NEW.run_id AND r.firm_id = NEW.firm_id
      AND r.company_id = NEW.company_id AND r.book_id = NEW.book_id
      AND r.period = NEW.period AND r.version_no = NEW.run_version_no
      AND r.fingerprint = NEW.run_fingerprint AND r.status = 'reviewed'
)
OR NEW.run_version_no <> (
    SELECT COALESCE(MAX(version_no), 0) FROM payroll_runs
    WHERE book_id = NEW.book_id AND period = NEW.period AND status = 'reviewed'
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
OR NOT EXISTS (
    SELECT 1 FROM manual_review_requests mr
    WHERE mr.id = NEW.request_id AND mr.book_id = NEW.book_id
      AND mr.command_key = NEW.command_key
)
OR (NEW.voucher_kind = 'payment' AND NOT EXISTS (
    SELECT 1 FROM payroll_payments pp
    WHERE pp.book_id = NEW.book_id AND pp.run_id = NEW.run_id
))
BEGIN
    SELECT RAISE(ABORT, 'payroll voucher link must bind the latest reviewed run to a matching manual review request');
END;

CREATE TRIGGER payroll_voucher_links_no_update
BEFORE UPDATE ON payroll_voucher_links
BEGIN
    SELECT RAISE(ABORT, 'payroll voucher links are append-only');
END;

CREATE TRIGGER payroll_voucher_links_no_delete
BEFORE DELETE ON payroll_voucher_links
BEGIN
    SELECT RAISE(ABORT, 'payroll voucher links are never deleted');
END;

CREATE TRIGGER payroll_events_insert_guard
BEFORE INSERT ON payroll_events
WHEN NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
)
BEGIN
    SELECT RAISE(ABORT, 'payroll event book scope mismatch');
END;

CREATE TRIGGER payroll_events_no_update
BEFORE UPDATE ON payroll_events
BEGIN
    SELECT RAISE(ABORT, 'payroll events are append-only');
END;

CREATE TRIGGER payroll_events_no_delete
BEFORE DELETE ON payroll_events
BEGIN
    SELECT RAISE(ABORT, 'payroll events are never deleted');
END;
