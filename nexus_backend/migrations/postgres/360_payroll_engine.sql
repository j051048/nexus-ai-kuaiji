-- compatibility: incremental
-- H1: payroll and social-insurance engine (synthetic employee data only).
-- Mirrors 266_payroll_engine.sql: versioned, independently confirmed policy
-- parameters and wage-item rules, synthetic employees, deterministic integer
-- cent runs, human review, manual payment registration and links to the
-- existing manual-voucher review request. No statutory rate is hard-coded.
-- Nothing here pays, files or posts automatically; historical migrations stay
-- byte-for-byte untouched.
SET LOCAL search_path=accounting,pg_catalog;

CREATE TABLE IF NOT EXISTS accounting.payroll_policy_versions (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    version_no INTEGER NOT NULL CHECK (version_no >= 1),
    title TEXT NOT NULL CHECK (char_length(btrim(title)) BETWEEN 2 AND 200),
    effective_from TEXT NOT NULL CHECK (effective_from ~ '^[0-9]{4}-[0-9]{2}$'),
    effective_to TEXT CHECK (effective_to IS NULL OR effective_to ~ '^[0-9]{4}-[0-9]{2}$'),
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'superseded')),
    iit_json TEXT NOT NULL CHECK (char_length(iit_json) BETWEEN 2 AND 200000),
    social_insurance_json TEXT NOT NULL CHECK (char_length(social_insurance_json) BETWEEN 2 AND 200000),
    authority TEXT NOT NULL CHECK (char_length(btrim(authority)) BETWEEN 3 AND 300),
    source_ref TEXT NOT NULL DEFAULT '' CHECK (char_length(source_ref) <= 300),
    basis TEXT NOT NULL CHECK (char_length(btrim(basis)) BETWEEN 3 AND 300),
    note TEXT NOT NULL DEFAULT '' CHECK (char_length(note) <= 500),
    policy_sha256 TEXT NOT NULL CHECK (char_length(policy_sha256) = 64),
    reason TEXT NOT NULL CHECK (char_length(btrim(reason)) BETWEEN 3 AND 500),
    confirmed_by TEXT REFERENCES accounting.users(id),
    confirmed_at TEXT,
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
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
CREATE INDEX IF NOT EXISTS idx_payroll_policy_versions_scope
    ON accounting.payroll_policy_versions (firm_id, company_id, book_id, status);

CREATE TABLE IF NOT EXISTS accounting.payroll_items (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    code TEXT NOT NULL CHECK (char_length(btrim(code)) BETWEEN 2 AND 40),
    name TEXT NOT NULL CHECK (char_length(btrim(name)) BETWEEN 2 AND 100),
    category TEXT NOT NULL CHECK (category IN ('earning', 'deduction')),
    calc_kind TEXT NOT NULL CHECK (calc_kind IN ('fixed', 'per_unit', 'percent')),
    description TEXT NOT NULL DEFAULT '' CHECK (char_length(description) <= 300),
    version_no INTEGER NOT NULL CHECK (version_no >= 1),
    effective_from TEXT NOT NULL CHECK (effective_from ~ '^[0-9]{4}-[0-9]{2}$'),
    effective_to TEXT CHECK (effective_to IS NULL OR effective_to ~ '^[0-9]{4}-[0-9]{2}$'),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'superseded')),
    fixed_cents BIGINT CHECK (fixed_cents IS NULL OR fixed_cents >= 0),
    unit_price_cents BIGINT CHECK (unit_price_cents IS NULL OR unit_price_cents >= 0),
    rate_bp INTEGER CHECK (rate_bp IS NULL OR rate_bp BETWEEN 0 AND 100000),
    reason TEXT NOT NULL CHECK (char_length(btrim(reason)) BETWEEN 3 AND 500),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    ended_by TEXT REFERENCES accounting.users(id),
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
CREATE INDEX IF NOT EXISTS idx_payroll_items_scope
    ON accounting.payroll_items (firm_id, company_id, book_id, code, status);

