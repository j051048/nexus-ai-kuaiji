-- compatibility: incremental
-- D4 电子凭证档案中心 v1：以冻结的月度交付包为来源的期间归档；
-- 归档记录与条目只增、不可改、不可删。真实 PDF/A、OFD、电子签章、可信时间戳
-- 不在本迁移范围内；归档文件为数据库内的冻结清单与导出 ZIP。
CREATE TABLE IF NOT EXISTS archive_packages (
    id TEXT PRIMARY KEY,
    archive_no TEXT NOT NULL CHECK (length(archive_no) BETWEEN 8 AND 32),
    book_id TEXT NOT NULL,
    firm_id TEXT NOT NULL,
    company_id TEXT NOT NULL,
    period TEXT NOT NULL CHECK (
        length(period) = 7
        AND substr(period, 1, 4) BETWEEN '2000' AND '2999'
        AND substr(period, 5, 1) = '-'
        AND CAST(substr(period, 6, 2) AS INTEGER) BETWEEN 1 AND 12
        AND substr(period, 6) NOT GLOB '*[^0-9]*'
    ),
    version INTEGER NOT NULL CHECK (version > 0),
    source_package_id TEXT NOT NULL,
    source_package_version INTEGER NOT NULL CHECK (source_package_version > 0),
    source_manifest_sha256 TEXT NOT NULL CHECK (length(source_manifest_sha256)=64 AND source_manifest_sha256 NOT GLOB '*[^a-f0-9]*'),
    manifest_json TEXT NOT NULL CHECK (json_valid(manifest_json) AND length(CAST(manifest_json AS BLOB)) <= 200000),
    manifest_sha256 TEXT NOT NULL CHECK (length(manifest_sha256)=64 AND manifest_sha256 NOT GLOB '*[^a-f0-9]*'),
    items_sha256 TEXT NOT NULL CHECK (length(items_sha256)=64 AND items_sha256 NOT GLOB '*[^a-f0-9]*'),
    basis_fingerprint TEXT NOT NULL CHECK (length(basis_fingerprint)=64 AND basis_fingerprint NOT GLOB '*[^a-f0-9]*'),
    item_count INTEGER NOT NULL CHECK (item_count >= 0),
    missing_count INTEGER NOT NULL CHECK (missing_count >= 0),
    supersedes_id TEXT REFERENCES archive_packages(id),
    reason TEXT NOT NULL CHECK (length(trim(reason)) BETWEEN 3 AND 1000),
    idempotency_key TEXT NOT NULL CHECK (length(idempotency_key) BETWEEN 1 AND 100),
    request_fingerprint TEXT NOT NULL CHECK (length(request_fingerprint)=64 AND request_fingerprint NOT GLOB '*[^a-f0-9]*'),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    UNIQUE(book_id, version),
    UNIQUE(book_id, archive_no),
    UNIQUE(book_id, created_by, idempotency_key),
    UNIQUE(id, book_id, firm_id, company_id),
    FOREIGN KEY(book_id, firm_id, company_id) REFERENCES books(id, firm_id, company_id),
    FOREIGN KEY(source_package_id, book_id, firm_id, company_id)
        REFERENCES monthly_delivery_packages(id, book_id, firm_id, company_id)
);
CREATE INDEX IF NOT EXISTS idx_archive_packages_book_period
    ON archive_packages(book_id, period, version DESC);

