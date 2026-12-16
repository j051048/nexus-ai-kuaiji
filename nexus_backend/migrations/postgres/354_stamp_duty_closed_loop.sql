-- compatibility: incremental
-- E6: stamp duty closed loop. A per-book contract ledger, versioned contract
-- type -> tax policy item mappings (referencing the versioned tax policy
-- library, never a hard-coded rate), deterministic accrual runs calculated by
-- the existing engine, human-registered filing/payment records, recomputable
-- reconciliations and links to the existing manual-voucher review request.
-- Nothing here contacts an e-tax bureau, files a return, pays tax or posts a
-- voucher automatically; every external fact is registered by a person and
-- historical migrations stay byte-for-byte untouched.
SET LOCAL search_path=accounting,pg_catalog;

CREATE TABLE IF NOT EXISTS accounting.stamp_duty_mappings (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    contract_type TEXT NOT NULL CHECK (char_length(btrim(contract_type)) BETWEEN 2 AND 40),
    version_no INTEGER NOT NULL CHECK (version_no >= 1),
    policy_entry_id TEXT NOT NULL REFERENCES accounting.tax_policy_entries(id),
    policy_code TEXT NOT NULL CHECK (char_length(btrim(policy_code)) BETWEEN 2 AND 40),
    policy_name TEXT NOT NULL CHECK (char_length(btrim(policy_name)) BETWEEN 2 AND 100),
    policy_version_no INTEGER NOT NULL CHECK (policy_version_no >= 1),
    policy_rate_bp INTEGER NOT NULL CHECK (policy_rate_bp >= 0 AND policy_rate_bp <= 100000),
    policy_fingerprint TEXT NOT NULL CHECK (char_length(policy_fingerprint) = 64),
    policy_authority TEXT NOT NULL CHECK (char_length(btrim(policy_authority)) BETWEEN 3 AND 200),
    policy_basis TEXT NOT NULL CHECK (char_length(btrim(policy_basis)) BETWEEN 2 AND 200),
    policy_source_ref TEXT NOT NULL DEFAULT '' CHECK (char_length(policy_source_ref) <= 100),
    effective_from TEXT NOT NULL CHECK (effective_from ~ '^[0-9]{4}-[0-9]{2}$'),
    effective_to TEXT CHECK (effective_to IS NULL OR effective_to ~ '^[0-9]{4}-[0-9]{2}$'),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','superseded')),
    reason TEXT NOT NULL CHECK (char_length(btrim(reason)) BETWEEN 3 AND 500),
    fingerprint TEXT NOT NULL CHECK (char_length(fingerprint) = 64),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    closed_by TEXT REFERENCES accounting.users(id),
    closed_at TEXT,
    UNIQUE (book_id, contract_type, version_no),
    CHECK (effective_to IS NULL OR effective_to >= effective_from),
    CHECK (
        (status = 'active' AND effective_to IS NULL AND closed_by IS NULL AND closed_at IS NULL)
        OR (status = 'superseded' AND effective_to IS NOT NULL
            AND closed_by IS NOT NULL AND closed_at IS NOT NULL)
    )
);
CREATE INDEX IF NOT EXISTS idx_stamp_duty_mappings_scope
    ON accounting.stamp_duty_mappings (firm_id, company_id, book_id, contract_type, status);

