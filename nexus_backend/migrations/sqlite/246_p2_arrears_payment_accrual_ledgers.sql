-- compatibility: incremental
-- P2 B1/B2/B3: widen document types (arrears settlement / payment ledger) and
-- add ledger tables for arrears profiles, payment ledger entries, accrual
-- dictionaries, versioned mapping templates and accrual plans.
-- Historical migrations 242/243/245 stay byte-for-byte untouched; this forward
-- migration rebuilds accounting_documents only to widen the document_type CHECK.

DROP TRIGGER IF EXISTS accounting_documents_no_delete;
DROP TRIGGER IF EXISTS accounting_documents_identity_guard;
DROP TRIGGER IF EXISTS accounting_documents_state_guard;
-- Child-table triggers reference accounting_documents, so they must be
-- suspended around the table rebuild and restored with the same definitions
-- from 242/243/245 (historical migrations stay untouched).
DROP TRIGGER IF EXISTS accounting_document_lines_insert_guard;
DROP TRIGGER IF EXISTS accounting_document_lines_update_guard;
DROP TRIGGER IF EXISTS accounting_document_lines_delete_guard;
DROP TRIGGER IF EXISTS accounting_document_vouchers_insert_guard;
DROP TRIGGER IF EXISTS accounting_document_vouchers_update_guard;
DROP TRIGGER IF EXISTS accounting_document_attachments_insert_guard;

CREATE TABLE accounting_documents_v2 (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    document_type TEXT NOT NULL CHECK (document_type IN (
        'income_confirmation','receipt_settlement','accrual_amortization',
        'arrears_settlement','payment_ledger'
    )),
    document_no TEXT NOT NULL,
    period TEXT NOT NULL,
    document_date TEXT NOT NULL,
    summary TEXT NOT NULL CHECK (length(trim(summary)) BETWEEN 1 AND 200),
    counterparty TEXT NOT NULL DEFAULT '' CHECK (length(counterparty) <= 120),
    currency TEXT NOT NULL DEFAULT 'CNY' CHECK (currency = 'CNY'),
    total_amount_cents INTEGER NOT NULL CHECK (total_amount_cents > 0),
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN (
        'draft','submitted','approved','rejected','cancelled','reversed'
    )),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    reversal_of_id TEXT REFERENCES accounting_documents(id),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    updated_by TEXT REFERENCES users(id),
    updated_at TEXT NOT NULL,
    submitted_by TEXT REFERENCES users(id),
    submitted_at TEXT,
    reviewed_by TEXT REFERENCES users(id),
    reviewed_at TEXT,
    review_note TEXT NOT NULL DEFAULT '' CHECK (length(review_note) <= 1000),
    cancelled_by TEXT REFERENCES users(id),
    cancelled_at TEXT,
    cancel_reason TEXT NOT NULL DEFAULT '' CHECK (length(cancel_reason) <= 1000),
    CHECK (
        length(period) = 7
        AND substr(period, 1, 4) BETWEEN '2000' AND '2999'
        AND substr(period, 5, 1) = '-'
        AND CAST(substr(period, 6, 2) AS INTEGER) BETWEEN 1 AND 12
        AND substr(period, 6) NOT GLOB '*[^0-9]*'
    ),
    CHECK (
        length(document_date) = 10
        AND substr(document_date, 1, 4) BETWEEN '2000' AND '2999'
        AND substr(document_date, 5, 1) = '-'
        AND substr(document_date, 8, 1) = '-'
        AND CAST(substr(document_date, 6, 2) AS INTEGER) BETWEEN 1 AND 12
        AND CAST(substr(document_date, 9, 2) AS INTEGER) BETWEEN 1 AND 31
        AND substr(document_date, 6, 2) NOT GLOB '*[^0-9]*'
        AND substr(document_date, 9, 2) NOT GLOB '*[^0-9]*'
    ),
    CHECK (
        length(document_no) >= 12
        AND document_no GLOB '记-[0-9][0-9][0-9][0-9][0-9][0-9]-*'
        AND substr(document_no, 10) NOT GLOB '*[^0-9]*'
    ),
    CHECK (substr(document_no, 3, 6) = replace(period, '-', '')),
    CHECK (substr(document_date, 1, 7) = period),
    CHECK (reversal_of_id IS NULL OR reversal_of_id <> id),
    CHECK (status NOT IN ('submitted','approved','rejected','reversed')
        OR (submitted_by IS NOT NULL AND submitted_at IS NOT NULL)),
    CHECK (status NOT IN ('approved','rejected','reversed')
        OR (reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL)),
    CHECK (reviewed_by IS NULL OR reviewed_by <> created_by),
    CHECK (status <> 'cancelled'
        OR (cancelled_by IS NOT NULL AND cancelled_at IS NOT NULL)),
    UNIQUE (firm_id, company_id, document_no),
    UNIQUE (id, firm_id, company_id)
);

