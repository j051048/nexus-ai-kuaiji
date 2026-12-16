-- compatibility: incremental
-- P2 D5: read-only dual-run (T+ vs our books) reconciliation tasks, runs,
-- per-cent differences with voucher trace and independent sign-off records.
-- Also feeds the deactivation gate that blocks switching ledger authority back
-- to 'ours' while differences remain. Nothing here posts vouchers, adjusts
-- balances or fabricates T+ confirmations; source snapshots are immutable and
-- historical migrations stay byte-for-byte untouched.
SET LOCAL search_path=accounting,pg_catalog;

CREATE TABLE IF NOT EXISTS accounting.tplus_recon_tasks (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    frequency TEXT NOT NULL CHECK (frequency IN ('daily','monthly')),
    period TEXT NOT NULL CHECK (period ~ '^[0-9]{4}-[0-9]{2}$'),
    scope_key TEXT NOT NULL CHECK (char_length(scope_key) IN (7,10)),
    scope_date TEXT,
    source_type TEXT NOT NULL CHECK (source_type IN ('tplus_report','opening_migration')),
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','balanced','diff','signed')),
    latest_run_id TEXT,
    latest_run_sha256 TEXT,
    latest_diff_count INTEGER NOT NULL DEFAULT 0 CHECK (latest_diff_count >= 0),
    latest_balanced INTEGER NOT NULL DEFAULT 0 CHECK (latest_balanced IN (0,1)),
    signed_run_id TEXT,
    signed_by TEXT REFERENCES accounting.users(id),
    signed_at TEXT,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL REFERENCES accounting.users(id),
    updated_at TEXT NOT NULL,
    UNIQUE (book_id, frequency, period, scope_key, source_type),
    CHECK (
        (frequency = 'monthly' AND scope_date IS NULL AND scope_key = period AND char_length(scope_key) = 7)
        OR (frequency = 'daily' AND scope_date IS NOT NULL AND scope_date = scope_key AND char_length(scope_key) = 10)
    )
);
CREATE INDEX IF NOT EXISTS idx_tplus_recon_tasks_company
    ON accounting.tplus_recon_tasks (firm_id, company_id, book_id, frequency);
CREATE INDEX IF NOT EXISTS idx_tplus_recon_tasks_status
    ON accounting.tplus_recon_tasks (firm_id, company_id, status);

CREATE TABLE IF NOT EXISTS accounting.tplus_recon_runs (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES accounting.tplus_recon_tasks(id),
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    frequency TEXT NOT NULL CHECK (frequency IN ('daily','monthly')),
    period TEXT NOT NULL CHECK (period ~ '^[0-9]{4}-[0-9]{2}$'),
    scope_key TEXT NOT NULL CHECK (char_length(scope_key) IN (7,10)),
    scope_date TEXT,
    source_type TEXT NOT NULL CHECK (source_type IN ('tplus_report','opening_migration')),
    version_no INTEGER NOT NULL CHECK (version_no >= 1),
    idempotency_key TEXT NOT NULL CHECK (char_length(btrim(idempotency_key)) BETWEEN 1 AND 120),
    source_name TEXT NOT NULL DEFAULT '' CHECK (char_length(source_name) <= 200),
    source_sha256 TEXT NOT NULL CHECK (char_length(source_sha256) = 64),
    source_content TEXT NOT NULL CHECK (char_length(source_content) <= 4000000),
    ledger_sha256 TEXT NOT NULL CHECK (char_length(ledger_sha256) = 64),
    ledger_snapshot_json TEXT NOT NULL CHECK (char_length(ledger_snapshot_json) <= 4000000),
    report_sha256 TEXT NOT NULL CHECK (char_length(report_sha256) = 64),
    our_total_opening_cents BIGINT NOT NULL DEFAULT 0,
    our_total_debit_cents BIGINT NOT NULL DEFAULT 0 CHECK (our_total_debit_cents >= 0),
    our_total_credit_cents BIGINT NOT NULL DEFAULT 0 CHECK (our_total_credit_cents >= 0),
    our_total_closing_cents BIGINT NOT NULL DEFAULT 0,
    tplus_total_opening_cents BIGINT NOT NULL DEFAULT 0,
    tplus_total_debit_cents BIGINT NOT NULL DEFAULT 0 CHECK (tplus_total_debit_cents >= 0),
    tplus_total_credit_cents BIGINT NOT NULL DEFAULT 0 CHECK (tplus_total_credit_cents >= 0),
    tplus_total_closing_cents BIGINT NOT NULL DEFAULT 0,
    account_count INTEGER NOT NULL DEFAULT 0 CHECK (account_count >= 0),
    matched_count INTEGER NOT NULL DEFAULT 0 CHECK (matched_count >= 0),
    diff_count INTEGER NOT NULL DEFAULT 0 CHECK (diff_count >= 0),
    blocking_diff_count INTEGER NOT NULL DEFAULT 0 CHECK (blocking_diff_count >= 0),
    status TEXT NOT NULL CHECK (status IN ('balanced','diff')),
    note TEXT NOT NULL DEFAULT '' CHECK (char_length(note) <= 500),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    UNIQUE (task_id, version_no),
    UNIQUE (task_id, idempotency_key),
    CHECK (
        (frequency = 'monthly' AND scope_date IS NULL AND scope_key = period)
        OR (frequency = 'daily' AND scope_date IS NOT NULL AND scope_date = scope_key)
    )
);
CREATE INDEX IF NOT EXISTS idx_tplus_recon_runs_task
    ON accounting.tplus_recon_runs (task_id, version_no);
