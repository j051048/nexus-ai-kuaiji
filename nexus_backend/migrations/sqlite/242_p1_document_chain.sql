-- compatibility: incremental
-- SQLite mirror of PG 336: P1 document chain skeleton.
CREATE TABLE IF NOT EXISTS accounting_documents (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    document_type TEXT NOT NULL CHECK (document_type IN (
        'income_confirmation','receipt_settlement','accrual_amortization'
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

CREATE INDEX IF NOT EXISTS idx_accounting_documents_book
    ON accounting_documents (book_id, created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_accounting_documents_scope
    ON accounting_documents (firm_id, company_id, period, status);
CREATE INDEX IF NOT EXISTS idx_accounting_documents_status
    ON accounting_documents (book_id, status, document_date);

CREATE TABLE IF NOT EXISTS accounting_document_lines (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    document_id TEXT NOT NULL REFERENCES accounting_documents(id),
    line_no INTEGER NOT NULL CHECK (line_no BETWEEN 1 AND 200),
    summary TEXT NOT NULL CHECK (length(trim(summary)) BETWEEN 1 AND 200),
    account_code TEXT NOT NULL DEFAULT '' CHECK (length(account_code) <= 40),
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    payload_json TEXT NOT NULL DEFAULT '{}' CHECK (length(payload_json) <= 4096),
    UNIQUE (document_id, line_no),
    UNIQUE (id, firm_id, company_id)
);

CREATE INDEX IF NOT EXISTS idx_accounting_document_lines_document
    ON accounting_document_lines (document_id, line_no);

CREATE TABLE IF NOT EXISTS accounting_document_events (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    document_id TEXT NOT NULL REFERENCES accounting_documents(id),
    sequence INTEGER NOT NULL CHECK (sequence >= 1),
    action TEXT NOT NULL CHECK (action IN (
        'created','updated','submitted','approved','rejected','cancelled','reversed'
    )),
    from_status TEXT CHECK (from_status IS NULL OR from_status IN (
        'draft','submitted','approved','rejected','cancelled','reversed'
    )),
    to_status TEXT NOT NULL CHECK (to_status IN (
        'draft','submitted','approved','rejected','cancelled','reversed'
    )),
    actor_id TEXT NOT NULL REFERENCES users(id),
    actor_firm_id TEXT NOT NULL REFERENCES firms(id),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 1000),
    created_at TEXT NOT NULL,
    CHECK ((action = 'created' AND from_status IS NULL)
        OR (action <> 'created' AND from_status IS NOT NULL)),
    UNIQUE (document_id, sequence)
);

CREATE INDEX IF NOT EXISTS idx_accounting_document_events_document
    ON accounting_document_events (document_id, sequence);

CREATE TABLE IF NOT EXISTS document_number_sequences (
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    period TEXT NOT NULL CHECK (length(period) = 7),
    last_number INTEGER NOT NULL CHECK (last_number >= 1),
    PRIMARY KEY (firm_id, company_id, period)
);

CREATE TRIGGER IF NOT EXISTS accounting_documents_no_delete
BEFORE DELETE ON accounting_documents
BEGIN
    SELECT RAISE(ABORT, 'accounting document cannot be deleted');
END;

CREATE TRIGGER IF NOT EXISTS accounting_documents_identity_guard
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

CREATE TRIGGER IF NOT EXISTS accounting_documents_state_guard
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

CREATE TRIGGER IF NOT EXISTS accounting_document_events_no_update
BEFORE UPDATE ON accounting_document_events
BEGIN
    SELECT RAISE(ABORT, 'accounting document events are append-only');
END;

CREATE TRIGGER IF NOT EXISTS accounting_document_events_no_delete
BEFORE DELETE ON accounting_document_events
BEGIN
    SELECT RAISE(ABORT, 'accounting document events are append-only');
END;