INSERT INTO accounting_documents_v2 (
    id, firm_id, company_id, book_id, document_type, document_no, period,
    document_date, summary, counterparty, currency, total_amount_cents, status,
    version, reversal_of_id, created_by, created_at, updated_by, updated_at,
    submitted_by, submitted_at, reviewed_by, reviewed_at, review_note,
    cancelled_by, cancelled_at, cancel_reason
)
SELECT
    id, firm_id, company_id, book_id, document_type, document_no, period,
    document_date, summary, counterparty, currency, total_amount_cents, status,
    version, reversal_of_id, created_by, created_at, updated_by, updated_at,
    submitted_by, submitted_at, reviewed_by, reviewed_at, review_note,
    cancelled_by, cancelled_at, cancel_reason
FROM accounting_documents;

DROP TABLE accounting_documents;
ALTER TABLE accounting_documents_v2 RENAME TO accounting_documents;

CREATE INDEX IF NOT EXISTS idx_accounting_documents_book
    ON accounting_documents (book_id, created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_accounting_documents_scope
    ON accounting_documents (firm_id, company_id, period, status);
CREATE INDEX IF NOT EXISTS idx_accounting_documents_status
    ON accounting_documents (book_id, status, document_date);

CREATE TRIGGER IF NOT EXISTS accounting_document_lines_insert_guard
BEFORE INSERT ON accounting_document_lines
WHEN NOT EXISTS (
    SELECT 1 FROM accounting_documents d
    WHERE d.id = NEW.document_id
      AND d.firm_id = NEW.firm_id
      AND d.company_id = NEW.company_id
      AND d.status = 'draft'
)
BEGIN
    SELECT RAISE(ABORT, 'accounting document lines may only be inserted on a draft document');
END;

CREATE TRIGGER IF NOT EXISTS accounting_document_lines_update_guard
BEFORE UPDATE ON accounting_document_lines
WHEN NOT EXISTS (
    SELECT 1 FROM accounting_documents d
    WHERE d.id = OLD.document_id AND d.status = 'draft'
) OR NEW.id <> OLD.id
    OR NEW.firm_id <> OLD.firm_id
    OR NEW.company_id <> OLD.company_id
    OR NEW.document_id <> OLD.document_id
    OR NEW.line_no <> OLD.line_no
BEGIN
    SELECT RAISE(ABORT, 'accounting document lines may only be edited on a draft document');
END;

CREATE TRIGGER IF NOT EXISTS accounting_document_lines_delete_guard
BEFORE DELETE ON accounting_document_lines
WHEN NOT EXISTS (
    SELECT 1 FROM accounting_documents d
    WHERE d.id = OLD.document_id AND d.status = 'draft'
)
BEGIN
    SELECT RAISE(ABORT, 'accounting document lines may only be removed from a draft document');
END;

CREATE TRIGGER IF NOT EXISTS accounting_document_vouchers_insert_guard
BEFORE INSERT ON accounting_document_vouchers
WHEN NEW.voucher_id IS NOT NULL OR NOT EXISTS (
    SELECT 1
    FROM accounting_documents d
    JOIN manual_review_requests r ON r.id = NEW.review_request_id
    WHERE d.id = NEW.document_id
      AND d.firm_id = NEW.firm_id
      AND d.company_id = NEW.company_id
      AND d.book_id = NEW.book_id
      AND r.book_id = NEW.book_id
)
BEGIN
    SELECT RAISE(ABORT, 'document voucher link must reference a same-book document and review request');
END;

CREATE TRIGGER IF NOT EXISTS accounting_document_vouchers_update_guard
BEFORE UPDATE ON accounting_document_vouchers
WHEN NEW.id <> OLD.id
    OR NEW.firm_id <> OLD.firm_id
    OR NEW.company_id <> OLD.company_id
    OR NEW.book_id <> OLD.book_id
    OR NEW.document_id <> OLD.document_id
    OR NEW.kind <> OLD.kind
    OR NEW.created_by <> OLD.created_by
    OR NEW.created_at <> OLD.created_at
    OR NEW.attempt < OLD.attempt
    OR (OLD.voucher_id IS NOT NULL AND NEW.voucher_id IS NOT OLD.voucher_id)
    OR NOT EXISTS (
        SELECT 1
        FROM accounting_documents d
        JOIN manual_review_requests r ON r.id = NEW.review_request_id
        WHERE d.id = NEW.document_id
          AND d.firm_id = NEW.firm_id
          AND d.company_id = NEW.company_id
          AND d.book_id = NEW.book_id
          AND r.book_id = NEW.book_id
    )
    OR (NEW.voucher_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM vouchers v WHERE v.id = NEW.voucher_id AND v.book_id = NEW.book_id
    ))