CREATE TABLE IF NOT EXISTS accounting.payroll_employees (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    code TEXT NOT NULL CHECK (char_length(btrim(code)) BETWEEN 2 AND 60),
    name TEXT NOT NULL CHECK (char_length(btrim(name)) BETWEEN 2 AND 100),
    department TEXT NOT NULL DEFAULT '' CHECK (char_length(department) <= 100),
    position TEXT NOT NULL DEFAULT '' CHECK (char_length(position) <= 100),
    hired_on TEXT NOT NULL CHECK (hired_on ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'),
    id_number_masked TEXT NOT NULL DEFAULT '' CHECK (char_length(id_number_masked) <= 40),
    bank_account_masked TEXT NOT NULL DEFAULT '' CHECK (char_length(bank_account_masked) <= 40),
    note TEXT NOT NULL DEFAULT '' CHECK (char_length(note) <= 300),
    data_basis TEXT NOT NULL CHECK (data_basis = 'synthetic'),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    UNIQUE (book_id, code)
);
CREATE INDEX IF NOT EXISTS idx_payroll_employees_scope
    ON accounting.payroll_employees (firm_id, company_id, book_id);

CREATE TABLE IF NOT EXISTS accounting.payroll_runs (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    period TEXT NOT NULL CHECK (period ~ '^[0-9]{4}-[0-9]{2}$'),
    version_no INTEGER NOT NULL CHECK (version_no >= 1),
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'reviewed')),
    policy_version_id TEXT NOT NULL REFERENCES accounting.payroll_policy_versions(id),
    policy_version_no INTEGER NOT NULL CHECK (policy_version_no >= 1),
    policy_sha256 TEXT NOT NULL CHECK (char_length(policy_sha256) = 64),
    employee_count INTEGER NOT NULL CHECK (employee_count >= 0),
    gross_cents BIGINT NOT NULL CHECK (gross_cents >= 0),
    deduction_cents BIGINT NOT NULL CHECK (deduction_cents >= 0),
    employee_si_cents BIGINT NOT NULL CHECK (employee_si_cents >= 0),
    taxable_cents BIGINT NOT NULL CHECK (taxable_cents >= 0),
    iit_cents BIGINT NOT NULL CHECK (iit_cents >= 0),
    net_pay_cents BIGINT NOT NULL CHECK (net_pay_cents >= 0),
    employer_si_cents BIGINT NOT NULL CHECK (employer_si_cents >= 0),
    employer_cost_cents BIGINT NOT NULL CHECK (employer_cost_cents >= 0),
    lines_sha256 TEXT NOT NULL CHECK (char_length(lines_sha256) = 64),
    snapshot_json TEXT NOT NULL CHECK (char_length(snapshot_json) BETWEEN 2 AND 2000000),
    fingerprint TEXT NOT NULL CHECK (char_length(fingerprint) = 64),
    reason TEXT NOT NULL CHECK (char_length(btrim(reason)) BETWEEN 3 AND 500),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    reviewed_by TEXT REFERENCES accounting.users(id),
    reviewed_at TEXT,
    review_note TEXT NOT NULL DEFAULT '' CHECK (char_length(review_note) <= 500),
    UNIQUE (book_id, period, version_no),
    CHECK ((status = 'draft' AND reviewed_by IS NULL AND reviewed_at IS NULL AND review_note = '')
        OR (status = 'reviewed' AND reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL AND reviewed_by <> created_by)),
    CHECK (employer_cost_cents = gross_cents + employer_si_cents),
    CHECK (net_pay_cents = gross_cents - deduction_cents - employee_si_cents - iit_cents)
);
CREATE INDEX IF NOT EXISTS idx_payroll_runs_scope
    ON accounting.payroll_runs (firm_id, company_id, book_id, period, version_no);

CREATE TABLE IF NOT EXISTS accounting.payroll_run_lines (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    run_id TEXT NOT NULL REFERENCES accounting.payroll_runs(id),
    line_no INTEGER NOT NULL CHECK (line_no >= 1),
    employee_id TEXT NOT NULL REFERENCES accounting.payroll_employees(id),
    employee_code TEXT NOT NULL CHECK (char_length(btrim(employee_code)) BETWEEN 2 AND 60),
    employee_name TEXT NOT NULL CHECK (char_length(btrim(employee_name)) BETWEEN 2 AND 100),
    department TEXT NOT NULL DEFAULT '' CHECK (char_length(department) <= 100),
    base_salary_cents BIGINT NOT NULL CHECK (base_salary_cents >= 0),
    earnings_json TEXT NOT NULL CHECK (char_length(earnings_json) BETWEEN 2 AND 200000),
    deductions_json TEXT NOT NULL CHECK (char_length(deductions_json) BETWEEN 2 AND 200000),
    gross_cents BIGINT NOT NULL CHECK (gross_cents >= 0),
    deduction_cents BIGINT NOT NULL CHECK (deduction_cents >= 0),
    si_base_cents BIGINT NOT NULL CHECK (si_base_cents >= 0),
    si_lines_json TEXT NOT NULL CHECK (char_length(si_lines_json) BETWEEN 2 AND 200000),
    employee_si_cents BIGINT NOT NULL CHECK (employee_si_cents >= 0),
    employer_si_cents BIGINT NOT NULL CHECK (employer_si_cents >= 0),
    taxable_cents BIGINT NOT NULL CHECK (taxable_cents >= 0),
    bracket_seq INTEGER CHECK (bracket_seq IS NULL OR bracket_seq >= 1),
    iit_rate_bp INTEGER CHECK (iit_rate_bp IS NULL OR iit_rate_bp BETWEEN 0 AND 100000),
    iit_quick_deduction_cents BIGINT CHECK (iit_quick_deduction_cents IS NULL OR iit_quick_deduction_cents >= 0),
    iit_cents BIGINT NOT NULL CHECK (iit_cents >= 0),
    net_pay_cents BIGINT NOT NULL CHECK (net_pay_cents >= 0),
    employer_cost_cents BIGINT NOT NULL CHECK (employer_cost_cents >= 0),
    fingerprint TEXT NOT NULL CHECK (char_length(fingerprint) = 64),
    created_at TEXT NOT NULL,
    UNIQUE (run_id, employee_id),
    UNIQUE (run_id, line_no),
    CHECK (employer_cost_cents = gross_cents + employer_si_cents),
    CHECK (net_pay_cents = gross_cents - deduction_cents - employee_si_cents - iit_cents)
);
CREATE INDEX IF NOT EXISTS idx_payroll_run_lines_scope
    ON accounting.payroll_run_lines (firm_id, company_id, book_id, run_id);

