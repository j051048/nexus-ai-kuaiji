-- compatibility: incremental
-- P2 B1/B2/B3: widen document types (arrears settlement / payment ledger) and
-- add ledger tables for arrears profiles, payment ledger entries, accrual
-- dictionaries, versioned mapping templates and accrual plans.
SET LOCAL search_path=accounting,pg_catalog;

ALTER TABLE accounting.accounting_documents
    DROP CONSTRAINT IF EXISTS accounting_documents_document_type_check;
ALTER TABLE accounting.accounting_documents
    ADD CONSTRAINT accounting_documents_document_type_check CHECK (document_type IN (
        'income_confirmation','receipt_settlement','accrual_amortization',
        'arrears_settlement','payment_ledger'
    ));

CREATE TABLE IF NOT EXISTS accounting.ledger_audit_events (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    entity_type TEXT NOT NULL CHECK (entity_type IN (
        'arrears_profile','payment_ledger_entry','accrual_dictionary',
        'accrual_dictionary_version','accrual_mapping_template',
        'accrual_mapping_template_version','accrual_plan'
    )),
    entity_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK (length(btrim(action)) BETWEEN 1 AND 80),
    actor_id TEXT NOT NULL REFERENCES accounting.users(id),
    details_json TEXT NOT NULL DEFAULT '{}' CHECK (length(details_json) <= 8000),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ledger_audit_events_entity
    ON accounting.ledger_audit_events (entity_type, entity_id, created_at);
CREATE INDEX IF NOT EXISTS idx_ledger_audit_events_scope
    ON accounting.ledger_audit_events (book_id, created_at);

CREATE TABLE IF NOT EXISTS accounting.arrears_settlement_profiles (
    document_id TEXT PRIMARY KEY REFERENCES accounting.accounting_documents(id),
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    as_of_date TEXT NOT NULL CHECK (
        as_of_date ~ '^20[0-9]{2}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$'
    ),
    customer_external_id TEXT NOT NULL DEFAULT '' CHECK (length(customer_external_id) <= 120),
    customer_name TEXT NOT NULL CHECK (length(btrim(customer_name)) BETWEEN 1 AND 120),
    contract_ref TEXT NOT NULL DEFAULT '' CHECK (length(contract_ref) <= 120),
    source_kind TEXT NOT NULL DEFAULT 'subledger' CHECK (source_kind IN ('subledger','fee','mixed')),
    fee_receivable_ids_json TEXT NOT NULL DEFAULT '[]',
    subledger_item_ids_json TEXT NOT NULL DEFAULT '[]',
    aging_snapshot_json TEXT NOT NULL,
    collection_records_json TEXT NOT NULL DEFAULT '[]',
    bucket_current_cents BIGINT NOT NULL DEFAULT 0 CHECK (bucket_current_cents >= 0),
    bucket_1_30_cents BIGINT NOT NULL DEFAULT 0 CHECK (bucket_1_30_cents >= 0),
    bucket_31_60_cents BIGINT NOT NULL DEFAULT 0 CHECK (bucket_31_60_cents >= 0),
    bucket_61_90_cents BIGINT NOT NULL DEFAULT 0 CHECK (bucket_61_90_cents >= 0),
    bucket_over_90_cents BIGINT NOT NULL DEFAULT 0 CHECK (bucket_over_90_cents >= 0),
    total_outstanding_cents BIGINT NOT NULL CHECK (total_outstanding_cents > 0),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    updated_by TEXT REFERENCES accounting.users(id),
    updated_at TEXT NOT NULL,
    UNIQUE (document_id, book_id)
);
CREATE INDEX IF NOT EXISTS idx_arrears_profiles_scope
    ON accounting.arrears_settlement_profiles (book_id, customer_external_id, contract_ref);

CREATE TABLE IF NOT EXISTS accounting.payment_ledger_entries (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    period TEXT NOT NULL CHECK (period ~ '^20[0-9]{2}-(0[1-9]|1[0-2])$'),
    source_type TEXT NOT NULL CHECK (source_type IN ('oa_paid_list','payment_request','manual')),
    source_ref TEXT NOT NULL CHECK (length(btrim(source_ref)) BETWEEN 1 AND 160),
    oa_snapshot_id TEXT REFERENCES accounting.oa_approval_snapshots(id),
    oa_event_id TEXT NOT NULL DEFAULT '' CHECK (length(oa_event_id) <= 120),
    oa_line_no INTEGER CHECK (oa_line_no IS NULL OR oa_line_no >= 1),
    supplier_name TEXT NOT NULL CHECK (length(btrim(supplier_name)) BETWEEN 1 AND 160),
    supplier_code TEXT NOT NULL DEFAULT '' CHECK (length(supplier_code) <= 80),
    payee_account TEXT NOT NULL DEFAULT '' CHECK (length(payee_account) <= 120),
    amount_cents BIGINT NOT NULL CHECK (amount_cents > 0),
    payment_date TEXT NOT NULL CHECK (
        payment_date ~ '^20[0-9]{2}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$'
    ),
    invoice_status TEXT NOT NULL DEFAULT 'none' CHECK (invoice_status IN (
        'none','pending','received','verified','exception'
    )),
    invoice_no TEXT NOT NULL DEFAULT '' CHECK (length(invoice_no) <= 80),
    invoice_amount_cents BIGINT NOT NULL DEFAULT 0 CHECK (invoice_amount_cents >= 0),
    budget_code TEXT NOT NULL DEFAULT '' CHECK (length(budget_code) <= 80),
    budget_amount_cents BIGINT NOT NULL DEFAULT 0 CHECK (budget_amount_cents >= 0),
    account_code TEXT NOT NULL DEFAULT '' CHECK (length(account_code) <= 40),
    counter_account_code TEXT NOT NULL DEFAULT '' CHECK (length(counter_account_code) <= 40),
    auxiliary_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'imported' CHECK (status IN (
        'imported','exception','document_created','payment_created','closed'
    )),
    exception_reason TEXT NOT NULL DEFAULT '' CHECK (length(exception_reason) <= 1000),
    dedupe_key TEXT NOT NULL CHECK (length(dedupe_key) = 64),
    duplicate_of TEXT REFERENCES accounting.payment_ledger_entries(id),
    document_id TEXT REFERENCES accounting.accounting_documents(id),
    payment_order_id TEXT REFERENCES accounting.payment_orders(id),
    source_url TEXT NOT NULL DEFAULT '' CHECK (length(source_url) <= 500),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    updated_by TEXT REFERENCES accounting.users(id),
    updated_at TEXT NOT NULL,
    CHECK (duplicate_of IS NULL OR duplicate_of <> id)
);
CREATE INDEX IF NOT EXISTS idx_payment_ledger_scope
    ON accounting.payment_ledger_entries (book_id, period, supplier_name);
CREATE INDEX IF NOT EXISTS idx_payment_ledger_dedupe
    ON accounting.payment_ledger_entries (book_id, dedupe_key);
CREATE INDEX IF NOT EXISTS idx_payment_ledger_status
    ON accounting.payment_ledger_entries (book_id, status);

CREATE TABLE IF NOT EXISTS accounting.accrual_dictionaries (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    code TEXT NOT NULL CHECK (length(btrim(code)) BETWEEN 1 AND 40),
    name TEXT NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 120),
    category TEXT NOT NULL CHECK (category IN ('lease','insurance','repair','charging','other')),
    description TEXT NOT NULL DEFAULT '' CHECK (length(description) <= 1000),
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','active','retired')),
    current_version INTEGER NOT NULL DEFAULT 1 CHECK (current_version >= 1),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    updated_by TEXT REFERENCES accounting.users(id),
    updated_at TEXT NOT NULL,
    UNIQUE (book_id, code)
);