CREATE INDEX IF NOT EXISTS idx_tplus_recon_runs_scope
    ON accounting.tplus_recon_runs (firm_id, company_id, book_id, created_at);

CREATE TABLE IF NOT EXISTS accounting.tplus_recon_differences (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES accounting.tplus_recon_runs(id),
    task_id TEXT NOT NULL REFERENCES accounting.tplus_recon_tasks(id),
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    line_no INTEGER NOT NULL CHECK (line_no >= 1),
    account_code TEXT NOT NULL CHECK (char_length(btrim(account_code)) BETWEEN 1 AND 40),
    our_account_name TEXT NOT NULL DEFAULT '' CHECK (char_length(our_account_name) <= 100),
    tplus_account_name TEXT NOT NULL DEFAULT '' CHECK (char_length(tplus_account_name) <= 100),
    category TEXT NOT NULL CHECK (category IN (
        'missing_in_tplus','extra_in_tplus','opening_diff','debit_diff','credit_diff','closing_diff','name_diff'
    )),
    field_name TEXT NOT NULL DEFAULT '' CHECK (char_length(field_name) <= 20),
    our_cents BIGINT,
    tplus_cents BIGINT,
    diff_cents BIGINT NOT NULL DEFAULT 0,
    blocking INTEGER NOT NULL DEFAULT 1 CHECK (blocking IN (0,1)),
    message TEXT NOT NULL CHECK (char_length(btrim(message)) BETWEEN 2 AND 500),
    trace_json TEXT NOT NULL DEFAULT '[]' CHECK (char_length(trace_json) <= 1000000),
    created_at TEXT NOT NULL,
    UNIQUE (run_id, account_code, category, field_name)
);
CREATE INDEX IF NOT EXISTS idx_tplus_recon_differences_run
    ON accounting.tplus_recon_differences (run_id, line_no);