CREATE TABLE IF NOT EXISTS accounting.payroll_payments (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    run_id TEXT NOT NULL REFERENCES accounting.payroll_runs(id),
    run_version_no INTEGER NOT NULL CHECK (run_version_no >= 1),
    run_fingerprint TEXT NOT NULL CHECK (char_length(run_fingerprint) = 64),
    period TEXT NOT NULL CHECK (period ~ '^[0-9]{4}-[0-9]{2}$'),
    amount_cents BIGINT NOT NULL CHECK (amount_cents >= 0),
    paid_on TEXT NOT NULL CHECK (paid_on ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'),
    external_ref TEXT NOT NULL CHECK (char_length(btrim(external_ref)) BETWEEN 3 AND 100),
    note TEXT NOT NULL DEFAULT '' CHECK (char_length(note) <= 300),
    confirmed INTEGER NOT NULL CHECK (confirmed = 1),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    UNIQUE (book_id, run_id),
    UNIQUE (book_id, external_ref)
);
CREATE INDEX IF NOT EXISTS idx_payroll_payments_scope
    ON accounting.payroll_payments (firm_id, company_id, book_id, period, run_id);

CREATE TABLE IF NOT EXISTS accounting.payroll_voucher_links (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    period TEXT NOT NULL CHECK (period ~ '^[0-9]{4}-[0-9]{2}$'),
    run_id TEXT NOT NULL REFERENCES accounting.payroll_runs(id),
    run_version_no INTEGER NOT NULL CHECK (run_version_no >= 1),
    run_fingerprint TEXT NOT NULL CHECK (char_length(run_fingerprint) = 64),
    voucher_kind TEXT NOT NULL CHECK (voucher_kind IN ('accrual', 'payment')),
    command_key TEXT NOT NULL CHECK (char_length(btrim(command_key)) BETWEEN 8 AND 120),
    request_id TEXT NOT NULL REFERENCES accounting.manual_review_requests(id),
    total_cents BIGINT NOT NULL CHECK (total_cents >= 0),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    UNIQUE (book_id, run_id, voucher_kind),
    UNIQUE (book_id, command_key)
);
CREATE INDEX IF NOT EXISTS idx_payroll_voucher_links_scope
    ON accounting.payroll_voucher_links (firm_id, company_id, book_id, period, run_id);

CREATE TABLE IF NOT EXISTS accounting.payroll_events (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    object_kind TEXT NOT NULL CHECK (object_kind IN ('policy', 'item', 'employee', 'run', 'payment', 'voucher_link')),
    object_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK (char_length(btrim(action)) BETWEEN 2 AND 80),
    actor_id TEXT NOT NULL REFERENCES accounting.users(id),
    details_json TEXT NOT NULL CHECK (char_length(details_json) BETWEEN 2 AND 200000),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_payroll_events_scope
    ON accounting.payroll_events (firm_id, company_id, book_id, object_kind, object_id, created_at);

-- Row level security -----------------------------------------------------------
ALTER TABLE accounting.payroll_policy_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.payroll_policy_versions FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS payroll_policy_versions_tenant ON accounting.payroll_policy_versions;
CREATE POLICY payroll_policy_versions_tenant
    ON accounting.payroll_policy_versions
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.payroll_policy_versions
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.payroll_policy_versions TO accounting_app;

ALTER TABLE accounting.payroll_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.payroll_items FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS payroll_items_tenant ON accounting.payroll_items;
CREATE POLICY payroll_items_tenant
    ON accounting.payroll_items
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.payroll_items
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.payroll_items TO accounting_app;

ALTER TABLE accounting.payroll_employees ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.payroll_employees FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS payroll_employees_tenant ON accounting.payroll_employees;
CREATE POLICY payroll_employees_tenant
    ON accounting.payroll_employees
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.payroll_employees
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.payroll_employees TO accounting_app;

ALTER TABLE accounting.payroll_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.payroll_runs FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS payroll_runs_tenant ON accounting.payroll_runs;
CREATE POLICY payroll_runs_tenant
    ON accounting.payroll_runs
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.payroll_runs
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.payroll_runs TO accounting_app;

ALTER TABLE accounting.payroll_run_lines ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.payroll_run_lines FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS payroll_run_lines_tenant ON accounting.payroll_run_lines;
CREATE POLICY payroll_run_lines_tenant
    ON accounting.payroll_run_lines
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.payroll_run_lines
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.payroll_run_lines TO accounting_app;

ALTER TABLE accounting.payroll_payments ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.payroll_payments FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS payroll_payments_tenant ON accounting.payroll_payments;
CREATE POLICY payroll_payments_tenant
    ON accounting.payroll_payments
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.payroll_payments
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.payroll_payments TO accounting_app;

ALTER TABLE accounting.payroll_voucher_links ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.payroll_voucher_links FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS payroll_voucher_links_tenant ON accounting.payroll_voucher_links;
CREATE POLICY payroll_voucher_links_tenant
    ON accounting.payroll_voucher_links
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.payroll_voucher_links
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.payroll_voucher_links TO accounting_app;

ALTER TABLE accounting.payroll_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.payroll_events FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS payroll_events_tenant ON accounting.payroll_events;
CREATE POLICY payroll_events_tenant
    ON accounting.payroll_events
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.payroll_events
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.payroll_events TO accounting_app;

-- Guard functions --------------------------------------------------------------
CREATE OR REPLACE FUNCTION accounting.payroll_policy_versions_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'payroll policy versions are never deleted' USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NOT EXISTS (
            SELECT 1 FROM accounting.books b
            WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
        ) THEN
            RAISE EXCEPTION 'payroll policy version book scope mismatch' USING ERRCODE='55000';
        END IF;
        IF NEW.status <> 'draft' OR NEW.effective_to IS NOT NULL
            OR NEW.confirmed_by IS NOT NULL OR NEW.confirmed_at IS NOT NULL THEN
            RAISE EXCEPTION 'payroll policy version must start as an unconfirmed draft'
                USING ERRCODE='55000';
        END IF;
        IF NEW.version_no <> (
            SELECT COALESCE(MAX(version_no), 0) + 1 FROM accounting.payroll_policy_versions
            WHERE book_id = NEW.book_id
        ) THEN
            RAISE EXCEPTION 'payroll policy version must be the next version' USING ERRCODE='55000';
        END IF;
        IF EXISTS (
            SELECT 1 FROM accounting.payroll_policy_versions
            WHERE book_id = NEW.book_id AND status = 'draft'
        ) THEN
            RAISE EXCEPTION 'only one draft payroll policy version is allowed per book'
                USING ERRCODE='55000';
        END IF;
        IF (
            SELECT COALESCE(MAX(effective_from), '') FROM accounting.payroll_policy_versions
            WHERE book_id = NEW.book_id
        ) >= NEW.effective_from THEN
            RAISE EXCEPTION 'payroll policy version effective_from must increase' USING ERRCODE='55000';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.status = 'draft' THEN
        IF NEW.status <> 'active' OR NEW.confirmed_by IS NULL OR NEW.confirmed_at IS NULL
            OR NEW.confirmed_by = OLD.created_by OR NEW.effective_to IS NOT NULL
            OR NEW.id IS DISTINCT FROM OLD.id
            OR NEW.firm_id IS DISTINCT FROM OLD.firm_id
            OR NEW.company_id IS DISTINCT FROM OLD.company_id
            OR NEW.book_id IS DISTINCT FROM OLD.book_id
            OR NEW.version_no IS DISTINCT FROM OLD.version_no
            OR NEW.title IS DISTINCT FROM OLD.title
            OR NEW.effective_from IS DISTINCT FROM OLD.effective_from
            OR NEW.iit_json IS DISTINCT FROM OLD.iit_json
            OR NEW.social_insurance_json IS DISTINCT FROM OLD.social_insurance_json
            OR NEW.authority IS DISTINCT FROM OLD.authority
            OR NEW.source_ref IS DISTINCT FROM OLD.source_ref
            OR NEW.basis IS DISTINCT FROM OLD.basis
            OR NEW.note IS DISTINCT FROM OLD.note
            OR NEW.policy_sha256 IS DISTINCT FROM OLD.policy_sha256
            OR NEW.reason IS DISTINCT FROM OLD.reason
            OR NEW.created_by IS DISTINCT FROM OLD.created_by
            OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
            RAISE EXCEPTION 'payroll policy version can only be confirmed by an independent reviewer'
                USING ERRCODE='55000';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.status = 'active' THEN
        IF NEW.status <> 'superseded'
            OR NEW.confirmed_by IS DISTINCT FROM OLD.confirmed_by
            OR NEW.confirmed_at IS DISTINCT FROM OLD.confirmed_at
            OR NEW.effective_to IS NULL OR NEW.effective_to < OLD.effective_from
            OR NEW.id IS DISTINCT FROM OLD.id
            OR NEW.firm_id IS DISTINCT FROM OLD.firm_id
            OR NEW.company_id IS DISTINCT FROM OLD.company_id
            OR NEW.book_id IS DISTINCT FROM OLD.book_id
            OR NEW.version_no IS DISTINCT FROM OLD.version_no
            OR NEW.title IS DISTINCT FROM OLD.title
            OR NEW.effective_from IS DISTINCT FROM OLD.effective_from
            OR NEW.iit_json IS DISTINCT FROM OLD.iit_json
            OR NEW.social_insurance_json IS DISTINCT FROM OLD.social_insurance_json
            OR NEW.authority IS DISTINCT FROM OLD.authority
            OR NEW.source_ref IS DISTINCT FROM OLD.source_ref
            OR NEW.basis IS DISTINCT FROM OLD.basis
            OR NEW.note IS DISTINCT FROM OLD.note
            OR NEW.policy_sha256 IS DISTINCT FROM OLD.policy_sha256
            OR NEW.reason IS DISTINCT FROM OLD.reason
            OR NEW.created_by IS DISTINCT FROM OLD.created_by
            OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
            RAISE EXCEPTION 'payroll policy version can only be superseded once with immutable content'
                USING ERRCODE='55000';
        END IF;
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'superseded payroll policy versions are immutable' USING ERRCODE='55000';
END;
$$;
REVOKE ALL ON FUNCTION accounting.payroll_policy_versions_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS payroll_policy_versions_guard_trg ON accounting.payroll_policy_versions;
CREATE TRIGGER payroll_policy_versions_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.payroll_policy_versions
    FOR EACH ROW EXECUTE FUNCTION accounting.payroll_policy_versions_guard();

CREATE OR REPLACE FUNCTION accounting.payroll_items_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'payroll item rules are never deleted' USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NOT EXISTS (
            SELECT 1 FROM accounting.books b
            WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
        ) THEN
            RAISE EXCEPTION 'payroll item rule book scope mismatch' USING ERRCODE='55000';
        END IF;
        IF NEW.status <> 'active' OR NEW.effective_to IS NOT NULL
            OR NEW.ended_by IS NOT NULL OR NEW.ended_at IS NOT NULL THEN
            RAISE EXCEPTION 'payroll item rule must start active' USING ERRCODE='55000';
        END IF;
        IF NEW.version_no <> (
            SELECT COALESCE(MAX(version_no), 0) + 1 FROM accounting.payroll_items
            WHERE book_id = NEW.book_id AND code = NEW.code
        ) THEN
            RAISE EXCEPTION 'payroll item rule must be the next version' USING ERRCODE='55000';
        END IF;
        IF EXISTS (
            SELECT 1 FROM accounting.payroll_items
            WHERE book_id = NEW.book_id AND code = NEW.code AND status = 'active'
        ) THEN
            RAISE EXCEPTION 'only one payroll item rule may be active per code' USING ERRCODE='55000';
        END IF;
        IF (
            SELECT COALESCE(MAX(effective_from), '') FROM accounting.payroll_items
            WHERE book_id = NEW.book_id AND code = NEW.code
        ) >= NEW.effective_from THEN
            RAISE EXCEPTION 'payroll item rule effective_from must increase' USING ERRCODE='55000';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.status <> 'active' OR NEW.status <> 'superseded'
        OR NEW.id IS DISTINCT FROM OLD.id
        OR NEW.firm_id IS DISTINCT FROM OLD.firm_id
        OR NEW.company_id IS DISTINCT FROM OLD.company_id
        OR NEW.book_id IS DISTINCT FROM OLD.book_id
        OR NEW.code IS DISTINCT FROM OLD.code
        OR NEW.name IS DISTINCT FROM OLD.name
        OR NEW.category IS DISTINCT FROM OLD.category
        OR NEW.calc_kind IS DISTINCT FROM OLD.calc_kind
        OR NEW.description IS DISTINCT FROM OLD.description
        OR NEW.version_no IS DISTINCT FROM OLD.version_no
        OR NEW.effective_from IS DISTINCT FROM OLD.effective_from
        OR NEW.fixed_cents IS DISTINCT FROM OLD.fixed_cents
        OR NEW.unit_price_cents IS DISTINCT FROM OLD.unit_price_cents
        OR NEW.rate_bp IS DISTINCT FROM OLD.rate_bp
        OR NEW.reason IS DISTINCT FROM OLD.reason
        OR NEW.created_by IS DISTINCT FROM OLD.created_by
        OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'payroll item rule identity is immutable' USING ERRCODE='55000';
    END IF;
    IF NEW.effective_to IS NULL OR NEW.effective_to < OLD.effective_from
        OR NEW.ended_by IS NULL OR NEW.ended_at IS NULL THEN
        RAISE EXCEPTION 'payroll item rule can only be superseded once' USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.payroll_items_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS payroll_items_guard_trg ON accounting.payroll_items;
CREATE TRIGGER payroll_items_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.payroll_items
    FOR EACH ROW EXECUTE FUNCTION accounting.payroll_items_guard();

CREATE OR REPLACE FUNCTION accounting.payroll_employees_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'payroll employees are immutable and never deleted' USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.books b
        WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'payroll employee book scope mismatch' USING ERRCODE='55000';
    END IF;
    IF NEW.data_basis <> 'synthetic' THEN
        RAISE EXCEPTION 'payroll employees must be synthetic data' USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.payroll_employees_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS payroll_employees_guard_trg ON accounting.payroll_employees;
CREATE TRIGGER payroll_employees_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.payroll_employees
    FOR EACH ROW EXECUTE FUNCTION accounting.payroll_employees_guard();

CREATE OR REPLACE FUNCTION accounting.payroll_runs_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'payroll runs are never deleted' USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NOT EXISTS (
            SELECT 1 FROM accounting.books b
            WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
        ) THEN
            RAISE EXCEPTION 'payroll run book scope mismatch' USING ERRCODE='55000';
        END IF;
        IF NEW.status <> 'draft' OR NEW.reviewed_by IS NOT NULL
            OR NEW.reviewed_at IS NOT NULL OR NEW.review_note <> '' THEN
            RAISE EXCEPTION 'payroll run must start as a draft' USING ERRCODE='55000';
        END IF;
        IF NEW.version_no <> (
            SELECT COALESCE(MAX(version_no), 0) + 1 FROM accounting.payroll_runs
            WHERE book_id = NEW.book_id AND period = NEW.period
        ) THEN
            RAISE EXCEPTION 'payroll run must be the next version' USING ERRCODE='55000';
        END IF;
        IF NEW.period <> (SELECT b.period FROM accounting.books b WHERE b.id = NEW.book_id) THEN
            RAISE EXCEPTION 'payroll run must belong to the current book period' USING ERRCODE='55000';
        END IF;
        IF NOT EXISTS (
            SELECT 1 FROM accounting.periods p
            WHERE p.book_id = NEW.book_id AND p.period = NEW.period AND p.status = 'open'
        ) OR EXISTS (
            SELECT 1 FROM accounting.internal_period_locks l
            WHERE l.book_id = NEW.book_id AND l.period = NEW.period
        ) THEN
            RAISE EXCEPTION 'payroll run period is closed or locked' USING ERRCODE='55000';
        END IF;
        IF NOT EXISTS (
            SELECT 1 FROM accounting.payroll_policy_versions p
            WHERE p.id = NEW.policy_version_id AND p.firm_id = NEW.firm_id
              AND p.company_id = NEW.company_id AND p.book_id = NEW.book_id
              AND p.version_no = NEW.policy_version_no AND p.policy_sha256 = NEW.policy_sha256
              AND p.effective_from <= NEW.period
              AND (p.effective_to IS NULL OR p.effective_to >= NEW.period)
        ) THEN
            RAISE EXCEPTION 'payroll run must bind an effective policy version' USING ERRCODE='55000';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.status <> 'draft' OR NEW.status <> 'reviewed'
        OR NEW.id IS DISTINCT FROM OLD.id
        OR NEW.firm_id IS DISTINCT FROM OLD.firm_id
        OR NEW.company_id IS DISTINCT FROM OLD.company_id
        OR NEW.book_id IS DISTINCT FROM OLD.book_id
        OR NEW.period IS DISTINCT FROM OLD.period
        OR NEW.version_no IS DISTINCT FROM OLD.version_no
        OR NEW.policy_version_id IS DISTINCT FROM OLD.policy_version_id
        OR NEW.policy_version_no IS DISTINCT FROM OLD.policy_version_no
        OR NEW.policy_sha256 IS DISTINCT FROM OLD.policy_sha256
        OR NEW.employee_count IS DISTINCT FROM OLD.employee_count
        OR NEW.gross_cents IS DISTINCT FROM OLD.gross_cents
        OR NEW.deduction_cents IS DISTINCT FROM OLD.deduction_cents
        OR NEW.employee_si_cents IS DISTINCT FROM OLD.employee_si_cents
        OR NEW.taxable_cents IS DISTINCT FROM OLD.taxable_cents
        OR NEW.iit_cents IS DISTINCT FROM OLD.iit_cents
        OR NEW.net_pay_cents IS DISTINCT FROM OLD.net_pay_cents
        OR NEW.employer_si_cents IS DISTINCT FROM OLD.employer_si_cents
        OR NEW.employer_cost_cents IS DISTINCT FROM OLD.employer_cost_cents
        OR NEW.lines_sha256 IS DISTINCT FROM OLD.lines_sha256
        OR NEW.snapshot_json IS DISTINCT FROM OLD.snapshot_json
        OR NEW.fingerprint IS DISTINCT FROM OLD.fingerprint
        OR NEW.reason IS DISTINCT FROM OLD.reason
        OR NEW.created_by IS DISTINCT FROM OLD.created_by
        OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'payroll run identity is immutable' USING ERRCODE='55000';
    END IF;
    IF NEW.reviewed_by IS NULL OR NEW.reviewed_at IS NULL
        OR NEW.reviewed_by = OLD.created_by THEN
        RAISE EXCEPTION 'payroll run must be reviewed by an independent reviewer' USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.payroll_runs_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS payroll_runs_guard_trg ON accounting.payroll_runs;
CREATE TRIGGER payroll_runs_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.payroll_runs
    FOR EACH ROW EXECUTE FUNCTION accounting.payroll_runs_guard();

CREATE OR REPLACE FUNCTION accounting.payroll_run_lines_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'payroll run lines are immutable and never deleted' USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.payroll_runs r
        WHERE r.id = NEW.run_id AND r.firm_id = NEW.firm_id
          AND r.company_id = NEW.company_id AND r.book_id = NEW.book_id
          AND r.status = 'draft'
    ) THEN
        RAISE EXCEPTION 'payroll run line must belong to a draft run' USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.payroll_employees e
        WHERE e.id = NEW.employee_id AND e.firm_id = NEW.firm_id
          AND e.company_id = NEW.company_id AND e.book_id = NEW.book_id
          AND e.code = NEW.employee_code
    ) THEN
        RAISE EXCEPTION 'payroll run line must bind a synthetic employee of the book' USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.payroll_run_lines_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS payroll_run_lines_guard_trg ON accounting.payroll_run_lines;
