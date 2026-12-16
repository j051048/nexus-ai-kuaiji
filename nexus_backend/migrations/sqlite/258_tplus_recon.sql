-- compatibility: incremental
-- P2 D5: read-only dual-run (T+ vs our books) reconciliation tasks, runs,
-- per-cent differences with voucher trace and independent sign-off records.
-- Also feeds the deactivation gate that blocks switching ledger authority back
-- to 'ours' while differences remain. Nothing here posts vouchers, adjusts
-- balances or fabricates T+ confirmations; source snapshots are immutable and
-- historical migrations stay byte-for-byte untouched.
CREATE TABLE tplus_recon_tasks (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    frequency TEXT NOT NULL CHECK (frequency IN ('daily','monthly')),
    period TEXT NOT NULL CHECK (length(period)=7),
    scope_key TEXT NOT NULL CHECK (length(scope_key) IN (7,10)),
    scope_date TEXT,
    source_type TEXT NOT NULL CHECK (source_type IN ('tplus_report','opening_migration')),
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','balanced','diff','signed')),
    latest_run_id TEXT,
    latest_run_sha256 TEXT,
    latest_diff_count INTEGER NOT NULL DEFAULT 0 CHECK (latest_diff_count >= 0),
    latest_balanced INTEGER NOT NULL DEFAULT 0 CHECK (latest_balanced IN (0,1)),
    signed_run_id TEXT,
    signed_by TEXT REFERENCES users(id),
    signed_at TEXT,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL REFERENCES users(id),
    updated_at TEXT NOT NULL,
    UNIQUE (book_id, frequency, period, scope_key, source_type),
    CHECK (
        (frequency = 'monthly' AND scope_date IS NULL AND scope_key = period AND length(scope_key) = 7)
        OR (frequency = 'daily' AND scope_date IS NOT NULL AND scope_date = scope_key AND length(scope_key) = 10)
    )
);
CREATE INDEX idx_tplus_recon_tasks_company ON tplus_recon_tasks (firm_id, company_id, book_id, frequency);
CREATE INDEX idx_tplus_recon_tasks_status ON tplus_recon_tasks (firm_id, company_id, status);

CREATE TABLE tplus_recon_runs (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES tplus_recon_tasks(id),
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    frequency TEXT NOT NULL CHECK (frequency IN ('daily','monthly')),
    period TEXT NOT NULL CHECK (length(period)=7),
    scope_key TEXT NOT NULL CHECK (length(scope_key) IN (7,10)),
    scope_date TEXT,
    source_type TEXT NOT NULL CHECK (source_type IN ('tplus_report','opening_migration')),
    version_no INTEGER NOT NULL CHECK (version_no >= 1),
    idempotency_key TEXT NOT NULL CHECK (length(trim(idempotency_key)) BETWEEN 1 AND 120),
    source_name TEXT NOT NULL DEFAULT '' CHECK (length(source_name) <= 200),
    source_sha256 TEXT NOT NULL CHECK (length(source_sha256) = 64),
    source_content TEXT NOT NULL CHECK (length(source_content) <= 4000000),
    ledger_sha256 TEXT NOT NULL CHECK (length(ledger_sha256) = 64),
    ledger_snapshot_json TEXT NOT NULL CHECK (length(ledger_snapshot_json) <= 4000000),
    report_sha256 TEXT NOT NULL CHECK (length(report_sha256) = 64),
    our_total_opening_cents INTEGER NOT NULL DEFAULT 0,
    our_total_debit_cents INTEGER NOT NULL DEFAULT 0 CHECK (our_total_debit_cents >= 0),
    our_total_credit_cents INTEGER NOT NULL DEFAULT 0 CHECK (our_total_credit_cents >= 0),
    our_total_closing_cents INTEGER NOT NULL DEFAULT 0,
    tplus_total_opening_cents INTEGER NOT NULL DEFAULT 0,
    tplus_total_debit_cents INTEGER NOT NULL DEFAULT 0 CHECK (tplus_total_debit_cents >= 0),
    tplus_total_credit_cents INTEGER NOT NULL DEFAULT 0 CHECK (tplus_total_credit_cents >= 0),
    tplus_total_closing_cents INTEGER NOT NULL DEFAULT 0,
    account_count INTEGER NOT NULL DEFAULT 0 CHECK (account_count >= 0),
    matched_count INTEGER NOT NULL DEFAULT 0 CHECK (matched_count >= 0),
    diff_count INTEGER NOT NULL DEFAULT 0 CHECK (diff_count >= 0),
    blocking_diff_count INTEGER NOT NULL DEFAULT 0 CHECK (blocking_diff_count >= 0),
    status TEXT NOT NULL CHECK (status IN ('balanced','diff')),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 500),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    UNIQUE (task_id, version_no),
    UNIQUE (task_id, idempotency_key),
    CHECK (
        (frequency = 'monthly' AND scope_date IS NULL AND scope_key = period)
        OR (frequency = 'daily' AND scope_date IS NOT NULL AND scope_date = scope_key)
    )
);
CREATE INDEX idx_tplus_recon_runs_task ON tplus_recon_runs (task_id, version_no);
CREATE INDEX idx_tplus_recon_runs_scope ON tplus_recon_runs (firm_id, company_id, book_id, created_at);