CREATE TABLE IF NOT EXISTS archive_items (
    id TEXT PRIMARY KEY,
    archive_id TEXT NOT NULL,
    book_id TEXT NOT NULL,
    firm_id TEXT NOT NULL,
    company_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL CHECK (ordinal >= 1),
    category TEXT NOT NULL CHECK (category IN (
        'document','attachment','voucher','approval','bank_receipt',
        'invoice','contract','report','delivery','tax'
    )),
    kind TEXT NOT NULL CHECK (length(trim(kind)) BETWEEN 1 AND 60),
    ref_id TEXT,
    ref_no TEXT NOT NULL DEFAULT '' CHECK (length(ref_no) <= 200),
    title TEXT NOT NULL CHECK (length(trim(title)) BETWEEN 1 AND 300),
    version TEXT NOT NULL DEFAULT '' CHECK (length(version) <= 60),
    status TEXT NOT NULL DEFAULT '' CHECK (length(status) <= 60),
    state TEXT NOT NULL CHECK (state IN ('captured','missing')),
    sha256 TEXT CHECK (sha256 IS NULL OR (length(sha256)=64 AND sha256 NOT GLOB '*[^a-f0-9]*')),
    size_bytes INTEGER NOT NULL DEFAULT 0 CHECK (size_bytes >= 0),
    missing_reason TEXT NOT NULL DEFAULT '' CHECK (length(missing_reason) <= 500),
    detail_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(detail_json) AND length(CAST(detail_json AS BLOB)) <= 20000),
    UNIQUE(archive_id, ordinal),
    CHECK (
        (state = 'captured' AND ref_id IS NOT NULL AND sha256 IS NOT NULL AND missing_reason = '')
        OR (state = 'missing' AND ref_id IS NULL AND sha256 IS NULL AND length(trim(missing_reason)) > 0)
    ),
    FOREIGN KEY(archive_id, book_id, firm_id, company_id)
        REFERENCES archive_packages(id, book_id, firm_id, company_id)
);
CREATE INDEX IF NOT EXISTS idx_archive_items_archive
    ON archive_items(archive_id, category, ordinal);
CREATE INDEX IF NOT EXISTS idx_archive_items_ref
    ON archive_items(book_id, category, ref_id);

CREATE TRIGGER IF NOT EXISTS archive_packages_insert_guard
BEFORE INSERT ON archive_packages
BEGIN
    SELECT CASE WHEN NEW.created_by IS NOT accounting_actor_user()
        OR NEW.firm_id IS NOT accounting_actor_firm()
        OR (NOT EXISTS (SELECT 1 FROM service_book_user_permissions
                        WHERE book_id = NEW.book_id AND user_id = NEW.created_by AND can_review)
            AND NOT EXISTS (SELECT 1 FROM book_duty_roles
                            WHERE book_id = NEW.book_id AND firm_id = NEW.firm_id
                              AND user_id = NEW.created_by
                              AND role = 'archive_manager' AND state = 'active'))
    THEN RAISE(ABORT, 'Current archive actor and book grant required') END;
    SELECT CASE WHEN NOT EXISTS (SELECT 1 FROM books b
        JOIN firm_clients fc ON fc.firm_id = b.firm_id AND fc.company_id = b.company_id AND fc.status = 'active'
        WHERE b.id = NEW.book_id AND b.firm_id = NEW.firm_id
          AND b.company_id = NEW.company_id AND b.period = NEW.period)
    THEN RAISE(ABORT, 'Archive must match the current active book period') END;
    SELECT CASE WHEN NOT EXISTS (SELECT 1 FROM monthly_delivery_packages p
        WHERE p.id = NEW.source_package_id AND p.book_id = NEW.book_id
          AND p.firm_id = NEW.firm_id AND p.company_id = NEW.company_id
          AND p.period = NEW.period AND p.version = NEW.source_package_version
          AND p.manifest_sha256 = NEW.source_manifest_sha256
          AND p.version = (SELECT MAX(version) FROM monthly_delivery_packages
                           WHERE book_id = NEW.book_id AND period = NEW.period))
    THEN RAISE(ABORT, 'Archive must reference the latest frozen monthly package') END;
    SELECT CASE WHEN NEW.version IS NOT (SELECT COALESCE(MAX(version), 0) + 1 FROM archive_packages
                                         WHERE book_id = NEW.book_id AND period = NEW.period)
        OR NEW.archive_no IS NOT ('ARC-' || replace(NEW.period, '-', '') || '-' || printf('%04d', NEW.version))
    THEN RAISE(ABORT, 'Archive version and number must be consecutive') END;
    SELECT CASE WHEN NEW.supersedes_id IS NOT NULL
        AND NOT EXISTS (SELECT 1 FROM archive_packages p
                        WHERE p.id = NEW.supersedes_id AND p.book_id = NEW.book_id
                          AND p.firm_id = NEW.firm_id AND p.company_id = NEW.company_id
                          AND p.version = NEW.version - 1)
    THEN RAISE(ABORT, 'Archive supersedes must reference the previous version') END;
    SELECT CASE WHEN json_valid(NEW.manifest_json) = 0
        OR json_extract(NEW.manifest_json, '$.archive_id') IS NOT NEW.id
        OR json_extract(NEW.manifest_json, '$.archive_no') IS NOT NEW.archive_no
        OR json_extract(NEW.manifest_json, '$.book_id') IS NOT NEW.book_id
        OR json_extract(NEW.manifest_json, '$.company_id') IS NOT NEW.company_id
        OR json_extract(NEW.manifest_json, '$.period') IS NOT NEW.period
        OR json_extract(NEW.manifest_json, '$.version') IS NOT NEW.version
        OR json_extract(NEW.manifest_json, '$.source_package_id') IS NOT NEW.source_package_id
        OR json_extract(NEW.manifest_json, '$.source_package_version') IS NOT NEW.source_package_version
        OR json_extract(NEW.manifest_json, '$.source_manifest_sha256') IS NOT NEW.source_manifest_sha256
        OR json_extract(NEW.manifest_json, '$.manifest_sha256') IS NOT NULL
        OR json_extract(NEW.manifest_json, '$.basis_fingerprint') IS NOT NEW.basis_fingerprint
        OR json_extract(NEW.manifest_json, '$.items_sha256') IS NOT NEW.items_sha256
        OR json_extract(NEW.manifest_json, '$.item_count') IS NOT NEW.item_count
        OR json_extract(NEW.manifest_json, '$.missing_count') IS NOT NEW.missing_count
        OR archive_sha256(NEW.manifest_json) IS NOT NEW.manifest_sha256
    THEN RAISE(ABORT, 'Archive manifest differs from frozen record') END;