BEGIN
    SELECT RAISE(ABORT, 'document voucher link is guarded and must stay within its book');
END;

CREATE TRIGGER IF NOT EXISTS accounting_document_attachments_insert_guard
BEFORE INSERT ON accounting_document_attachments
WHEN NOT EXISTS (
    SELECT 1 FROM accounting_documents d
    WHERE d.id = NEW.document_id
      AND d.firm_id = NEW.firm_id
      AND d.company_id = NEW.company_id
      AND d.book_id = NEW.book_id
      AND d.status = 'draft'
)
BEGIN
    SELECT RAISE(ABORT, 'document evidence attachments may only be added to a draft document');
END;

CREATE TRIGGER accounting_documents_no_delete
BEFORE DELETE ON accounting_documents
BEGIN
    SELECT RAISE(ABORT, 'accounting document cannot be deleted');
END;

CREATE TRIGGER accounting_documents_identity_guard
BEFORE UPDATE ON accounting_documents
WHEN NEW.id <> OLD.id
    OR NEW.firm_id <> OLD.firm_id
    OR NEW.company_id <> OLD.company_id
    OR NEW.book_id <> OLD.book_id
    OR NEW.document_type <> OLD.document_type
    OR NEW.document_no <> OLD.document_no
    OR NEW.period <> OLD.period
    OR NEW.created_by <> OLD.created_by
    OR NEW.created_at <> OLD.created_at
    OR NEW.reversal_of_id IS NOT OLD.reversal_of_id
    OR NEW.version <= OLD.version
    OR OLD.status IN ('cancelled','reversed')
BEGIN
    SELECT RAISE(ABORT, 'accounting document identity, version or terminal state is protected');
END;

CREATE TRIGGER accounting_documents_state_guard
BEFORE UPDATE ON accounting_documents
WHEN (
    NEW.status <> OLD.status
    AND NOT (
        (OLD.status = 'draft' AND NEW.status IN ('submitted','cancelled'))
        OR (OLD.status = 'submitted' AND NEW.status IN ('approved','rejected','cancelled'))
        OR (OLD.status = 'rejected' AND NEW.status IN ('submitted','cancelled'))
        OR (OLD.status = 'approved' AND NEW.status = 'reversed')
    )
) OR (
    NEW.status = OLD.status AND OLD.status <> 'draft'
)
BEGIN
    SELECT RAISE(ABORT, 'invalid accounting document status transition');
END;