CREATE TRIGGER payroll_run_lines_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.payroll_run_lines
    FOR EACH ROW EXECUTE FUNCTION accounting.payroll_run_lines_guard();

CREATE OR REPLACE FUNCTION accounting.payroll_payments_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'payroll payments are append-only' USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.payroll_runs r
        WHERE r.id = NEW.run_id AND r.firm_id = NEW.firm_id
          AND r.company_id = NEW.company_id AND r.book_id = NEW.book_id
          AND r.period = NEW.period AND r.version_no = NEW.run_version_no
          AND r.fingerprint = NEW.run_fingerprint AND r.status = 'reviewed'
          AND r.net_pay_cents = NEW.amount_cents
    ) THEN
        RAISE EXCEPTION 'payroll payment must bind the exact reviewed run net amount' USING ERRCODE='55000';
    END IF;
    IF NEW.confirmed <> 1 OR NEW.paid_on IS NULL
        OR substr(NEW.paid_on, 1, 7) <> NEW.period THEN
        RAISE EXCEPTION 'payroll payment requires explicit confirmation within its period' USING ERRCODE='55000';
    END IF;
    IF NEW.run_version_no <> (
        SELECT COALESCE(MAX(version_no), 0) FROM accounting.payroll_runs
        WHERE book_id = NEW.book_id AND period = NEW.period AND status = 'reviewed'
    ) THEN
        RAISE EXCEPTION 'payroll payment must bind the latest reviewed run' USING ERRCODE='55000';
    END IF;
    IF NEW.period <> (SELECT b.period FROM accounting.books b WHERE b.id = NEW.book_id)
        OR NOT EXISTS (
            SELECT 1 FROM accounting.periods p
            WHERE p.book_id = NEW.book_id AND p.period = NEW.period AND p.status = 'open'
        ) OR EXISTS (
            SELECT 1 FROM accounting.internal_period_locks l
            WHERE l.book_id = NEW.book_id AND l.period = NEW.period
        ) THEN
        RAISE EXCEPTION 'payroll payment period is closed or locked' USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.payroll_payments_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS payroll_payments_guard_trg ON accounting.payroll_payments;