CREATE TABLE IF NOT EXISTS accounting.accrual_dictionary_versions (
    id TEXT PRIMARY KEY,
    dictionary_id TEXT NOT NULL REFERENCES accounting.accrual_dictionaries(id),
    version INTEGER NOT NULL CHECK (version >= 1),
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    method TEXT NOT NULL CHECK (method IN ('straight_line','prepaid','accrued','deferred')),
    total_amount_cents BIGINT NOT NULL CHECK (total_amount_cents > 0),
    period_count INTEGER NOT NULL CHECK (period_count >= 1),
    effective_from TEXT NOT NULL CHECK (effective_from ~ '^20[0-9]{2}-(0[1-9]|1[0-2])$'),
    effective_to TEXT NOT NULL CHECK (effective_to ~ '^20[0-9]{2}-(0[1-9]|1[0-2])$'),
    debit_account_code TEXT NOT NULL CHECK (length(debit_account_code) BETWEEN 1 AND 40),
    credit_account_code TEXT NOT NULL CHECK (length(credit_account_code) BETWEEN 1 AND 40),
    auxiliary_json TEXT NOT NULL DEFAULT '{}' CHECK (length(auxiliary_json) <= 4000),
    mapping_template_code TEXT NOT NULL DEFAULT '' CHECK (length(mapping_template_code) <= 40),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 1000),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    CHECK (total_amount_cents >= period_count),
    UNIQUE (dictionary_id, version)
);