-- Generic append-only audit events for ledger dictionaries and entries.
CREATE TABLE IF NOT EXISTS ledger_audit_events (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    entity_type TEXT NOT NULL CHECK (entity_type IN (
        'arrears_profile','payment_ledger_entry','accrual_dictionary',
        'accrual_dictionary_version','accrual_mapping_template',
        'accrual_mapping_template_version','accrual_plan'
    )),
    entity_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK (length(trim(action)) BETWEEN 1 AND 80),
    actor_id TEXT NOT NULL REFERENCES users(id),
    details_json TEXT NOT NULL DEFAULT '{}' CHECK (length(details_json) <= 8000),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ledger_audit_events_entity
    ON ledger_audit_events (entity_type, entity_id, created_at);
CREATE INDEX IF NOT EXISTS idx_ledger_audit_events_scope
    ON ledger_audit_events (book_id, created_at);

CREATE TRIGGER ledger_audit_events_no_update
BEFORE UPDATE ON ledger_audit_events
BEGIN
    SELECT RAISE(ABORT, 'ledger audit events are append-only');
END;

CREATE TRIGGER ledger_audit_events_no_delete
BEFORE DELETE ON ledger_audit_events
BEGIN
    SELECT RAISE(ABORT, 'ledger audit events are append-only');
END;

-- B1: arrears settlement profile attached 1:1 to an accounting_documents row.
CREATE TABLE IF NOT EXISTS arrears_settlement_profiles (
    document_id TEXT PRIMARY KEY REFERENCES accounting_documents(id),
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    as_of_date TEXT NOT NULL CHECK (length(as_of_date) = 10 AND as_of_date GLOB '20[0-9][0-9]-[0-1][0-9]-[0-3][0-9]'),
    customer_external_id TEXT NOT NULL DEFAULT '' CHECK (length(customer_external_id) <= 120),
    customer_name TEXT NOT NULL CHECK (length(trim(customer_name)) BETWEEN 1 AND 120),
    contract_ref TEXT NOT NULL DEFAULT '' CHECK (length(contract_ref) <= 120),
    source_kind TEXT NOT NULL DEFAULT 'subledger' CHECK (source_kind IN ('subledger','fee','mixed')),
    fee_receivable_ids_json TEXT NOT NULL DEFAULT '[]',
    subledger_item_ids_json TEXT NOT NULL DEFAULT '[]',
    aging_snapshot_json TEXT NOT NULL,
    collection_records_json TEXT NOT NULL DEFAULT '[]',
    bucket_current_cents INTEGER NOT NULL DEFAULT 0 CHECK (bucket_current_cents >= 0),
    bucket_1_30_cents INTEGER NOT NULL DEFAULT 0 CHECK (bucket_1_30_cents >= 0),
    bucket_31_60_cents INTEGER NOT NULL DEFAULT 0 CHECK (bucket_31_60_cents >= 0),
    bucket_61_90_cents INTEGER NOT NULL DEFAULT 0 CHECK (bucket_61_90_cents >= 0),
    bucket_over_90_cents INTEGER NOT NULL DEFAULT 0 CHECK (bucket_over_90_cents >= 0),
    total_outstanding_cents INTEGER NOT NULL CHECK (total_outstanding_cents > 0),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    updated_by TEXT REFERENCES users(id),
    updated_at TEXT NOT NULL,
    UNIQUE (document_id, book_id)
);
CREATE INDEX IF NOT EXISTS idx_arrears_profiles_scope
    ON arrears_settlement_profiles (book_id, customer_external_id, contract_ref);

CREATE TRIGGER arrears_profiles_insert_guard
BEFORE INSERT ON arrears_settlement_profiles
WHEN NOT EXISTS (
    SELECT 1 FROM accounting_documents d
    WHERE d.id = NEW.document_id
      AND d.firm_id = NEW.firm_id
      AND d.company_id = NEW.company_id
      AND d.book_id = NEW.book_id
      AND d.document_type = 'arrears_settlement'
      AND d.status = 'draft'
)
BEGIN
    SELECT RAISE(ABORT, 'arrears profile must belong to a draft arrears settlement document');
END;

CREATE TRIGGER arrears_profiles_update_guard
BEFORE UPDATE ON arrears_settlement_profiles
WHEN NEW.document_id <> OLD.document_id
    OR NEW.firm_id <> OLD.firm_id
    OR NEW.company_id <> OLD.company_id
    OR NEW.book_id <> OLD.book_id
    OR NEW.created_by <> OLD.created_by
    OR NEW.created_at <> OLD.created_at
    OR NOT EXISTS (
        SELECT 1 FROM accounting_documents d
        WHERE d.id = OLD.document_id
          AND d.firm_id = OLD.firm_id
          AND d.company_id = OLD.company_id
          AND d.book_id = OLD.book_id
          AND d.status = 'draft'
    )
BEGIN
    SELECT RAISE(ABORT, 'arrears profile may only be edited while its document is draft');
END;

CREATE TRIGGER arrears_profiles_no_delete
BEFORE DELETE ON arrears_settlement_profiles
BEGIN
    SELECT RAISE(ABORT, 'arrears profile cannot be deleted');
END;

-- B2: payment ledger entries imported from OA paid lists / payment requests.
CREATE TABLE IF NOT EXISTS payment_ledger_entries (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    period TEXT NOT NULL CHECK (length(period) = 7 AND period GLOB '20[0-9][0-9]-[0-1][0-9]'),
    source_type TEXT NOT NULL CHECK (source_type IN ('oa_paid_list','payment_request','manual')),
    source_ref TEXT NOT NULL CHECK (length(trim(source_ref)) BETWEEN 1 AND 160),
    oa_snapshot_id TEXT REFERENCES oa_approval_snapshots(id),
    oa_event_id TEXT NOT NULL DEFAULT '' CHECK (length(oa_event_id) <= 120),
    oa_line_no INTEGER CHECK (oa_line_no IS NULL OR oa_line_no >= 1),
    supplier_name TEXT NOT NULL CHECK (length(trim(supplier_name)) BETWEEN 1 AND 160),
    supplier_code TEXT NOT NULL DEFAULT '' CHECK (length(supplier_code) <= 80),
    payee_account TEXT NOT NULL DEFAULT '' CHECK (length(payee_account) <= 120),
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    payment_date TEXT NOT NULL CHECK (length(payment_date) = 10 AND payment_date GLOB '20[0-9][0-9]-[0-1][0-9]-[0-3][0-9]'),
    invoice_status TEXT NOT NULL DEFAULT 'none' CHECK (invoice_status IN (
        'none','pending','received','verified','exception'
    )),
    invoice_no TEXT NOT NULL DEFAULT '' CHECK (length(invoice_no) <= 80),
    invoice_amount_cents INTEGER NOT NULL DEFAULT 0 CHECK (invoice_amount_cents >= 0),
    budget_code TEXT NOT NULL DEFAULT '' CHECK (length(budget_code) <= 80),
    budget_amount_cents INTEGER NOT NULL DEFAULT 0 CHECK (budget_amount_cents >= 0),
    account_code TEXT NOT NULL DEFAULT '' CHECK (length(account_code) <= 40),
    counter_account_code TEXT NOT NULL DEFAULT '' CHECK (length(counter_account_code) <= 40),
    auxiliary_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'imported' CHECK (status IN (
        'imported','exception','document_created','payment_created','closed'
    )),
    exception_reason TEXT NOT NULL DEFAULT '' CHECK (length(exception_reason) <= 1000),
    dedupe_key TEXT NOT NULL CHECK (length(dedupe_key) = 64),
    duplicate_of TEXT REFERENCES payment_ledger_entries(id),
    document_id TEXT REFERENCES accounting_documents(id),
    payment_order_id TEXT REFERENCES payment_orders(id),
    source_url TEXT NOT NULL DEFAULT '' CHECK (length(source_url) <= 500),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    updated_by TEXT REFERENCES users(id),
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_payment_ledger_scope
    ON payment_ledger_entries (book_id, period, supplier_name);
CREATE INDEX IF NOT EXISTS idx_payment_ledger_dedupe
    ON payment_ledger_entries (book_id, dedupe_key);
CREATE INDEX IF NOT EXISTS idx_payment_ledger_status
    ON payment_ledger_entries (book_id, status);

CREATE TRIGGER payment_ledger_entries_insert_guard
BEFORE INSERT ON payment_ledger_entries
WHEN EXISTS (
    SELECT 1 FROM payment_ledger_entries e
    WHERE e.id = NEW.id
)
    OR (NEW.document_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM accounting_documents d
        WHERE d.id = NEW.document_id
          AND d.firm_id = NEW.firm_id
          AND d.company_id = NEW.company_id
          AND d.book_id = NEW.book_id
          AND d.document_type = 'payment_ledger'
    ))
    OR (NEW.duplicate_of IS NOT NULL AND NEW.duplicate_of = NEW.id)
BEGIN
    SELECT RAISE(ABORT, 'payment ledger entry must stay within its book');
END;

CREATE TRIGGER payment_ledger_entries_update_guard
BEFORE UPDATE ON payment_ledger_entries
WHEN NEW.id <> OLD.id
    OR NEW.firm_id <> OLD.firm_id
    OR NEW.company_id <> OLD.company_id
    OR NEW.book_id <> OLD.book_id
    OR NEW.period <> OLD.period
    OR NEW.source_type <> OLD.source_type
    OR NEW.source_ref <> OLD.source_ref
    OR NEW.created_by <> OLD.created_by
    OR NEW.created_at <> OLD.created_at
    OR NEW.version <= OLD.version
    OR OLD.status = 'closed'
    OR (OLD.document_id IS NOT NULL AND (
        NEW.document_id IS NOT OLD.document_id
        OR NEW.amount_cents <> OLD.amount_cents
        OR NEW.supplier_name <> OLD.supplier_name
        OR NEW.supplier_code <> OLD.supplier_code
        OR NEW.payment_date <> OLD.payment_date
        OR NEW.account_code <> OLD.account_code
        OR NEW.counter_account_code <> OLD.counter_account_code
        OR NEW.dedupe_key <> OLD.dedupe_key
    ))
    OR (NEW.status <> OLD.status AND NOT (
        (OLD.status = 'imported' AND NEW.status IN ('exception','document_created','closed'))
        OR (OLD.status = 'exception' AND NEW.status IN ('imported','document_created','closed'))
        OR (OLD.status = 'document_created' AND NEW.status IN ('payment_created','closed'))
        OR (OLD.status = 'payment_created' AND NEW.status = 'closed')
    ))
BEGIN
    SELECT RAISE(ABORT, 'payment ledger entry is guarded or invalid status transition');
END;

CREATE TRIGGER payment_ledger_entries_no_delete
BEFORE DELETE ON payment_ledger_entries
BEGIN
    SELECT RAISE(ABORT, 'payment ledger entry cannot be deleted');
END;

-- B3: accrual dictionaries, versioned mapping templates and accrual plans.
CREATE TABLE IF NOT EXISTS accrual_dictionaries (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    code TEXT NOT NULL CHECK (length(trim(code)) BETWEEN 1 AND 40),
    name TEXT NOT NULL CHECK (length(trim(name)) BETWEEN 1 AND 120),
    category TEXT NOT NULL CHECK (category IN ('lease','insurance','repair','charging','other')),
    description TEXT NOT NULL DEFAULT '' CHECK (length(description) <= 1000),
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','active','retired')),
    current_version INTEGER NOT NULL DEFAULT 1 CHECK (current_version >= 1),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    updated_by TEXT REFERENCES users(id),
    updated_at TEXT NOT NULL,
    UNIQUE (book_id, code)
);

CREATE TRIGGER accrual_dictionaries_update_guard
BEFORE UPDATE ON accrual_dictionaries
WHEN NEW.id <> OLD.id
    OR NEW.firm_id <> OLD.firm_id
    OR NEW.company_id <> OLD.company_id
    OR NEW.book_id <> OLD.book_id
    OR NEW.code <> OLD.code
    OR NEW.created_by <> OLD.created_by
    OR NEW.created_at <> OLD.created_at
    OR NEW.current_version < OLD.current_version
    OR OLD.status = 'retired'
    OR (NEW.status <> OLD.status AND NOT (
        (OLD.status = 'draft' AND NEW.status = 'active')
        OR (OLD.status = 'active' AND NEW.status = 'retired')
    ))
BEGIN
    SELECT RAISE(ABORT, 'accrual dictionary identity or status is protected');
END;

CREATE TRIGGER accrual_dictionaries_no_delete
BEFORE DELETE ON accrual_dictionaries
BEGIN
    SELECT RAISE(ABORT, 'accrual dictionary cannot be deleted');
END;

CREATE TABLE IF NOT EXISTS accrual_dictionary_versions (
    id TEXT PRIMARY KEY,
    dictionary_id TEXT NOT NULL REFERENCES accrual_dictionaries(id),
    version INTEGER NOT NULL CHECK (version >= 1),
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    method TEXT NOT NULL CHECK (method IN ('straight_line','prepaid','accrued','deferred')),
    total_amount_cents INTEGER NOT NULL CHECK (total_amount_cents > 0),
    period_count INTEGER NOT NULL CHECK (period_count >= 1),
    effective_from TEXT NOT NULL CHECK (length(effective_from) = 7 AND effective_from GLOB '20[0-9][0-9]-[0-1][0-9]'),
    effective_to TEXT NOT NULL CHECK (length(effective_to) = 7 AND effective_to GLOB '20[0-9][0-9]-[0-1][0-9]'),
    debit_account_code TEXT NOT NULL CHECK (length(debit_account_code) BETWEEN 1 AND 40),
    credit_account_code TEXT NOT NULL CHECK (length(credit_account_code) BETWEEN 1 AND 40),
    auxiliary_json TEXT NOT NULL DEFAULT '{}' CHECK (length(auxiliary_json) <= 4000),
    mapping_template_code TEXT NOT NULL DEFAULT '' CHECK (length(mapping_template_code) <= 40),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 1000),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    CHECK (total_amount_cents >= period_count),
    UNIQUE (dictionary_id, version)
);

