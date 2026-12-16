-- compatibility: incremental
-- P2 D2: T+ opening migration batches (accounts, opening balances, open items,
-- assets, contracts/leases) with immutable raw uploads, versioned normalized
-- snapshots, per-item verification differences, independent freeze receipts
-- (fingerprint + hash) and append-only events. Historical migrations are not
-- modified; nothing here touches current ledger balances or vouchers.
CREATE TABLE tplus_opening_batches (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    ledger_id TEXT NOT NULL REFERENCES ledgers(id),
    cutover_period TEXT NOT NULL CHECK (
        length(cutover_period) = 7
        AND substr(cutover_period, 5, 1) = '-'
        AND substr(cutover_period, 6, 1) BETWEEN '0' AND '1'
        AND substr(cutover_period, 7, 1) BETWEEN '0' AND '9'
    ),
    source_system_key TEXT NOT NULL CHECK (length(trim(source_system_key)) BETWEEN 1 AND 100),
    external_book_id TEXT NOT NULL CHECK (length(trim(external_book_id)) BETWEEN 1 AND 100),
    status TEXT NOT NULL DEFAULT 'collecting' CHECK (
        status IN ('collecting', 'ready', 'blocked', 'frozen')
    ),
    latest_version INTEGER NOT NULL DEFAULT 0 CHECK (latest_version >= 0),
    frozen_version INTEGER CHECK (frozen_version IS NULL OR frozen_version >= 1),
    frozen_fingerprint TEXT CHECK (
        frozen_fingerprint IS NULL OR length(frozen_fingerprint) = 64
    ),
    create_key TEXT NOT NULL CHECK (length(trim(create_key)) BETWEEN 8 AND 120),
    create_fingerprint TEXT NOT NULL CHECK (length(create_fingerprint) = 64),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL REFERENCES users(id),
    updated_at TEXT NOT NULL,
    UNIQUE (book_id, create_key),
    CHECK (
        status <> 'frozen'
        OR (
            frozen_version IS NOT NULL
            AND frozen_fingerprint IS NOT NULL
            AND frozen_version = latest_version
        )
    )
);
CREATE INDEX idx_tplus_opening_batches_book ON tplus_opening_batches (book_id, created_at);

CREATE TABLE tplus_opening_uploads (
    id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES tplus_opening_batches(id),
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    category TEXT NOT NULL CHECK (
        category IN ('accounts', 'balances', 'open_items', 'assets', 'contracts_leases')
    ),
    filename TEXT NOT NULL CHECK (length(trim(filename)) BETWEEN 1 AND 150),
    storage_key TEXT NOT NULL,
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64),
    size_bytes INTEGER NOT NULL CHECK (size_bytes > 0 AND size_bytes <= 10485760),
    media_type TEXT NOT NULL,
    upload_key TEXT NOT NULL CHECK (length(trim(upload_key)) BETWEEN 8 AND 120),
    uploaded_by TEXT NOT NULL REFERENCES users(id),
    uploaded_at TEXT NOT NULL,
    UNIQUE (batch_id, upload_key)
);
CREATE INDEX idx_tplus_opening_uploads_batch
    ON tplus_opening_uploads (batch_id, category, uploaded_at);

CREATE TABLE tplus_opening_files (
    batch_id TEXT NOT NULL REFERENCES tplus_opening_batches(id),
    category TEXT NOT NULL CHECK (
        category IN ('accounts', 'balances', 'open_items', 'assets', 'contracts_leases')
    ),
    upload_id TEXT NOT NULL REFERENCES tplus_opening_uploads(id),
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    updated_by TEXT NOT NULL REFERENCES users(id),
    updated_at TEXT NOT NULL,
    PRIMARY KEY (batch_id, category)
);

CREATE TABLE tplus_opening_versions (
    id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES tplus_opening_batches(id),
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    version INTEGER NOT NULL CHECK (version >= 1),
    source_fingerprint TEXT NOT NULL CHECK (length(source_fingerprint) = 64),
    snapshot_sha256 TEXT NOT NULL CHECK (length(snapshot_sha256) = 64),
    result TEXT NOT NULL CHECK (result IN ('ready', 'blocked')),
    blocking_count INTEGER NOT NULL CHECK (blocking_count >= 0),
    warning_count INTEGER NOT NULL CHECK (warning_count >= 0),
    record_count INTEGER NOT NULL CHECK (record_count >= 0),
    report_json TEXT NOT NULL,
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    UNIQUE (batch_id, version)
);
CREATE INDEX idx_tplus_opening_versions_batch ON tplus_opening_versions (batch_id, version);