CREATE TABLE IF NOT EXISTS accounting.accrual_mapping_templates (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    code TEXT NOT NULL CHECK (length(btrim(code)) BETWEEN 1 AND 40),
    name TEXT NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 120),
    source_kind TEXT NOT NULL CHECK (source_kind IN ('lease','insurance','repair','charging','other')),
    description TEXT NOT NULL DEFAULT '' CHECK (length(description) <= 1000),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','retired')),
    current_version INTEGER NOT NULL DEFAULT 1 CHECK (current_version >= 1),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    updated_by TEXT REFERENCES accounting.users(id),
    updated_at TEXT NOT NULL,
    UNIQUE (book_id, code)
);

CREATE TABLE IF NOT EXISTS accounting.accrual_mapping_template_versions (
    id TEXT PRIMARY KEY,
    template_id TEXT NOT NULL REFERENCES accounting.accrual_mapping_templates(id),
    version INTEGER NOT NULL CHECK (version >= 1),
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    debit_account_code TEXT NOT NULL CHECK (length(debit_account_code) BETWEEN 1 AND 40),
    credit_account_code TEXT NOT NULL CHECK (length(credit_account_code) BETWEEN 1 AND 40),
    auxiliary_json TEXT NOT NULL DEFAULT '{}' CHECK (length(auxiliary_json) <= 4000),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 1000),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    UNIQUE (template_id, version)
);

CREATE TABLE IF NOT EXISTS accounting.accrual_plans (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    dictionary_id TEXT NOT NULL REFERENCES accounting.accrual_dictionaries(id),
    dictionary_version INTEGER NOT NULL CHECK (dictionary_version >= 1),
    period TEXT NOT NULL CHECK (period ~ '^20[0-9]{2}-(0[1-9]|1[0-2])$'),
    seq INTEGER NOT NULL CHECK (seq >= 1),
    amount_cents BIGINT NOT NULL CHECK (amount_cents > 0),
    status TEXT NOT NULL DEFAULT 'planned' CHECK (status IN ('planned','document_created')),
    source_kind TEXT NOT NULL DEFAULT 'dictionary' CHECK (source_kind IN ('dictionary','lease','asset','repair')),
    source_ref TEXT NOT NULL DEFAULT '' CHECK (length(source_ref) <= 120),
    document_id TEXT REFERENCES accounting.accounting_documents(id),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    updated_by TEXT REFERENCES accounting.users(id),
    updated_at TEXT NOT NULL,
    UNIQUE (dictionary_id, dictionary_version, period)
);
CREATE INDEX IF NOT EXISTS idx_accrual_plans_scope
    ON accounting.accrual_plans (book_id, period, status);