CREATE TRIGGER accrual_dictionary_versions_insert_guard
BEFORE INSERT ON accrual_dictionary_versions
WHEN NOT EXISTS (
    SELECT 1 FROM accrual_dictionaries d
    WHERE d.id = NEW.dictionary_id
      AND d.firm_id = NEW.firm_id
      AND d.company_id = NEW.company_id
      AND d.book_id = NEW.book_id
      AND d.status IN ('draft','active')
)
BEGIN
    SELECT RAISE(ABORT, 'accrual dictionary version must belong to a non-retired dictionary');
END;

CREATE TRIGGER accrual_dictionary_versions_no_update
BEFORE UPDATE ON accrual_dictionary_versions
BEGIN
    SELECT RAISE(ABORT, 'accrual dictionary versions are immutable');
END;

CREATE TRIGGER accrual_dictionary_versions_no_delete
BEFORE DELETE ON accrual_dictionary_versions
BEGIN
    SELECT RAISE(ABORT, 'accrual dictionary versions are immutable');
END;

CREATE TABLE IF NOT EXISTS accrual_mapping_templates (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    code TEXT NOT NULL CHECK (length(trim(code)) BETWEEN 1 AND 40),
    name TEXT NOT NULL CHECK (length(trim(name)) BETWEEN 1 AND 120),
    source_kind TEXT NOT NULL CHECK (source_kind IN ('lease','insurance','repair','charging','other')),
    description TEXT NOT NULL DEFAULT '' CHECK (length(description) <= 1000),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','retired')),
    current_version INTEGER NOT NULL DEFAULT 1 CHECK (current_version >= 1),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    updated_by TEXT REFERENCES users(id),
    updated_at TEXT NOT NULL,
    UNIQUE (book_id, code)
);