CREATE TABLE IF NOT EXISTS accounting.stamp_duty_contracts (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    period TEXT NOT NULL CHECK (period ~ '^[0-9]{4}-[0-9]{2}$'),
    contract_no TEXT NOT NULL CHECK (char_length(btrim(contract_no)) BETWEEN 2 AND 60),
    contract_type TEXT NOT NULL CHECK (char_length(btrim(contract_type)) BETWEEN 2 AND 40),
    counterparty TEXT NOT NULL CHECK (char_length(btrim(counterparty)) BETWEEN 2 AND 100),
    amount_cents INTEGER NOT NULL CHECK (amount_cents BETWEEN 0 AND 1000000000000),
    signed_on TEXT NOT NULL CHECK (signed_on ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'),
    note TEXT NOT NULL DEFAULT '' CHECK (char_length(note) <= 300),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','void')),
    void_reason TEXT NOT NULL DEFAULT '' CHECK (char_length(void_reason) <= 500),
    voided_by TEXT REFERENCES accounting.users(id),
    voided_at TEXT,
    fingerprint TEXT NOT NULL CHECK (char_length(fingerprint) = 64),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    UNIQUE (book_id, contract_no),
    CHECK (substr(signed_on, 1, 7) = period),
    CHECK (
        (status = 'active' AND void_reason = '' AND voided_by IS NULL AND voided_at IS NULL)
        OR (status = 'void' AND char_length(btrim(void_reason)) BETWEEN 3 AND 500
            AND voided_by IS NOT NULL AND voided_at IS NOT NULL)
    )
);
CREATE INDEX IF NOT EXISTS idx_stamp_duty_contracts_scope
    ON accounting.stamp_duty_contracts (firm_id, company_id, book_id, period, status);

CREATE TABLE IF NOT EXISTS accounting.stamp_duty_runs (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    period TEXT NOT NULL CHECK (period ~ '^[0-9]{4}-[0-9]{2}$'),
    version_no INTEGER NOT NULL CHECK (version_no >= 1),
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','reviewed')),
    contract_count INTEGER NOT NULL CHECK (contract_count >= 0),
    total_cents INTEGER NOT NULL CHECK (total_cents BETWEEN 0 AND 1000000000000),
    lines_json TEXT NOT NULL CHECK (char_length(lines_json) BETWEEN 2 AND 400000),
    policy_refs_json TEXT NOT NULL CHECK (char_length(policy_refs_json) BETWEEN 2 AND 200000),
    snapshot_json TEXT NOT NULL CHECK (char_length(snapshot_json) BETWEEN 2 AND 400000),
    source_digest TEXT NOT NULL CHECK (char_length(source_digest) = 64),
    fingerprint TEXT NOT NULL CHECK (char_length(fingerprint) = 64),
    reason TEXT NOT NULL CHECK (char_length(btrim(reason)) BETWEEN 3 AND 500),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    reviewed_by TEXT REFERENCES accounting.users(id),
    reviewed_at TEXT,
    review_note TEXT NOT NULL DEFAULT '' CHECK (char_length(review_note) <= 500),
    UNIQUE (book_id, period, version_no),
    CHECK (
        (status = 'draft' AND reviewed_by IS NULL AND reviewed_at IS NULL AND review_note = '')
        OR (status = 'reviewed' AND reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL
            AND reviewed_by <> created_by)
    )
);
CREATE INDEX IF NOT EXISTS idx_stamp_duty_runs_scope
    ON accounting.stamp_duty_runs (firm_id, company_id, book_id, period, version_no);

CREATE TABLE IF NOT EXISTS accounting.stamp_duty_filings (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    run_id TEXT NOT NULL REFERENCES accounting.stamp_duty_runs(id),
    run_version_no INTEGER NOT NULL CHECK (run_version_no >= 1),
    run_fingerprint TEXT NOT NULL CHECK (char_length(run_fingerprint) = 64),
    period TEXT NOT NULL CHECK (period ~ '^[0-9]{4}-[0-9]{2}$'),
    record_type TEXT NOT NULL CHECK (record_type IN ('filing','payment')),
    external_ref TEXT NOT NULL CHECK (char_length(btrim(external_ref)) BETWEEN 3 AND 100),
    occurred_on TEXT NOT NULL CHECK (occurred_on ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'),
    amount_cents INTEGER NOT NULL CHECK (amount_cents BETWEEN 0 AND 1000000000000),
    note TEXT NOT NULL DEFAULT '' CHECK (char_length(note) <= 300),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    UNIQUE (run_id, record_type, external_ref)
);
CREATE INDEX IF NOT EXISTS idx_stamp_duty_filings_scope
    ON accounting.stamp_duty_filings (firm_id, company_id, book_id, period, run_id, record_type);

CREATE TABLE IF NOT EXISTS accounting.stamp_duty_reconciliations (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    period TEXT NOT NULL CHECK (period ~ '^[0-9]{4}-[0-9]{2}$'),
    version_no INTEGER NOT NULL CHECK (version_no >= 1),
    run_id TEXT NOT NULL REFERENCES accounting.stamp_duty_runs(id),
    run_version_no INTEGER NOT NULL CHECK (run_version_no >= 1),
    run_fingerprint TEXT NOT NULL CHECK (char_length(run_fingerprint) = 64),
    filing_count INTEGER NOT NULL CHECK (filing_count >= 0),
    filing_total_cents INTEGER NOT NULL CHECK (filing_total_cents BETWEEN 0 AND 1000000000000),
    payment_count INTEGER NOT NULL CHECK (payment_count >= 0),
    payment_total_cents INTEGER NOT NULL CHECK (payment_total_cents BETWEEN 0 AND 1000000000000),
    filings_sha256 TEXT NOT NULL CHECK (char_length(filings_sha256) = 64),
    differences_json TEXT NOT NULL CHECK (char_length(differences_json) BETWEEN 2 AND 400000),
    difference_count INTEGER NOT NULL CHECK (difference_count >= 0),
    blocking_count INTEGER NOT NULL CHECK (blocking_count >= 0 AND blocking_count <= difference_count),
    status TEXT NOT NULL CHECK (status IN ('clean','differences')),
    content_sha256 TEXT NOT NULL CHECK (char_length(content_sha256) = 64),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    UNIQUE (book_id, period, version_no),
    CHECK ((status = 'clean' AND difference_count = 0) OR (status = 'differences' AND difference_count > 0))
);
CREATE INDEX IF NOT EXISTS idx_stamp_duty_reconciliations_scope
    ON accounting.stamp_duty_reconciliations (firm_id, company_id, book_id, period, version_no);

CREATE TABLE IF NOT EXISTS accounting.stamp_duty_voucher_links (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    period TEXT NOT NULL CHECK (period ~ '^[0-9]{4}-[0-9]{2}$'),
    run_id TEXT NOT NULL REFERENCES accounting.stamp_duty_runs(id),
    run_version_no INTEGER NOT NULL CHECK (run_version_no >= 1),
    run_fingerprint TEXT NOT NULL CHECK (char_length(run_fingerprint) = 64),
    command_key TEXT NOT NULL CHECK (char_length(btrim(command_key)) BETWEEN 8 AND 120),
    request_id TEXT NOT NULL REFERENCES accounting.manual_review_requests(id),
    total_cents INTEGER NOT NULL CHECK (total_cents BETWEEN 0 AND 1000000000000),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    UNIQUE (book_id, run_id),
    UNIQUE (book_id, command_key)
);
CREATE INDEX IF NOT EXISTS idx_stamp_duty_voucher_links_scope
    ON accounting.stamp_duty_voucher_links (firm_id, company_id, book_id, period, run_id);

-- Row level security and grants ------------------------------------------------
ALTER TABLE accounting.stamp_duty_mappings ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.stamp_duty_mappings FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS stamp_duty_mappings_tenant ON accounting.stamp_duty_mappings;
CREATE POLICY stamp_duty_mappings_tenant
    ON accounting.stamp_duty_mappings
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.stamp_duty_mappings
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.stamp_duty_mappings TO accounting_app;

ALTER TABLE accounting.stamp_duty_contracts ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.stamp_duty_contracts FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS stamp_duty_contracts_tenant ON accounting.stamp_duty_contracts;
CREATE POLICY stamp_duty_contracts_tenant
    ON accounting.stamp_duty_contracts
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.stamp_duty_contracts
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.stamp_duty_contracts TO accounting_app;

ALTER TABLE accounting.stamp_duty_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.stamp_duty_runs FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS stamp_duty_runs_tenant ON accounting.stamp_duty_runs;
CREATE POLICY stamp_duty_runs_tenant
    ON accounting.stamp_duty_runs
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.stamp_duty_runs
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.stamp_duty_runs TO accounting_app;

ALTER TABLE accounting.stamp_duty_filings ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.stamp_duty_filings FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS stamp_duty_filings_tenant ON accounting.stamp_duty_filings;
CREATE POLICY stamp_duty_filings_tenant
    ON accounting.stamp_duty_filings
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.stamp_duty_filings
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.stamp_duty_filings TO accounting_app;

ALTER TABLE accounting.stamp_duty_reconciliations ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.stamp_duty_reconciliations FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS stamp_duty_reconciliations_tenant ON accounting.stamp_duty_reconciliations;
CREATE POLICY stamp_duty_reconciliations_tenant
    ON accounting.stamp_duty_reconciliations
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.stamp_duty_reconciliations
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.stamp_duty_reconciliations TO accounting_app;

ALTER TABLE accounting.stamp_duty_voucher_links ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.stamp_duty_voucher_links FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS stamp_duty_voucher_links_tenant ON accounting.stamp_duty_voucher_links;
CREATE POLICY stamp_duty_voucher_links_tenant
    ON accounting.stamp_duty_voucher_links
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.stamp_duty_voucher_links
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.stamp_duty_voucher_links TO accounting_app;

-- Guard functions --------------------------------------------------------------
CREATE OR REPLACE FUNCTION accounting.stamp_duty_mappings_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'stamp duty mappings are never deleted'
            USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NOT EXISTS (
            SELECT 1 FROM accounting.books b
            WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
        ) THEN
            RAISE EXCEPTION 'stamp duty mapping book scope mismatch'
                USING ERRCODE='55000';
        END IF;
        IF NEW.status <> 'active' OR NEW.effective_to IS NOT NULL
            OR NEW.closed_by IS NOT NULL OR NEW.closed_at IS NOT NULL THEN
            RAISE EXCEPTION 'stamp duty mapping must start active'
                USING ERRCODE='55000';
        END IF;
        IF NEW.version_no <> (
            SELECT COALESCE(MAX(version_no), 0) + 1 FROM accounting.stamp_duty_mappings
            WHERE book_id = NEW.book_id AND contract_type = NEW.contract_type
        ) THEN
            RAISE EXCEPTION 'stamp duty mapping must be the next version'
                USING ERRCODE='55000';
        END IF;
        IF (
            SELECT COALESCE(MAX(effective_from), '') FROM accounting.stamp_duty_mappings
            WHERE book_id = NEW.book_id AND contract_type = NEW.contract_type
        ) >= NEW.effective_from THEN
            RAISE EXCEPTION 'stamp duty mapping effective_from must increase'
                USING ERRCODE='55000';
        END IF;
        IF EXISTS (
            SELECT 1 FROM accounting.stamp_duty_mappings m
            WHERE m.book_id = NEW.book_id AND m.contract_type = NEW.contract_type
              AND m.status = 'active'
        ) THEN
            RAISE EXCEPTION 'only one stamp duty mapping per contract type may be active'
                USING ERRCODE='55000';
        END IF;
        IF EXISTS (
            SELECT 1 FROM accounting.stamp_duty_mappings m
            WHERE m.book_id = NEW.book_id AND m.contract_type = NEW.contract_type
              AND m.status = 'superseded'
              AND (m.effective_to IS NULL OR m.effective_to >= NEW.effective_from)
        ) THEN
            RAISE EXCEPTION 'new stamp duty mapping must start after the superseded mapping ends'
                USING ERRCODE='55000';
        END IF;
        IF NOT EXISTS (
            SELECT 1 FROM accounting.tax_policy_entries p
            WHERE p.id = NEW.policy_entry_id AND p.firm_id = NEW.firm_id
              AND p.company_id = NEW.company_id AND p.kind = 'stamp_duty'
              AND p.code = NEW.policy_code AND p.name = NEW.policy_name
              AND p.version_no = NEW.policy_version_no AND p.rate_bp = NEW.policy_rate_bp
              AND p.fingerprint = NEW.policy_fingerprint
              AND p.authority = NEW.policy_authority AND p.basis = NEW.policy_basis
              AND p.source_ref = NEW.policy_source_ref AND p.status = 'active'
              AND p.effective_from <= NEW.effective_from
              AND (p.effective_to IS NULL OR p.effective_to >= NEW.effective_from)
        ) THEN
            RAISE EXCEPTION 'stamp duty mapping must cite an effective stamp duty policy entry'
                USING ERRCODE='55000';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.status <> 'active' OR NEW.status <> 'superseded'
        OR NEW.id IS DISTINCT FROM OLD.id
        OR NEW.firm_id IS DISTINCT FROM OLD.firm_id
        OR NEW.company_id IS DISTINCT FROM OLD.company_id
        OR NEW.book_id IS DISTINCT FROM OLD.book_id
        OR NEW.contract_type IS DISTINCT FROM OLD.contract_type
        OR NEW.version_no IS DISTINCT FROM OLD.version_no
        OR NEW.policy_entry_id IS DISTINCT FROM OLD.policy_entry_id
        OR NEW.policy_code IS DISTINCT FROM OLD.policy_code
        OR NEW.policy_name IS DISTINCT FROM OLD.policy_name
        OR NEW.policy_version_no IS DISTINCT FROM OLD.policy_version_no
        OR NEW.policy_rate_bp IS DISTINCT FROM OLD.policy_rate_bp
        OR NEW.policy_fingerprint IS DISTINCT FROM OLD.policy_fingerprint
        OR NEW.policy_authority IS DISTINCT FROM OLD.policy_authority
        OR NEW.policy_basis IS DISTINCT FROM OLD.policy_basis
        OR NEW.policy_source_ref IS DISTINCT FROM OLD.policy_source_ref
        OR NEW.effective_from IS DISTINCT FROM OLD.effective_from
        OR NEW.reason IS DISTINCT FROM OLD.reason
        OR NEW.fingerprint IS DISTINCT FROM OLD.fingerprint
        OR NEW.created_by IS DISTINCT FROM OLD.created_by
        OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'stamp duty mapping identity is immutable'
            USING ERRCODE='55000';
    END IF;
    IF NEW.effective_to IS NULL OR NEW.effective_to < OLD.effective_from
        OR NEW.closed_by IS NULL OR NEW.closed_at IS NULL THEN
        RAISE EXCEPTION 'stamp duty mapping can only be superseded once'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.stamp_duty_mappings_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS stamp_duty_mappings_guard_trg ON accounting.stamp_duty_mappings;
CREATE TRIGGER stamp_duty_mappings_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.stamp_duty_mappings
    FOR EACH ROW EXECUTE FUNCTION accounting.stamp_duty_mappings_guard();

CREATE OR REPLACE FUNCTION accounting.stamp_duty_contracts_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'stamp duty contracts are never deleted'
            USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NOT EXISTS (
            SELECT 1 FROM accounting.books b
            WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
        ) THEN
            RAISE EXCEPTION 'stamp duty contract book scope mismatch'
                USING ERRCODE='55000';
        END IF;
        IF NEW.status <> 'active' OR NEW.void_reason <> ''
            OR NEW.voided_by IS NOT NULL OR NEW.voided_at IS NOT NULL THEN
            RAISE EXCEPTION 'stamp duty contract must start active'
                USING ERRCODE='55000';
        END IF;
        IF NEW.period <> (SELECT b.period FROM accounting.books b WHERE b.id = NEW.book_id)
            OR NEW.period <> substr(NEW.signed_on, 1, 7) THEN
            RAISE EXCEPTION 'stamp duty contract must belong to the current book period'
                USING ERRCODE='55000';
        END IF;
        IF NOT EXISTS (
            SELECT 1 FROM accounting.periods p
            WHERE p.book_id = NEW.book_id AND p.period = NEW.period AND p.status = 'open'
        ) OR EXISTS (
            SELECT 1 FROM accounting.internal_period_locks l
            WHERE l.book_id = NEW.book_id AND l.period = NEW.period
        ) THEN
            RAISE EXCEPTION 'stamp duty contract period is closed or locked'
                USING ERRCODE='55000';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.status <> 'active' OR NEW.status <> 'void'
        OR NEW.id IS DISTINCT FROM OLD.id
        OR NEW.firm_id IS DISTINCT FROM OLD.firm_id
        OR NEW.company_id IS DISTINCT FROM OLD.company_id
        OR NEW.book_id IS DISTINCT FROM OLD.book_id
        OR NEW.period IS DISTINCT FROM OLD.period
        OR NEW.contract_no IS DISTINCT FROM OLD.contract_no
        OR NEW.contract_type IS DISTINCT FROM OLD.contract_type
        OR NEW.counterparty IS DISTINCT FROM OLD.counterparty
        OR NEW.amount_cents IS DISTINCT FROM OLD.amount_cents
        OR NEW.signed_on IS DISTINCT FROM OLD.signed_on
        OR NEW.note IS DISTINCT FROM OLD.note
        OR NEW.fingerprint IS DISTINCT FROM OLD.fingerprint
        OR NEW.created_by IS DISTINCT FROM OLD.created_by
        OR NEW.created_at IS DISTINCT FROM OLD.created_at
        OR NEW.voided_by IS NULL OR NEW.voided_at IS NULL
        OR char_length(btrim(NEW.void_reason)) NOT BETWEEN 3 AND 500
        OR OLD.period <> (SELECT b.period FROM accounting.books b WHERE b.id = OLD.book_id)
        OR NOT EXISTS (
            SELECT 1 FROM accounting.periods p
            WHERE p.book_id = OLD.book_id AND p.period = OLD.period AND p.status = 'open'
        ) OR EXISTS (
            SELECT 1 FROM accounting.internal_period_locks l
            WHERE l.book_id = OLD.book_id AND l.period = OLD.period
        ) THEN
        RAISE EXCEPTION 'stamp duty contract can only be voided once in its open period'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.stamp_duty_contracts_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS stamp_duty_contracts_guard_trg ON accounting.stamp_duty_contracts;
CREATE TRIGGER stamp_duty_contracts_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.stamp_duty_contracts
    FOR EACH ROW EXECUTE FUNCTION accounting.stamp_duty_contracts_guard();

CREATE OR REPLACE FUNCTION accounting.stamp_duty_runs_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'stamp duty runs are never deleted'
            USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NOT EXISTS (
            SELECT 1 FROM accounting.books b
            WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
        ) THEN
            RAISE EXCEPTION 'stamp duty run book scope mismatch'
                USING ERRCODE='55000';
        END IF;
        IF NEW.status <> 'draft' OR NEW.reviewed_by IS NOT NULL
            OR NEW.reviewed_at IS NOT NULL OR NEW.review_note <> '' THEN
            RAISE EXCEPTION 'stamp duty run must start as a draft'
                USING ERRCODE='55000';
        END IF;
        IF NEW.version_no <> (
            SELECT COALESCE(MAX(version_no), 0) + 1 FROM accounting.stamp_duty_runs
            WHERE book_id = NEW.book_id AND period = NEW.period
        ) THEN
            RAISE EXCEPTION 'stamp duty run must be the next version'
                USING ERRCODE='55000';
        END IF;
        IF NEW.period <> (SELECT b.period FROM accounting.books b WHERE b.id = NEW.book_id)
            OR NOT EXISTS (
                SELECT 1 FROM accounting.periods p
                WHERE p.book_id = NEW.book_id AND p.period = NEW.period AND p.status = 'open'
            ) OR EXISTS (
                SELECT 1 FROM accounting.internal_period_locks l
                WHERE l.book_id = NEW.book_id AND l.period = NEW.period
            ) THEN
            RAISE EXCEPTION 'stamp duty run must target the open current book period'
                USING ERRCODE='55000';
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
        OR NEW.contract_count IS DISTINCT FROM OLD.contract_count
        OR NEW.total_cents IS DISTINCT FROM OLD.total_cents
        OR NEW.lines_json IS DISTINCT FROM OLD.lines_json
        OR NEW.policy_refs_json IS DISTINCT FROM OLD.policy_refs_json
        OR NEW.snapshot_json IS DISTINCT FROM OLD.snapshot_json
        OR NEW.source_digest IS DISTINCT FROM OLD.source_digest
        OR NEW.fingerprint IS DISTINCT FROM OLD.fingerprint
        OR NEW.reason IS DISTINCT FROM OLD.reason
        OR NEW.created_by IS DISTINCT FROM OLD.created_by
        OR NEW.created_at IS DISTINCT FROM OLD.created_at
        OR NEW.reviewed_by IS NULL OR NEW.reviewed_at IS NULL
        OR NEW.reviewed_by = OLD.created_by THEN
        RAISE EXCEPTION 'stamp duty run requires independent review and immutable content'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.stamp_duty_runs_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS stamp_duty_runs_guard_trg ON accounting.stamp_duty_runs;
CREATE TRIGGER stamp_duty_runs_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.stamp_duty_runs
    FOR EACH ROW EXECUTE FUNCTION accounting.stamp_duty_runs_guard();

CREATE OR REPLACE FUNCTION accounting.stamp_duty_filings_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'stamp duty filings are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.books b
        WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'stamp duty filing book scope mismatch'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.stamp_duty_runs r
        WHERE r.id = NEW.run_id AND r.firm_id = NEW.firm_id AND r.company_id = NEW.company_id
          AND r.book_id = NEW.book_id AND r.period = NEW.period
          AND r.version_no = NEW.run_version_no AND r.fingerprint = NEW.run_fingerprint
          AND r.status = 'reviewed'
    ) THEN
        RAISE EXCEPTION 'stamp duty filing must bind to a reviewed run'
            USING ERRCODE='55000';
    END IF;
    IF NEW.run_version_no <> (
        SELECT COALESCE(MAX(version_no), 0) FROM accounting.stamp_duty_runs r
        WHERE r.book_id = NEW.book_id AND r.period = NEW.period AND r.status = 'reviewed'
    ) THEN
        RAISE EXCEPTION 'stamp duty filing must bind to the latest reviewed run'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.stamp_duty_filings_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS stamp_duty_filings_guard_trg ON accounting.stamp_duty_filings;
CREATE TRIGGER stamp_duty_filings_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.stamp_duty_filings
    FOR EACH ROW EXECUTE FUNCTION accounting.stamp_duty_filings_guard();

CREATE OR REPLACE FUNCTION accounting.stamp_duty_reconciliations_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'stamp duty reconciliations are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.books b
        WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'stamp duty reconciliation book scope mismatch'
            USING ERRCODE='55000';
    END IF;
    IF NEW.version_no <> (
        SELECT COALESCE(MAX(version_no), 0) + 1 FROM accounting.stamp_duty_reconciliations
        WHERE book_id = NEW.book_id AND period = NEW.period
    ) THEN
        RAISE EXCEPTION 'stamp duty reconciliation must be the next version'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.stamp_duty_runs r
        WHERE r.id = NEW.run_id AND r.firm_id = NEW.firm_id AND r.company_id = NEW.company_id
          AND r.book_id = NEW.book_id AND r.period = NEW.period
          AND r.version_no = NEW.run_version_no AND r.fingerprint = NEW.run_fingerprint
          AND r.status = 'reviewed'
    ) THEN
        RAISE EXCEPTION 'stamp duty reconciliation must bind to a reviewed run'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.stamp_duty_reconciliations_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS stamp_duty_reconciliations_guard_trg ON accounting.stamp_duty_reconciliations;