-- RLS -----------------------------------------------------------------------
ALTER TABLE accounting.ledger_audit_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.ledger_audit_events FORCE ROW LEVEL SECURITY;
ALTER TABLE accounting.arrears_settlement_profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.arrears_settlement_profiles FORCE ROW LEVEL SECURITY;
ALTER TABLE accounting.payment_ledger_entries ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.payment_ledger_entries FORCE ROW LEVEL SECURITY;
ALTER TABLE accounting.accrual_dictionaries ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.accrual_dictionaries FORCE ROW LEVEL SECURITY;
ALTER TABLE accounting.accrual_dictionary_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.accrual_dictionary_versions FORCE ROW LEVEL SECURITY;
ALTER TABLE accounting.accrual_mapping_templates ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.accrual_mapping_templates FORCE ROW LEVEL SECURITY;
ALTER TABLE accounting.accrual_mapping_template_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.accrual_mapping_template_versions FORCE ROW LEVEL SECURITY;
ALTER TABLE accounting.accrual_plans ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.accrual_plans FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS ledger_audit_events_tenant ON accounting.ledger_audit_events;
CREATE POLICY ledger_audit_events_tenant ON accounting.ledger_audit_events
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id, true));

DROP POLICY IF EXISTS arrears_settlement_profiles_tenant ON accounting.arrears_settlement_profiles;
CREATE POLICY arrears_settlement_profiles_tenant ON accounting.arrears_settlement_profiles
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id, true));

DROP POLICY IF EXISTS payment_ledger_entries_tenant ON accounting.payment_ledger_entries;
CREATE POLICY payment_ledger_entries_tenant ON accounting.payment_ledger_entries
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id, true));

DROP POLICY IF EXISTS accrual_dictionaries_tenant ON accounting.accrual_dictionaries;
CREATE POLICY accrual_dictionaries_tenant ON accounting.accrual_dictionaries
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id, true));

DROP POLICY IF EXISTS accrual_dictionary_versions_tenant ON accounting.accrual_dictionary_versions;
CREATE POLICY accrual_dictionary_versions_tenant ON accounting.accrual_dictionary_versions
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id, true));

DROP POLICY IF EXISTS accrual_mapping_templates_tenant ON accounting.accrual_mapping_templates;
CREATE POLICY accrual_mapping_templates_tenant ON accounting.accrual_mapping_templates
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id, true));

DROP POLICY IF EXISTS accrual_mapping_template_versions_tenant
    ON accounting.accrual_mapping_template_versions;
CREATE POLICY accrual_mapping_template_versions_tenant
    ON accounting.accrual_mapping_template_versions
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id, true));

DROP POLICY IF EXISTS accrual_plans_tenant ON accounting.accrual_plans;
CREATE POLICY accrual_plans_tenant ON accounting.accrual_plans
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id, true));

REVOKE ALL ON accounting.ledger_audit_events
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
REVOKE ALL ON accounting.arrears_settlement_profiles
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
REVOKE ALL ON accounting.payment_ledger_entries
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
REVOKE ALL ON accounting.accrual_dictionaries
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
REVOKE ALL ON accounting.accrual_dictionary_versions
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
REVOKE ALL ON accounting.accrual_mapping_templates
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
REVOKE ALL ON accounting.accrual_mapping_template_versions
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
REVOKE ALL ON accounting.accrual_plans
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;

GRANT SELECT, INSERT ON accounting.ledger_audit_events TO accounting_app;
GRANT SELECT, INSERT, UPDATE ON accounting.arrears_settlement_profiles TO accounting_app;
GRANT SELECT, INSERT, UPDATE ON accounting.payment_ledger_entries TO accounting_app;
GRANT SELECT, INSERT, UPDATE ON accounting.accrual_dictionaries TO accounting_app;
GRANT SELECT, INSERT ON accounting.accrual_dictionary_versions TO accounting_app;
GRANT SELECT, INSERT, UPDATE ON accounting.accrual_mapping_templates TO accounting_app;
GRANT SELECT, INSERT ON accounting.accrual_mapping_template_versions TO accounting_app;
GRANT SELECT, INSERT, UPDATE ON accounting.accrual_plans TO accounting_app;

-- Guard functions ------------------------------------------------------------
CREATE OR REPLACE FUNCTION accounting.ledger_immutable_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    RAISE EXCEPTION '% is immutable', TG_TABLE_NAME USING ERRCODE='55000';
END;
$$;