CREATE TRIGGER accrual_mapping_templates_update_guard
BEFORE UPDATE ON accrual_mapping_templates
WHEN NEW.id <> OLD.id
    OR NEW.firm_id <> OLD.firm_id
    OR NEW.company_id <> OLD.company_id
    OR NEW.book_id <> OLD.book_id
    OR NEW.code <> OLD.code
    OR NEW.created_by <> OLD.created_by
    OR NEW.created_at <> OLD.created_at
    OR NEW.current_version < OLD.current_version
    OR OLD.status = 'retired'
    OR (NEW.status <> OLD.status AND NOT (
        OLD.status = 'active' AND NEW.status = 'retired'
    ))
BEGIN
    SELECT RAISE(ABORT, 'accrual mapping template identity or status is protected');
END;

CREATE TRIGGER accrual_mapping_templates_no_delete
BEFORE DELETE ON accrual_mapping_templates
BEGIN
    SELECT RAISE(ABORT, 'accrual mapping template cannot be deleted');
END;

CREATE TABLE IF NOT EXISTS accrual_mapping_template_versions (
    id TEXT PRIMARY KEY,
    template_id TEXT NOT NULL REFERENCES accrual_mapping_templates(id),
    version INTEGER NOT NULL CHECK (version >= 1),
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    debit_account_code TEXT NOT NULL CHECK (length(debit_account_code) BETWEEN 1 AND 40),
    credit_account_code TEXT NOT NULL CHECK (length(credit_account_code) BETWEEN 1 AND 40),
    auxiliary_json TEXT NOT NULL DEFAULT '{}' CHECK (length(auxiliary_json) <= 4000),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 1000),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    UNIQUE (template_id, version)
);