CREATE TABLE tplus_opening_records (
    id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES tplus_opening_batches(id),
    version_id TEXT NOT NULL REFERENCES tplus_opening_versions(id),
    version INTEGER NOT NULL CHECK (version >= 1),
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    category TEXT NOT NULL CHECK (
        category IN ('accounts', 'balances', 'open_items', 'assets', 'contracts_leases')
    ),
    external_key TEXT NOT NULL CHECK (length(trim(external_key)) BETWEEN 1 AND 200),
    fingerprint TEXT NOT NULL CHECK (length(fingerprint) = 64),
    payload_json TEXT NOT NULL,
    row_number INTEGER NOT NULL CHECK (row_number >= 1),
    created_at TEXT NOT NULL,
    UNIQUE (version_id, category, external_key)
);
CREATE INDEX idx_tplus_opening_records_version
    ON tplus_opening_records (version_id, category, external_key);

CREATE TABLE tplus_opening_differences (
    id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES tplus_opening_batches(id),
    version_id TEXT NOT NULL REFERENCES tplus_opening_versions(id),
    version INTEGER NOT NULL CHECK (version >= 1),
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    category TEXT NOT NULL DEFAULT '',
    external_key TEXT NOT NULL DEFAULT '',
    check_code TEXT NOT NULL CHECK (length(trim(check_code)) BETWEEN 1 AND 60),
    severity TEXT NOT NULL CHECK (severity IN ('blocking', 'warning')),
    message TEXT NOT NULL CHECK (length(trim(message)) BETWEEN 1 AND 500),
    row_number INTEGER NOT NULL DEFAULT 0 CHECK (row_number >= 0),
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX idx_tplus_opening_differences_version
    ON tplus_opening_differences (version_id, check_code);

CREATE TABLE tplus_opening_receipts (
    id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL UNIQUE REFERENCES tplus_opening_batches(id),
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    version INTEGER NOT NULL CHECK (version >= 1),
    snapshot_sha256 TEXT NOT NULL CHECK (length(snapshot_sha256) = 64),
    receipt_sha256 TEXT NOT NULL CHECK (length(receipt_sha256) = 64),
    frozen_by TEXT NOT NULL REFERENCES users(id),
    frozen_at TEXT NOT NULL,
    reason TEXT NOT NULL CHECK (length(trim(reason)) BETWEEN 1 AND 1000),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 500)
);