CREATE OR REPLACE FUNCTION accounting.arrears_settlement_profiles_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
DECLARE
    parent_status TEXT;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'arrears profile cannot be deleted' USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'UPDATE' AND (
        NEW.document_id <> OLD.document_id
        OR NEW.firm_id <> OLD.firm_id
        OR NEW.company_id <> OLD.company_id
        OR NEW.book_id <> OLD.book_id
        OR NEW.created_by <> OLD.created_by
        OR NEW.created_at <> OLD.created_at
    ) THEN
        RAISE EXCEPTION 'arrears profile identity is frozen' USING ERRCODE='55000';
    END IF;
    SELECT d.status INTO parent_status
      FROM accounting.accounting_documents d
     WHERE d.id = COALESCE(NEW.document_id, OLD.document_id);
    IF parent_status IS NULL OR parent_status <> 'draft' THEN
        RAISE EXCEPTION 'arrears profile may only be written while its document is draft'
            USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'INSERT' AND NOT EXISTS (
        SELECT 1 FROM accounting.accounting_documents d
         WHERE d.id = NEW.document_id
           AND d.firm_id = NEW.firm_id
           AND d.company_id = NEW.company_id
           AND d.book_id = NEW.book_id
           AND d.document_type = 'arrears_settlement'
           AND d.status = 'draft'
    ) THEN
        RAISE EXCEPTION 'arrears profile must belong to a draft arrears settlement document'
            USING ERRCODE='55000';
    END IF;
    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END;
$$;

CREATE OR REPLACE FUNCTION accounting.payment_ledger_entries_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'payment ledger entry cannot be deleted' USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.document_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM accounting.accounting_documents d
             WHERE d.id = NEW.document_id
               AND d.firm_id = NEW.firm_id
               AND d.company_id = NEW.company_id
               AND d.book_id = NEW.book_id
               AND d.document_type = 'payment_ledger'
        ) THEN
            RAISE EXCEPTION 'payment ledger entry document must stay within its book'
                USING ERRCODE='55000';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id <> OLD.id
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
    THEN
        RAISE EXCEPTION 'payment ledger entry identity is frozen or closed' USING ERRCODE='55000';
    END IF;
    IF OLD.document_id IS NOT NULL AND (
        NEW.document_id IS DISTINCT FROM OLD.document_id
        OR NEW.amount_cents <> OLD.amount_cents
        OR NEW.supplier_name <> OLD.supplier_name
        OR NEW.supplier_code <> OLD.supplier_code
        OR NEW.payment_date <> OLD.payment_date
        OR NEW.account_code <> OLD.account_code
        OR NEW.counter_account_code <> OLD.counter_account_code
        OR NEW.dedupe_key <> OLD.dedupe_key
    ) THEN
        RAISE EXCEPTION 'payment ledger entry is frozen after document creation'
            USING ERRCODE='55000';
    END IF;
    IF NEW.status <> OLD.status AND NOT (
        (OLD.status = 'imported' AND NEW.status IN ('exception','document_created','closed'))
        OR (OLD.status = 'exception' AND NEW.status IN ('imported','document_created','closed'))
        OR (OLD.status = 'document_created' AND NEW.status IN ('payment_created','closed'))
        OR (OLD.status = 'payment_created' AND NEW.status = 'closed')
    ) THEN
        RAISE EXCEPTION 'invalid payment ledger entry status transition: % -> %',
            OLD.status, NEW.status USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION accounting.accrual_dictionaries_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'accrual dictionary cannot be deleted' USING ERRCODE='55000';
    END IF;
    IF NEW.id <> OLD.id
        OR NEW.firm_id <> OLD.firm_id
        OR NEW.company_id <> OLD.company_id
        OR NEW.book_id <> OLD.book_id
        OR NEW.code <> OLD.code
        OR NEW.created_by <> OLD.created_by
        OR NEW.created_at <> OLD.created_at
        OR NEW.current_version < OLD.current_version
        OR OLD.status = 'retired'
    THEN
        RAISE EXCEPTION 'accrual dictionary identity or retired state is protected'
            USING ERRCODE='55000';
    END IF;
    IF NEW.status <> OLD.status AND NOT (
        (OLD.status = 'draft' AND NEW.status = 'active')
        OR (OLD.status = 'active' AND NEW.status = 'retired')
    ) THEN
        RAISE EXCEPTION 'invalid accrual dictionary status transition: % -> %',
            OLD.status, NEW.status USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION accounting.accrual_dictionary_versions_insert_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM accounting.accrual_dictionaries d
         WHERE d.id = NEW.dictionary_id
           AND d.firm_id = NEW.firm_id
           AND d.company_id = NEW.company_id
           AND d.book_id = NEW.book_id
           AND d.status IN ('draft','active')
    ) THEN
        RAISE EXCEPTION 'accrual dictionary version must belong to a non-retired dictionary'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION accounting.accrual_mapping_templates_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'accrual mapping template cannot be deleted' USING ERRCODE='55000';
    END IF;
    IF NEW.id <> OLD.id
        OR NEW.firm_id <> OLD.firm_id
        OR NEW.company_id <> OLD.company_id
        OR NEW.book_id <> OLD.book_id
        OR NEW.code <> OLD.code
        OR NEW.created_by <> OLD.created_by
        OR NEW.created_at <> OLD.created_at
        OR NEW.current_version < OLD.current_version
        OR OLD.status = 'retired'
    THEN
        RAISE EXCEPTION 'accrual mapping template identity or retired state is protected'
            USING ERRCODE='55000';
    END IF;
    IF NEW.status <> OLD.status AND NOT (
        OLD.status = 'active' AND NEW.status = 'retired'
    ) THEN
        RAISE EXCEPTION 'invalid accrual mapping template status transition: % -> %',
            OLD.status, NEW.status USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION accounting.accrual_plans_insert_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM accounting.accrual_dictionary_versions v
         WHERE v.dictionary_id = NEW.dictionary_id
           AND v.version = NEW.dictionary_version
           AND v.firm_id = NEW.firm_id
           AND v.company_id = NEW.company_id
           AND v.book_id = NEW.book_id
           AND NEW.period BETWEEN v.effective_from AND v.effective_to
    ) THEN
        RAISE EXCEPTION 'accrual plan must match a dictionary version effective period'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION accounting.accrual_plans_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'accrual plan cannot be deleted' USING ERRCODE='55000';
    END IF;
    IF NEW.id <> OLD.id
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
        OR (OLD.document_id IS NOT NULL AND NEW.document_id IS DISTINCT FROM OLD.document_id)
    THEN
        RAISE EXCEPTION 'accrual plan is guarded' USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;