CREATE TRIGGER accrual_mapping_template_versions_no_update
BEFORE UPDATE ON accrual_mapping_template_versions
BEGIN
    SELECT RAISE(ABORT, 'accrual mapping template versions are immutable');
END;

CREATE TRIGGER accrual_mapping_template_versions_no_delete
BEFORE DELETE ON accrual_mapping_template_versions
BEGIN
    SELECT RAISE(ABORT, 'accrual mapping template versions are immutable');
END;

CREATE TABLE IF NOT EXISTS accrual_plans (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    dictionary_id TEXT NOT NULL REFERENCES accrual_dictionaries(id),
    dictionary_version INTEGER NOT NULL CHECK (dictionary_version >= 1),
    period TEXT NOT NULL CHECK (length(period) = 7 AND period GLOB '20[0-9][0-9]-[0-1][0-9]'),
    seq INTEGER NOT NULL CHECK (seq >= 1),
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    status TEXT NOT NULL DEFAULT 'planned' CHECK (status IN ('planned','document_created')),
    source_kind TEXT NOT NULL DEFAULT 'dictionary' CHECK (source_kind IN (
        'dictionary','lease','asset','repair'
    )),
    source_ref TEXT NOT NULL DEFAULT '' CHECK (length(source_ref) <= 120),
    document_id TEXT REFERENCES accounting_documents(id),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    updated_by TEXT REFERENCES users(id),
    updated_at TEXT NOT NULL,
    UNIQUE (dictionary_id, dictionary_version, period)
);
CREATE INDEX IF NOT EXISTS idx_accrual_plans_scope
    ON accrual_plans (book_id, period, status);