CREATE TABLE IF NOT EXISTS accounting.tplus_recon_signoffs (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL UNIQUE REFERENCES accounting.tplus_recon_runs(id),
    task_id TEXT NOT NULL REFERENCES accounting.tplus_recon_tasks(id),
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    run_sha256 TEXT NOT NULL CHECK (char_length(run_sha256) = 64),
    diff_count_at_signoff INTEGER NOT NULL CHECK (diff_count_at_signoff = 0),
    signed_by TEXT NOT NULL REFERENCES accounting.users(id),
    signed_at TEXT NOT NULL,
    note TEXT NOT NULL CHECK (char_length(btrim(note)) BETWEEN 2 AND 500),
    signature_sha256 TEXT NOT NULL CHECK (char_length(signature_sha256) = 64),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tplus_recon_signoffs_task
    ON accounting.tplus_recon_signoffs (task_id, signed_at);

CREATE TABLE IF NOT EXISTS accounting.tplus_recon_events (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    task_id TEXT REFERENCES accounting.tplus_recon_tasks(id),
    run_id TEXT REFERENCES accounting.tplus_recon_runs(id),
    actor_id TEXT NOT NULL REFERENCES accounting.users(id),
    action TEXT NOT NULL CHECK (action IN ('task_created','run_created','signed')),
    details_json TEXT NOT NULL DEFAULT '{}' CHECK (char_length(details_json) <= 4000),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tplus_recon_events_task
    ON accounting.tplus_recon_events (task_id, created_at);
CREATE INDEX IF NOT EXISTS idx_tplus_recon_events_run
    ON accounting.tplus_recon_events (run_id, created_at);

-- Row level security ----------------------------------------------------------
ALTER TABLE accounting.tplus_recon_tasks ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.tplus_recon_tasks FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tplus_recon_tasks_tenant ON accounting.tplus_recon_tasks;
CREATE POLICY tplus_recon_tasks_tenant
    ON accounting.tplus_recon_tasks
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.tplus_recon_tasks
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.tplus_recon_tasks TO accounting_app;

ALTER TABLE accounting.tplus_recon_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.tplus_recon_runs FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tplus_recon_runs_tenant ON accounting.tplus_recon_runs;
CREATE POLICY tplus_recon_runs_tenant
    ON accounting.tplus_recon_runs
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.tplus_recon_runs
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.tplus_recon_runs TO accounting_app;

ALTER TABLE accounting.tplus_recon_differences ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.tplus_recon_differences FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tplus_recon_differences_tenant ON accounting.tplus_recon_differences;
CREATE POLICY tplus_recon_differences_tenant
    ON accounting.tplus_recon_differences
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.tplus_recon_differences
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.tplus_recon_differences TO accounting_app;

ALTER TABLE accounting.tplus_recon_signoffs ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.tplus_recon_signoffs FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tplus_recon_signoffs_tenant ON accounting.tplus_recon_signoffs;
CREATE POLICY tplus_recon_signoffs_tenant
    ON accounting.tplus_recon_signoffs
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.tplus_recon_signoffs
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.tplus_recon_signoffs TO accounting_app;

ALTER TABLE accounting.tplus_recon_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.tplus_recon_events FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tplus_recon_events_tenant ON accounting.tplus_recon_events;
CREATE POLICY tplus_recon_events_tenant
    ON accounting.tplus_recon_events
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id));
REVOKE ALL ON accounting.tplus_recon_events
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.tplus_recon_events TO accounting_app;

-- Guard functions -------------------------------------------------------------
CREATE OR REPLACE FUNCTION accounting.tplus_recon_tasks_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'tplus recon tasks are never deleted'
            USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NOT EXISTS (
            SELECT 1 FROM accounting.books b
            WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id
              AND b.company_id = NEW.company_id
        ) THEN
            RAISE EXCEPTION 'tplus recon task book scope mismatch'
                USING ERRCODE='55000';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.firm_id IS DISTINCT FROM OLD.firm_id
        OR NEW.company_id IS DISTINCT FROM OLD.company_id
        OR NEW.book_id IS DISTINCT FROM OLD.book_id
        OR NEW.frequency IS DISTINCT FROM OLD.frequency
        OR NEW.period IS DISTINCT FROM OLD.period
        OR NEW.scope_key IS DISTINCT FROM OLD.scope_key
        OR NEW.scope_date IS DISTINCT FROM OLD.scope_date
        OR NEW.source_type IS DISTINCT FROM OLD.source_type
        OR NEW.created_by IS DISTINCT FROM OLD.created_by
        OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'tplus recon task identity is immutable'
            USING ERRCODE='55000';
    END IF;
    IF NEW.version < OLD.version THEN
        RAISE EXCEPTION 'tplus recon task version is monotonic'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.tplus_recon_tasks_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS tplus_recon_tasks_guard_trg ON accounting.tplus_recon_tasks;
CREATE TRIGGER tplus_recon_tasks_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_recon_tasks
    FOR EACH ROW EXECUTE FUNCTION accounting.tplus_recon_tasks_guard();

CREATE OR REPLACE FUNCTION accounting.tplus_recon_runs_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'tplus recon runs are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.tplus_recon_tasks t
        WHERE t.id = NEW.task_id AND t.firm_id = NEW.firm_id
          AND t.company_id = NEW.company_id AND t.book_id = NEW.book_id
          AND t.frequency = NEW.frequency AND t.period = NEW.period
          AND t.scope_key = NEW.scope_key AND t.source_type = NEW.source_type
    ) OR NEW.version_no <> (
        SELECT COALESCE(MAX(r.version_no), 0) + 1
        FROM accounting.tplus_recon_runs r WHERE r.task_id = NEW.task_id
    ) THEN
        RAISE EXCEPTION 'tplus recon run must be the next version of its task'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.tplus_recon_runs_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS tplus_recon_runs_guard_trg ON accounting.tplus_recon_runs;