END;

CREATE TRIGGER IF NOT EXISTS archive_items_insert_guard
BEFORE INSERT ON archive_items
BEGIN
    SELECT CASE WHEN NOT EXISTS (SELECT 1 FROM archive_packages p
        WHERE p.id = NEW.archive_id AND p.book_id = NEW.book_id
          AND p.firm_id = NEW.firm_id AND p.company_id = NEW.company_id
          AND p.created_by = accounting_actor_user())
        OR NEW.firm_id IS NOT accounting_actor_firm()
    THEN RAISE(ABORT, 'Archive item must belong to its archive package') END;
    SELECT CASE WHEN NEW.ordinal > (SELECT item_count + missing_count FROM archive_packages WHERE id = NEW.archive_id)
        OR EXISTS (SELECT 1 FROM archive_items i WHERE i.archive_id = NEW.archive_id AND i.ordinal = NEW.ordinal)
    THEN RAISE(ABORT, 'Archive item ordinal exceeds package count') END;
END;

CREATE TRIGGER IF NOT EXISTS archive_packages_no_update
BEFORE UPDATE ON archive_packages
BEGIN SELECT RAISE(ABORT, 'Voucher archive is append-only'); END;
CREATE TRIGGER IF NOT EXISTS archive_packages_no_delete
BEFORE DELETE ON archive_packages
BEGIN SELECT RAISE(ABORT, 'Voucher archive is append-only'); END;
CREATE TRIGGER IF NOT EXISTS archive_items_no_update
BEFORE UPDATE ON archive_items
BEGIN SELECT RAISE(ABORT, 'Voucher archive items are append-only'); END;
CREATE TRIGGER IF NOT EXISTS archive_items_no_delete
BEFORE DELETE ON archive_items
BEGIN SELECT RAISE(ABORT, 'Voucher archive items are append-only'); END;