CREATE TABLE tplus_recon_differences (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES tplus_recon_runs(id),
    task_id TEXT NOT NULL REFERENCES tplus_recon_tasks(id),
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    line_no INTEGER NOT NULL CHECK (line_no >= 1),
    account_code TEXT NOT NULL CHECK (length(trim(account_code)) BETWEEN 1 AND 40),
    our_account_name TEXT NOT NULL DEFAULT '' CHECK (length(our_account_name) <= 100),
    tplus_account_name TEXT NOT NULL DEFAULT '' CHECK (length(tplus_account_name) <= 100),
    category TEXT NOT NULL CHECK (category IN (
        'missing_in_tplus','extra_in_tplus','opening_diff','debit_diff','credit_diff','closing_diff','name_diff'
    )),
    field_name TEXT NOT NULL DEFAULT '' CHECK (length(field_name) <= 20),
    our_cents INTEGER,
    tplus_cents INTEGER,
    diff_cents INTEGER NOT NULL DEFAULT 0,
    blocking INTEGER NOT NULL DEFAULT 1 CHECK (blocking IN (0,1)),
    message TEXT NOT NULL CHECK (length(trim(message)) BETWEEN 2 AND 500),
    trace_json TEXT NOT NULL DEFAULT '[]' CHECK (length(trace_json) <= 1000000),
    created_at TEXT NOT NULL,
    UNIQUE (run_id, account_code, category, field_name)
);
CREATE INDEX idx_tplus_recon_differences_run ON tplus_recon_differences (run_id, line_no);

CREATE TABLE tplus_recon_signoffs (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL UNIQUE REFERENCES tplus_recon_runs(id),
    task_id TEXT NOT NULL REFERENCES tplus_recon_tasks(id),
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    run_sha256 TEXT NOT NULL CHECK (length(run_sha256) = 64),
    diff_count_at_signoff INTEGER NOT NULL CHECK (diff_count_at_signoff = 0),
    signed_by TEXT NOT NULL REFERENCES users(id),
    signed_at TEXT NOT NULL,
    note TEXT NOT NULL CHECK (length(trim(note)) BETWEEN 2 AND 500),
    signature_sha256 TEXT NOT NULL CHECK (length(signature_sha256) = 64),
    created_at TEXT NOT NULL
);
CREATE INDEX idx_tplus_recon_signoffs_task ON tplus_recon_signoffs (task_id, signed_at);

CREATE TABLE tplus_recon_events (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    task_id TEXT REFERENCES tplus_recon_tasks(id),
    run_id TEXT REFERENCES tplus_recon_runs(id),
    actor_id TEXT NOT NULL REFERENCES users(id),
    action TEXT NOT NULL CHECK (action IN ('task_created','run_created','signed')),
    details_json TEXT NOT NULL DEFAULT '{}' CHECK (length(details_json) <= 4000),
    created_at TEXT NOT NULL
);
CREATE INDEX idx_tplus_recon_events_task ON tplus_recon_events (task_id, created_at);
CREATE INDEX idx_tplus_recon_events_run ON tplus_recon_events (run_id, created_at);

-- Guard triggers ---------------------------------------------------------------
CREATE TRIGGER tplus_recon_tasks_insert_guard
BEFORE INSERT ON tplus_recon_tasks
WHEN NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
)
BEGIN
    SELECT RAISE(ABORT, 'tplus recon task book scope mismatch');
END;

CREATE TRIGGER tplus_recon_tasks_identity_guard
BEFORE UPDATE ON tplus_recon_tasks
WHEN NEW.firm_id IS NOT OLD.firm_id
  OR NEW.company_id IS NOT OLD.company_id
  OR NEW.book_id IS NOT OLD.book_id
  OR NEW.frequency IS NOT OLD.frequency
  OR NEW.period IS NOT OLD.period
  OR NEW.scope_key IS NOT OLD.scope_key
  OR NEW.scope_date IS NOT OLD.scope_date
  OR NEW.source_type IS NOT OLD.source_type
  OR NEW.created_by IS NOT OLD.created_by
  OR NEW.created_at IS NOT OLD.created_at
BEGIN
    SELECT RAISE(ABORT, 'tplus recon task identity is immutable');
END;

CREATE TRIGGER tplus_recon_tasks_version_guard
BEFORE UPDATE ON tplus_recon_tasks
WHEN NEW.version < OLD.version
BEGIN
    SELECT RAISE(ABORT, 'tplus recon task version is monotonic');
END;