REVOKE ALL ON FUNCTION accounting.ledger_immutable_guard()
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
REVOKE ALL ON FUNCTION accounting.arrears_settlement_profiles_guard()
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
REVOKE ALL ON FUNCTION accounting.payment_ledger_entries_guard()
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
REVOKE ALL ON FUNCTION accounting.accrual_dictionaries_guard()
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
REVOKE ALL ON FUNCTION accounting.accrual_dictionary_versions_insert_guard()
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
REVOKE ALL ON FUNCTION accounting.accrual_mapping_templates_guard()
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
REVOKE ALL ON FUNCTION accounting.accrual_plans_insert_guard()
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
REVOKE ALL ON FUNCTION accounting.accrual_plans_guard()
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;

-- Triggers -------------------------------------------------------------------
DROP TRIGGER IF EXISTS ledger_audit_events_no_change ON accounting.ledger_audit_events;
CREATE TRIGGER ledger_audit_events_no_change
    BEFORE UPDATE OR DELETE ON accounting.ledger_audit_events
    FOR EACH ROW EXECUTE FUNCTION accounting.ledger_immutable_guard();

DROP TRIGGER IF EXISTS accrual_dictionary_versions_no_change
    ON accounting.accrual_dictionary_versions;
CREATE TRIGGER accrual_dictionary_versions_no_change
    BEFORE UPDATE OR DELETE ON accounting.accrual_dictionary_versions
    FOR EACH ROW EXECUTE FUNCTION accounting.ledger_immutable_guard();

DROP TRIGGER IF EXISTS accrual_mapping_template_versions_no_change
    ON accounting.accrual_mapping_template_versions;