CREATE TABLE tplus_opening_events (
    id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES tplus_opening_batches(id),
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    action TEXT NOT NULL CHECK (length(trim(action)) BETWEEN 1 AND 80),
    actor_id TEXT NOT NULL REFERENCES users(id),
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX idx_tplus_opening_events_batch ON tplus_opening_events (batch_id, created_at);

-- Guards: batch identity, monotonic versions and append-only freeze ------------
CREATE TRIGGER tplus_opening_batches_identity_guard
BEFORE UPDATE ON tplus_opening_batches
WHEN OLD.firm_id IS NOT NEW.firm_id
  OR OLD.company_id IS NOT NEW.company_id
  OR OLD.book_id IS NOT NEW.book_id
  OR OLD.ledger_id IS NOT NEW.ledger_id
  OR OLD.cutover_period IS NOT NEW.cutover_period
  OR OLD.source_system_key IS NOT NEW.source_system_key
  OR OLD.external_book_id IS NOT NEW.external_book_id
  OR OLD.create_key IS NOT NEW.create_key
  OR OLD.create_fingerprint IS NOT NEW.create_fingerprint
  OR OLD.created_by IS NOT NEW.created_by
  OR OLD.created_at IS NOT NEW.created_at
BEGIN
    SELECT RAISE(ABORT, 'tplus opening batch identity is immutable');
END;

CREATE TRIGGER tplus_opening_batches_frozen_guard
BEFORE UPDATE ON tplus_opening_batches
WHEN OLD.status = 'frozen'
BEGIN
    SELECT RAISE(ABORT, 'frozen tplus opening batch is immutable');
END;

CREATE TRIGGER tplus_opening_batches_no_delete
BEFORE DELETE ON tplus_opening_batches
BEGIN
    SELECT RAISE(ABORT, 'tplus opening batches are never deleted');
END;

CREATE TRIGGER tplus_opening_batches_version_guard
BEFORE UPDATE ON tplus_opening_batches
WHEN NEW.version < OLD.version
  OR NEW.latest_version < OLD.latest_version
  OR (OLD.frozen_version IS NOT NULL AND NEW.frozen_version IS NOT OLD.frozen_version)
  OR (OLD.frozen_fingerprint IS NOT NULL AND NEW.frozen_fingerprint IS NOT OLD.frozen_fingerprint)
BEGIN
    SELECT RAISE(ABORT, 'tplus opening batch versions are monotonic');
END;

CREATE TRIGGER tplus_opening_batches_freeze_guard
BEFORE UPDATE ON tplus_opening_batches
WHEN NEW.status = 'frozen' AND OLD.status <> 'frozen'
BEGIN
    SELECT CASE
        WHEN NEW.frozen_version IS NULL OR NEW.frozen_version <> NEW.latest_version
            OR NEW.frozen_fingerprint IS NULL
            OR NOT EXISTS (
                SELECT 1 FROM tplus_opening_versions v
                WHERE v.batch_id = NEW.id AND v.version = NEW.frozen_version
                  AND v.result = 'ready' AND v.snapshot_sha256 = NEW.frozen_fingerprint
            )
            OR NOT EXISTS (
                SELECT 1 FROM tplus_opening_receipts r
                WHERE r.batch_id = NEW.id AND r.version = NEW.frozen_version
                  AND r.snapshot_sha256 = NEW.frozen_fingerprint
            )
        THEN RAISE(ABORT, 'tplus opening freeze requires a ready verified version and receipt')
    END;
END;

-- Uploads / files: append-only raw evidence, active file pointer replaced only before freeze
CREATE TRIGGER tplus_opening_uploads_guard
BEFORE INSERT ON tplus_opening_uploads
WHEN NOT EXISTS (
    SELECT 1 FROM tplus_opening_batches b
    WHERE b.id = NEW.batch_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
)
OR EXISTS (
    SELECT 1 FROM tplus_opening_batches b WHERE b.id = NEW.batch_id AND b.status = 'frozen'
)
BEGIN
    SELECT RAISE(ABORT, 'tplus opening upload rejected: batch frozen or scope mismatch');
END;

CREATE TRIGGER tplus_opening_uploads_no_update
BEFORE UPDATE ON tplus_opening_uploads
BEGIN
    SELECT RAISE(ABORT, 'tplus opening uploads are append-only');
END;

CREATE TRIGGER tplus_opening_uploads_no_delete
BEFORE DELETE ON tplus_opening_uploads
BEGIN
    SELECT RAISE(ABORT, 'tplus opening uploads are append-only');
END;

CREATE TRIGGER tplus_opening_files_insert_guard
BEFORE INSERT ON tplus_opening_files
WHEN EXISTS (
    SELECT 1 FROM tplus_opening_batches b WHERE b.id = NEW.batch_id AND b.status = 'frozen'
)
OR NOT EXISTS (
    SELECT 1 FROM tplus_opening_uploads u
    WHERE u.id = NEW.upload_id AND u.batch_id = NEW.batch_id AND u.category = NEW.category
      AND u.firm_id = NEW.firm_id AND u.company_id = NEW.company_id
)
BEGIN
    SELECT RAISE(ABORT, 'tplus opening file link rejected');
END;

CREATE TRIGGER tplus_opening_files_update_guard
BEFORE UPDATE ON tplus_opening_files
WHEN EXISTS (
    SELECT 1 FROM tplus_opening_batches b WHERE b.id = OLD.batch_id AND b.status = 'frozen'
)
OR NEW.batch_id IS NOT OLD.batch_id
OR NEW.firm_id IS NOT OLD.firm_id
OR NEW.company_id IS NOT OLD.company_id
OR NEW.category IS NOT OLD.category
OR EXISTS (
    SELECT 1 FROM tplus_opening_batches b WHERE b.id = OLD.batch_id AND b.status = 'frozen'
)
OR NOT EXISTS (
    SELECT 1 FROM tplus_opening_uploads u
    WHERE u.id = NEW.upload_id AND u.batch_id = NEW.batch_id AND u.category = NEW.category
      AND u.firm_id = NEW.firm_id AND u.company_id = NEW.company_id
)
BEGIN
    SELECT RAISE(ABORT, 'tplus opening file link rejected');
END;

CREATE TRIGGER tplus_opening_files_no_delete
BEFORE DELETE ON tplus_opening_files
BEGIN
    SELECT RAISE(ABORT, 'tplus opening file links are never deleted');
END;

-- Versions / records / differences: immutable snapshots
CREATE TRIGGER tplus_opening_versions_guard
BEFORE INSERT ON tplus_opening_versions
WHEN NOT EXISTS (
    SELECT 1 FROM tplus_opening_batches b
    WHERE b.id = NEW.batch_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
      AND b.status <> 'frozen' AND NEW.version = b.latest_version + 1
)
BEGIN
    SELECT RAISE(ABORT, 'tplus opening version must be the next version of an unfrozen batch');
END;

CREATE TRIGGER tplus_opening_versions_no_update
BEFORE UPDATE ON tplus_opening_versions
BEGIN
    SELECT RAISE(ABORT, 'tplus opening versions are append-only');
END;

CREATE TRIGGER tplus_opening_versions_no_delete
BEFORE DELETE ON tplus_opening_versions
BEGIN
    SELECT RAISE(ABORT, 'tplus opening versions are append-only');
END;

CREATE TRIGGER tplus_opening_records_guard
BEFORE INSERT ON tplus_opening_records
WHEN NOT EXISTS (
    SELECT 1 FROM tplus_opening_versions v
    JOIN tplus_opening_batches b ON b.id = v.batch_id
    WHERE v.id = NEW.version_id AND v.batch_id = NEW.batch_id AND v.version = NEW.version
      AND v.firm_id = NEW.firm_id AND v.company_id = NEW.company_id
      AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
      AND b.status <> 'frozen'
)
BEGIN
    SELECT RAISE(ABORT, 'tplus opening record must belong to an unfrozen version');
END;

CREATE TRIGGER tplus_opening_records_no_update
BEFORE UPDATE ON tplus_opening_records
BEGIN
    SELECT RAISE(ABORT, 'tplus opening records are append-only');
END;

CREATE TRIGGER tplus_opening_records_no_delete
BEFORE DELETE ON tplus_opening_records
BEGIN
    SELECT RAISE(ABORT, 'tplus opening records are append-only');
END;

CREATE TRIGGER tplus_opening_differences_guard
BEFORE INSERT ON tplus_opening_differences
WHEN NOT EXISTS (
    SELECT 1 FROM tplus_opening_versions v
    JOIN tplus_opening_batches b ON b.id = v.batch_id
    WHERE v.id = NEW.version_id AND v.batch_id = NEW.batch_id AND v.version = NEW.version
      AND v.firm_id = NEW.firm_id AND v.company_id = NEW.company_id
      AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
      AND b.status <> 'frozen'
)
BEGIN
    SELECT RAISE(ABORT, 'tplus opening difference must belong to an unfrozen version');
END;

CREATE TRIGGER tplus_opening_differences_no_update
BEFORE UPDATE ON tplus_opening_differences
BEGIN
    SELECT RAISE(ABORT, 'tplus opening differences are append-only');
END;

CREATE TRIGGER tplus_opening_differences_no_delete
BEFORE DELETE ON tplus_opening_differences
BEGIN
    SELECT RAISE(ABORT, 'tplus opening differences are append-only');
END;

-- Freeze receipt: one per batch, created only for a ready latest version ------
CREATE TRIGGER tplus_opening_receipts_guard
BEFORE INSERT ON tplus_opening_receipts
WHEN NOT EXISTS (
    SELECT 1 FROM tplus_opening_batches b
    JOIN tplus_opening_versions v ON v.batch_id = b.id AND v.version = NEW.version
    WHERE b.id = NEW.batch_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
      AND b.status = 'ready' AND b.latest_version = NEW.version AND b.frozen_version IS NULL
      AND v.result = 'ready' AND v.snapshot_sha256 = NEW.snapshot_sha256
)
BEGIN
    SELECT RAISE(ABORT, 'tplus opening receipt requires the ready latest version of an unfrozen batch');
END;

CREATE TRIGGER tplus_opening_receipts_no_update
BEFORE UPDATE ON tplus_opening_receipts
BEGIN
    SELECT RAISE(ABORT, 'tplus opening receipts are immutable');
END;

CREATE TRIGGER tplus_opening_receipts_no_delete
BEFORE DELETE ON tplus_opening_receipts
BEGIN
    SELECT RAISE(ABORT, 'tplus opening receipts are immutable');
END;

-- Events: append-only audit trail --------------------------------------------
CREATE TRIGGER tplus_opening_events_guard
BEFORE INSERT ON tplus_opening_events
WHEN NOT EXISTS (
    SELECT 1 FROM tplus_opening_batches b
    WHERE b.id = NEW.batch_id AND b.firm_id = NEW.firm_id AND b.company_id = NEW.company_id
)
BEGIN
    SELECT RAISE(ABORT, 'tplus opening event must reference its batch');
END;

CREATE TRIGGER tplus_opening_events_no_update
BEFORE UPDATE ON tplus_opening_events
BEGIN
    SELECT RAISE(ABORT, 'tplus opening events are append-only');
END;

CREATE TRIGGER tplus_opening_events_no_delete
BEFORE DELETE ON tplus_opening_events
BEGIN
    SELECT RAISE(ABORT, 'tplus opening events are append-only');
END;