CREATE TRIGGER stamp_duty_reconciliations_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.stamp_duty_reconciliations
    FOR EACH ROW EXECUTE FUNCTION accounting.stamp_duty_reconciliations_guard();

CREATE OR REPLACE FUNCTION accounting.stamp_duty_voucher_links_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'stamp duty voucher links are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.books b
        WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'stamp duty voucher link book scope mismatch'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.stamp_duty_runs r
        WHERE r.id = NEW.run_id AND r.firm_id = NEW.firm_id AND r.company_id = NEW.company_id
          AND r.book_id = NEW.book_id AND r.period = NEW.period
          AND r.version_no = NEW.run_version_no AND r.fingerprint = NEW.run_fingerprint
          AND r.status = 'reviewed'
    ) THEN
        RAISE EXCEPTION 'stamp duty voucher link must bind to a reviewed run'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.manual_review_requests mr
        WHERE mr.id = NEW.request_id AND mr.book_id = NEW.book_id
          AND mr.command_key = NEW.command_key
    ) THEN
        RAISE EXCEPTION 'stamp duty voucher link must bind to its manual review request'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.stamp_duty_voucher_links_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS stamp_duty_voucher_links_guard_trg ON accounting.stamp_duty_voucher_links;
CREATE TRIGGER stamp_duty_voucher_links_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.stamp_duty_voucher_links
    FOR EACH ROW EXECUTE FUNCTION accounting.stamp_duty_voucher_links_guard();

-- Company write gate triggers --------------------------------------------------
DROP TRIGGER IF EXISTS stamp_duty_mappings_company_write ON accounting.stamp_duty_mappings;
CREATE TRIGGER stamp_duty_mappings_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.stamp_duty_mappings
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS stamp_duty_contracts_company_write ON accounting.stamp_duty_contracts;
CREATE TRIGGER stamp_duty_contracts_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.stamp_duty_contracts
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS stamp_duty_runs_company_write ON accounting.stamp_duty_runs;
CREATE TRIGGER stamp_duty_runs_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.stamp_duty_runs
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS stamp_duty_filings_company_write ON accounting.stamp_duty_filings;
CREATE TRIGGER stamp_duty_filings_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.stamp_duty_filings
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS stamp_duty_reconciliations_company_write ON accounting.stamp_duty_reconciliations;
CREATE TRIGGER stamp_duty_reconciliations_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.stamp_duty_reconciliations
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS stamp_duty_voucher_links_company_write ON accounting.stamp_duty_voucher_links;
CREATE TRIGGER stamp_duty_voucher_links_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.stamp_duty_voucher_links
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