CREATE TRIGGER accrual_plans_insert_guard
BEFORE INSERT ON accrual_plans
WHEN NOT EXISTS (
    SELECT 1 FROM accrual_dictionary_versions v
    WHERE v.dictionary_id = NEW.dictionary_id
      AND v.version = NEW.dictionary_version
      AND v.firm_id = NEW.firm_id
      AND v.company_id = NEW.company_id
      AND v.book_id = NEW.book_id
      AND NEW.period BETWEEN v.effective_from AND v.effective_to
)
BEGIN
    SELECT RAISE(ABORT, 'accrual plan must match a dictionary version effective period');
END;

CREATE TRIGGER accrual_plans_update_guard
BEFORE UPDATE ON accrual_plans
WHEN NEW.id <> OLD.id
    OR NEW.firm_id <> OLD.firm_id
    OR NEW.company_id <> OLD.company_id
    OR NEW.book_id <> OLD.book_id
    OR NEW.dictionary_id <> OLD.dictionary_id
    OR NEW.dictionary_version <> OLD.dictionary_version
    OR NEW.period <> OLD.period
    OR NEW.seq <> OLD.seq
    OR NEW.amount_cents <> OLD.amount_cents
    OR NEW.source_kind <> OLD.source_kind
    OR NEW.source_ref <> OLD.source_ref
    OR NEW.created_by <> OLD.created_by
    OR NEW.created_at <> OLD.created_at
    OR OLD.status = 'document_created'
    OR (OLD.status = 'planned' AND NEW.status <> 'document_created')
    OR (NEW.status = 'document_created' AND NEW.document_id IS NULL)
    OR (NEW.document_id IS NOT NULL AND NEW.document_id IS NOT OLD.document_id
        AND OLD.document_id IS NOT NULL)
BEGIN
    SELECT RAISE(ABORT, 'accrual plan is guarded');
END;

CREATE TRIGGER accrual_plans_no_delete
BEFORE DELETE ON accrual_plans
BEGIN
    SELECT RAISE(ABORT, 'accrual plan cannot be deleted');
END;