CREATE TRIGGER tplus_recon_runs_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_recon_runs
    FOR EACH ROW EXECUTE FUNCTION accounting.tplus_recon_runs_guard();

CREATE OR REPLACE FUNCTION accounting.tplus_recon_differences_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'tplus recon differences are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.tplus_recon_runs r
        WHERE r.id = NEW.run_id AND r.task_id = NEW.task_id
          AND r.firm_id = NEW.firm_id AND r.company_id = NEW.company_id
          AND r.book_id = NEW.book_id
    ) THEN
        RAISE EXCEPTION 'tplus recon difference must belong to its run'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.tplus_recon_differences_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS tplus_recon_differences_guard_trg ON accounting.tplus_recon_differences;
CREATE TRIGGER tplus_recon_differences_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_recon_differences
    FOR EACH ROW EXECUTE FUNCTION accounting.tplus_recon_differences_guard();

CREATE OR REPLACE FUNCTION accounting.tplus_recon_signoffs_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'tplus recon signoffs are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.tplus_recon_runs r
        JOIN accounting.tplus_recon_tasks t ON t.id = r.task_id
        WHERE r.id = NEW.run_id AND r.task_id = NEW.task_id
          AND r.firm_id = NEW.firm_id AND r.company_id = NEW.company_id
          AND r.book_id = NEW.book_id AND r.status = 'balanced'
          AND r.diff_count = 0 AND r.report_sha256 = NEW.run_sha256
          AND t.latest_run_id = r.id
          AND r.created_by <> NEW.signed_by
    ) THEN
        RAISE EXCEPTION 'tplus recon signoff requires the latest zero-diff balanced run and an independent signer'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.tplus_recon_signoffs_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS tplus_recon_signoffs_guard_trg ON accounting.tplus_recon_signoffs;
CREATE TRIGGER tplus_recon_signoffs_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_recon_signoffs
    FOR EACH ROW EXECUTE FUNCTION accounting.tplus_recon_signoffs_guard();

CREATE OR REPLACE FUNCTION accounting.tplus_recon_events_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        RAISE EXCEPTION 'tplus recon events are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.books b
        WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id
          AND b.company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'tplus recon event scope mismatch'
            USING ERRCODE='55000';
    END IF;
    IF NEW.task_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM accounting.tplus_recon_tasks t
        WHERE t.id = NEW.task_id AND t.firm_id = NEW.firm_id
          AND t.company_id = NEW.company_id AND t.book_id = NEW.book_id
    ) THEN
        RAISE EXCEPTION 'tplus recon event task scope mismatch'
            USING ERRCODE='55000';
    END IF;
    IF NEW.run_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM accounting.tplus_recon_runs r
        WHERE r.id = NEW.run_id AND r.firm_id = NEW.firm_id
          AND r.company_id = NEW.company_id AND r.book_id = NEW.book_id
    ) THEN
        RAISE EXCEPTION 'tplus recon event run scope mismatch'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.tplus_recon_events_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS tplus_recon_events_guard_trg ON accounting.tplus_recon_events;
CREATE TRIGGER tplus_recon_events_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_recon_events
    FOR EACH ROW EXECUTE FUNCTION accounting.tplus_recon_events_guard();

-- Company write gate triggers -------------------------------------------------
DROP TRIGGER IF EXISTS tplus_recon_tasks_company_write ON accounting.tplus_recon_tasks;
CREATE TRIGGER tplus_recon_tasks_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_recon_tasks
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS tplus_recon_runs_company_write ON accounting.tplus_recon_runs;
CREATE TRIGGER tplus_recon_runs_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_recon_runs
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS tplus_recon_differences_company_write ON accounting.tplus_recon_differences;
CREATE TRIGGER tplus_recon_differences_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_recon_differences
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS tplus_recon_signoffs_company_write ON accounting.tplus_recon_signoffs;
CREATE TRIGGER tplus_recon_signoffs_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_recon_signoffs
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS tplus_recon_events_company_write ON accounting.tplus_recon_events;
CREATE TRIGGER tplus_recon_events_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.tplus_recon_events
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