CREATE TRIGGER payroll_payments_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.payroll_payments
    FOR EACH ROW EXECUTE FUNCTION accounting.payroll_payments_guard();

CREATE OR REPLACE FUNCTION accounting.payroll_voucher_links_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'payroll voucher links are append-only' USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.payroll_runs r
        WHERE r.id = NEW.run_id AND r.firm_id = NEW.firm_id
          AND r.company_id = NEW.company_id AND r.book_id = NEW.book_id
          AND r.period = NEW.period AND r.version_no = NEW.run_version_no
          AND r.fingerprint = NEW.run_fingerprint AND r.status = 'reviewed'
    ) THEN
        RAISE EXCEPTION 'payroll voucher link must bind a reviewed run' USING ERRCODE='55000';
    END IF;
    IF NEW.run_version_no <> (
        SELECT COALESCE(MAX(version_no), 0) FROM accounting.payroll_runs
        WHERE book_id = NEW.book_id AND period = NEW.period AND status = 'reviewed'
    ) THEN
        RAISE EXCEPTION 'payroll voucher link must bind the latest reviewed run' USING ERRCODE='55000';
    END IF;
    IF NEW.period <> (SELECT b.period FROM accounting.books b WHERE b.id = NEW.book_id)
        OR NOT EXISTS (
            SELECT 1 FROM accounting.periods p
            WHERE p.book_id = NEW.book_id AND p.period = NEW.period AND p.status = 'open'
        ) OR EXISTS (
            SELECT 1 FROM accounting.internal_period_locks l
            WHERE l.book_id = NEW.book_id AND l.period = NEW.period
        ) THEN
        RAISE EXCEPTION 'payroll voucher link period is closed or locked' USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.manual_review_requests mr
        WHERE mr.id = NEW.request_id AND mr.book_id = NEW.book_id
          AND mr.command_key = NEW.command_key
    ) THEN
        RAISE EXCEPTION 'payroll voucher link must bind its manual review request' USING ERRCODE='55000';
    END IF;
    IF NEW.voucher_kind = 'payment' AND NOT EXISTS (
        SELECT 1 FROM accounting.payroll_payments pp
        WHERE pp.book_id = NEW.book_id AND pp.run_id = NEW.run_id
    ) THEN
        RAISE EXCEPTION 'payroll payment voucher link requires a registered payment' USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.payroll_voucher_links_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS payroll_voucher_links_guard_trg ON accounting.payroll_voucher_links;