CREATE TRIGGER accrual_mapping_template_versions_no_change
    BEFORE UPDATE OR DELETE ON accounting.accrual_mapping_template_versions
    FOR EACH ROW EXECUTE FUNCTION accounting.ledger_immutable_guard();

DROP TRIGGER IF EXISTS arrears_settlement_profiles_guard_trg
    ON accounting.arrears_settlement_profiles;
CREATE TRIGGER arrears_settlement_profiles_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.arrears_settlement_profiles
    FOR EACH ROW EXECUTE FUNCTION accounting.arrears_settlement_profiles_guard();

DROP TRIGGER IF EXISTS payment_ledger_entries_guard_trg ON accounting.payment_ledger_entries;
CREATE TRIGGER payment_ledger_entries_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.payment_ledger_entries
    FOR EACH ROW EXECUTE FUNCTION accounting.payment_ledger_entries_guard();

DROP TRIGGER IF EXISTS accrual_dictionaries_guard_trg ON accounting.accrual_dictionaries;
CREATE TRIGGER accrual_dictionaries_guard_trg
    BEFORE UPDATE OR DELETE ON accounting.accrual_dictionaries
    FOR EACH ROW EXECUTE FUNCTION accounting.accrual_dictionaries_guard();

DROP TRIGGER IF EXISTS accrual_dictionary_versions_insert_guard_trg
    ON accounting.accrual_dictionary_versions;
CREATE TRIGGER accrual_dictionary_versions_insert_guard_trg
    BEFORE INSERT ON accounting.accrual_dictionary_versions
    FOR EACH ROW EXECUTE FUNCTION accounting.accrual_dictionary_versions_insert_guard();

DROP TRIGGER IF EXISTS accrual_mapping_templates_guard_trg ON accounting.accrual_mapping_templates;
CREATE TRIGGER accrual_mapping_templates_guard_trg
    BEFORE UPDATE OR DELETE ON accounting.accrual_mapping_templates
    FOR EACH ROW EXECUTE FUNCTION accounting.accrual_mapping_templates_guard();

DROP TRIGGER IF EXISTS accrual_plans_insert_guard_trg ON accounting.accrual_plans;
CREATE TRIGGER accrual_plans_insert_guard_trg
    BEFORE INSERT ON accounting.accrual_plans
    FOR EACH ROW EXECUTE FUNCTION accounting.accrual_plans_insert_guard();

DROP TRIGGER IF EXISTS accrual_plans_guard_trg ON accounting.accrual_plans;
CREATE TRIGGER accrual_plans_guard_trg
    BEFORE UPDATE OR DELETE ON accounting.accrual_plans
    FOR EACH ROW EXECUTE FUNCTION accounting.accrual_plans_guard();

DROP TRIGGER IF EXISTS ledger_audit_events_company_write ON accounting.ledger_audit_events;
CREATE TRIGGER ledger_audit_events_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.ledger_audit_events
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS arrears_settlement_profiles_company_write
    ON accounting.arrears_settlement_profiles;
CREATE TRIGGER arrears_settlement_profiles_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.arrears_settlement_profiles
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS payment_ledger_entries_company_write ON accounting.payment_ledger_entries;
CREATE TRIGGER payment_ledger_entries_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.payment_ledger_entries
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS accrual_dictionaries_company_write ON accounting.accrual_dictionaries;
CREATE TRIGGER accrual_dictionaries_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.accrual_dictionaries
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS accrual_dictionary_versions_company_write
    ON accounting.accrual_dictionary_versions;
CREATE TRIGGER accrual_dictionary_versions_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.accrual_dictionary_versions
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS accrual_mapping_templates_company_write
    ON accounting.accrual_mapping_templates;
CREATE TRIGGER accrual_mapping_templates_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.accrual_mapping_templates
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS accrual_mapping_template_versions_company_write
    ON accounting.accrual_mapping_template_versions;
CREATE TRIGGER accrual_mapping_template_versions_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.accrual_mapping_template_versions
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

DROP TRIGGER IF EXISTS accrual_plans_company_write ON accounting.accrual_plans;
CREATE TRIGGER accrual_plans_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.accrual_plans
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