CREATE TRIGGER tplus_recon_tasks_no_delete
BEFORE DELETE ON tplus_recon_tasks
BEGIN
    SELECT RAISE(ABORT, 'tplus recon tasks are never deleted');
END;

CREATE TRIGGER tplus_recon_runs_insert_guard
BEFORE INSERT ON tplus_recon_runs
WHEN NOT EXISTS (
    SELECT 1 FROM tplus_recon_tasks t
    WHERE t.id = NEW.task_id AND t.firm_id = NEW.firm_id AND t.company_id = NEW.company_id
      AND t.book_id = NEW.book_id AND t.frequency = NEW.frequency AND t.period = NEW.period
      AND t.scope_key = NEW.scope_key AND t.source_type = NEW.source_type
)
OR NEW.version_no <> (
    SELECT COALESCE(MAX(version_no), 0) + 1 FROM tplus_recon_runs WHERE task_id = NEW.task_id
)
BEGIN
    SELECT RAISE(ABORT, 'tplus recon run must be the next version of its task');
END;

CREATE TRIGGER tplus_recon_runs_no_update
BEFORE UPDATE ON tplus_recon_runs
BEGIN
    SELECT RAISE(ABORT, 'tplus recon runs are append-only');
END;

CREATE TRIGGER tplus_recon_runs_no_delete
BEFORE DELETE ON tplus_recon_runs
BEGIN
    SELECT RAISE(ABORT, 'tplus recon runs are append-only');
END;

CREATE TRIGGER tplus_recon_differences_insert_guard
BEFORE INSERT ON tplus_recon_differences
WHEN NOT EXISTS (
    SELECT 1 FROM tplus_recon_runs r
    WHERE r.id = NEW.run_id AND r.task_id = NEW.task_id AND r.firm_id = NEW.firm_id
      AND r.company_id = NEW.company_id AND r.book_id = NEW.book_id
)
BEGIN
    SELECT RAISE(ABORT, 'tplus recon difference must belong to its run');
END;

CREATE TRIGGER tplus_recon_differences_no_update
BEFORE UPDATE ON tplus_recon_differences
BEGIN
    SELECT RAISE(ABORT, 'tplus recon differences are append-only');
END;

CREATE TRIGGER tplus_recon_differences_no_delete
BEFORE DELETE ON tplus_recon_differences
BEGIN
    SELECT RAISE(ABORT, 'tplus recon differences are append-only');
END;

CREATE TRIGGER tplus_recon_signoffs_insert_guard
BEFORE INSERT ON tplus_recon_signoffs
WHEN NOT EXISTS (
    SELECT 1 FROM tplus_recon_runs r
    JOIN tplus_recon_tasks t ON t.id = r.task_id
    WHERE r.id = NEW.run_id AND r.task_id = NEW.task_id AND r.firm_id = NEW.firm_id
      AND r.company_id = NEW.company_id AND r.book_id = NEW.book_id
      AND r.status = 'balanced' AND r.diff_count = 0
      AND r.report_sha256 = NEW.run_sha256
      AND t.latest_run_id = r.id
      AND r.created_by <> NEW.signed_by
)
BEGIN
    SELECT RAISE(ABORT, 'tplus recon signoff requires the latest zero-diff balanced run and an independent signer');
END;

CREATE TRIGGER tplus_recon_signoffs_no_update
BEFORE UPDATE ON tplus_recon_signoffs
BEGIN
    SELECT RAISE(ABORT, 'tplus recon signoffs are append-only');
END;

CREATE TRIGGER tplus_recon_signoffs_no_delete
BEFORE DELETE ON tplus_recon_signoffs
BEGIN
    SELECT RAISE(ABORT, 'tplus recon signoffs are append-only');
END;

CREATE TRIGGER tplus_recon_events_insert_guard
BEFORE INSERT ON tplus_recon_events
WHEN NOT EXISTS (
    SELECT 1 FROM books b
    WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
)
OR (NEW.task_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM tplus_recon_tasks t
    WHERE t.id = NEW.task_id AND t.firm_id = NEW.firm_id AND t.company_id = NEW.company_id
      AND t.book_id = NEW.book_id
))
OR (NEW.run_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM tplus_recon_runs r
    WHERE r.id = NEW.run_id AND r.firm_id = NEW.firm_id AND r.company_id = NEW.company_id
      AND r.book_id = NEW.book_id
))
BEGIN
    SELECT RAISE(ABORT, 'tplus recon event scope mismatch');
END;

CREATE TRIGGER tplus_recon_events_no_update
BEFORE UPDATE ON tplus_recon_events
BEGIN
    SELECT RAISE(ABORT, 'tplus recon events are append-only');
END;

CREATE TRIGGER tplus_recon_events_no_delete
BEFORE DELETE ON tplus_recon_events
BEGIN
    SELECT RAISE(ABORT, 'tplus recon events are append-only');
END;