CREATE TRIGGER payroll_voucher_links_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.payroll_voucher_links
    FOR EACH ROW EXECUTE FUNCTION accounting.payroll_voucher_links_guard();

CREATE OR REPLACE FUNCTION accounting.payroll_events_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'payroll events are append-only' USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.books b
        WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'payroll event book scope mismatch' USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.payroll_events_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS payroll_events_guard_trg ON accounting.payroll_events;
CREATE TRIGGER payroll_events_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.payroll_events
    FOR EACH ROW EXECUTE FUNCTION accounting.payroll_events_guard();

-- Company write gate triggers --------------------------------------------------
DROP TRIGGER IF EXISTS payroll_policy_versions_company_write ON accounting.payroll_policy_versions;
CREATE TRIGGER payroll_policy_versions_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.payroll_policy_versions
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS payroll_items_company_write ON accounting.payroll_items;
CREATE TRIGGER payroll_items_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.payroll_items
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS payroll_employees_company_write ON accounting.payroll_employees;
CREATE TRIGGER payroll_employees_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.payroll_employees
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS payroll_runs_company_write ON accounting.payroll_runs;
CREATE TRIGGER payroll_runs_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.payroll_runs
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS payroll_run_lines_company_write ON accounting.payroll_run_lines;
CREATE TRIGGER payroll_run_lines_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.payroll_run_lines
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS payroll_payments_company_write ON accounting.payroll_payments;
CREATE TRIGGER payroll_payments_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.payroll_payments
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS payroll_voucher_links_company_write ON accounting.payroll_voucher_links;
CREATE TRIGGER payroll_voucher_links_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.payroll_voucher_links
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS payroll_events_company_write ON accounting.payroll_events;
CREATE TRIGGER payroll_events_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.payroll_events
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
