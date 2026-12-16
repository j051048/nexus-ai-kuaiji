-- compatibility: incremental
-- D4 电子凭证档案中心 v1：以冻结的月度交付包为来源的期间归档。
-- 归档记录与条目只增、不可改、不可删；真实 PDF/A、OFD、电子签章、可信时间戳
-- 不在本迁移范围内；归档文件为数据库内的冻结清单与导出 ZIP。
SET LOCAL search_path = accounting, pg_catalog;

CREATE TABLE IF NOT EXISTS accounting.archive_packages (
    id TEXT PRIMARY KEY,
    archive_no TEXT NOT NULL CHECK (char_length(archive_no) BETWEEN 8 AND 32),
    book_id TEXT NOT NULL,
    firm_id TEXT NOT NULL,
    company_id TEXT NOT NULL,
    period TEXT NOT NULL CHECK (period ~ '^[0-9]{4}-(0[1-9]|1[0-2])$'),
    version INTEGER NOT NULL CHECK (version > 0),
    source_package_id TEXT NOT NULL,
    source_package_version INTEGER NOT NULL CHECK (source_package_version > 0),
    source_manifest_sha256 TEXT NOT NULL CHECK (source_manifest_sha256 ~ '^[0-9a-f]{64}$'),
    manifest_json TEXT NOT NULL CHECK (jsonb_typeof(manifest_json::jsonb) = 'object' AND octet_length(manifest_json) <= 200000),
    manifest_sha256 TEXT NOT NULL CHECK (manifest_sha256 ~ '^[0-9a-f]{64}$'),
    items_sha256 TEXT NOT NULL CHECK (items_sha256 ~ '^[0-9a-f]{64}$'),
    basis_fingerprint TEXT NOT NULL CHECK (basis_fingerprint ~ '^[0-9a-f]{64}$'),
    item_count INTEGER NOT NULL CHECK (item_count >= 0),
    missing_count INTEGER NOT NULL CHECK (missing_count >= 0),
    supersedes_id TEXT REFERENCES accounting.archive_packages(id),
    reason TEXT NOT NULL CHECK (char_length(btrim(reason)) BETWEEN 3 AND 1000),
    idempotency_key TEXT NOT NULL CHECK (char_length(btrim(idempotency_key)) BETWEEN 1 AND 100),
    request_fingerprint TEXT NOT NULL CHECK (request_fingerprint ~ '^[0-9a-f]{64}$'),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    UNIQUE (book_id, version),
    UNIQUE (book_id, archive_no),
    UNIQUE (book_id, created_by, idempotency_key),
    UNIQUE (id, book_id, firm_id, company_id),
    FOREIGN KEY (book_id, firm_id, company_id) REFERENCES accounting.books(id, firm_id, company_id),
    FOREIGN KEY (source_package_id, book_id, firm_id, company_id)
        REFERENCES accounting.monthly_delivery_packages(id, book_id, firm_id, company_id)
);
CREATE INDEX IF NOT EXISTS idx_archive_packages_book_period
    ON accounting.archive_packages (book_id, period, version DESC);

CREATE TABLE IF NOT EXISTS accounting.archive_items (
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
    kind TEXT NOT NULL CHECK (char_length(btrim(kind)) BETWEEN 1 AND 60),
    ref_id TEXT,
    ref_no TEXT NOT NULL DEFAULT '' CHECK (char_length(ref_no) <= 200),
    title TEXT NOT NULL CHECK (char_length(btrim(title)) BETWEEN 1 AND 300),
    version TEXT NOT NULL DEFAULT '' CHECK (char_length(version) <= 60),
    status TEXT NOT NULL DEFAULT '' CHECK (char_length(status) <= 60),
    state TEXT NOT NULL CHECK (state IN ('captured','missing')),
    sha256 TEXT CHECK (sha256 IS NULL OR sha256 ~ '^[0-9a-f]{64}$'),
    size_bytes INTEGER NOT NULL DEFAULT 0 CHECK (size_bytes >= 0),
    missing_reason TEXT NOT NULL DEFAULT '' CHECK (char_length(missing_reason) <= 500),
    detail_json TEXT NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(detail_json::jsonb) = 'object' AND octet_length(detail_json) <= 20000),
    UNIQUE (archive_id, ordinal),
    CHECK (
        (state = 'captured' AND ref_id IS NOT NULL AND sha256 IS NOT NULL AND missing_reason = '')
        OR (state = 'missing' AND ref_id IS NULL AND sha256 IS NULL AND char_length(btrim(missing_reason)) > 0)
    ),
    FOREIGN KEY (archive_id, book_id, firm_id, company_id)
        REFERENCES accounting.archive_packages(id, book_id, firm_id, company_id)
);
CREATE INDEX IF NOT EXISTS idx_archive_items_archive
    ON accounting.archive_items (archive_id, category, ordinal);
CREATE INDEX IF NOT EXISTS idx_archive_items_ref
    ON accounting.archive_items (book_id, category, ref_id);

-- Row level security ----------------------------------------------------------
ALTER TABLE accounting.archive_packages ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.archive_packages FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS archive_packages_read ON accounting.archive_packages;
CREATE POLICY archive_packages_read ON accounting.archive_packages
    FOR SELECT TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id) AND accounting.book_allowed(book_id));
DROP POLICY IF EXISTS archive_packages_insert ON accounting.archive_packages;
CREATE POLICY archive_packages_insert ON accounting.archive_packages
    FOR INSERT TO accounting_app
    WITH CHECK (firm_id = accounting.actor_firm() AND created_by = accounting.actor_user() AND accounting.book_allowed(book_id));
REVOKE ALL ON accounting.archive_packages
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.archive_packages TO accounting_app;

ALTER TABLE accounting.archive_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.archive_items FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS archive_items_read ON accounting.archive_items;
CREATE POLICY archive_items_read ON accounting.archive_items
    FOR SELECT TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id) AND accounting.book_allowed(book_id));
DROP POLICY IF EXISTS archive_items_insert ON accounting.archive_items;
CREATE POLICY archive_items_insert ON accounting.archive_items
    FOR INSERT TO accounting_app
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id));
REVOKE ALL ON accounting.archive_items
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.archive_items TO accounting_app;

-- Guard functions -------------------------------------------------------------
CREATE OR REPLACE FUNCTION accounting.archive_packages_guard()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, accounting, pg_temp
AS $$
DECLARE
    b RECORD;
    p RECORD;
    payload JSONB;
BEGIN
    SELECT * INTO b FROM accounting.books WHERE id = NEW.book_id;
    IF NOT FOUND OR b.firm_id IS DISTINCT FROM NEW.firm_id OR b.company_id IS DISTINCT FROM NEW.company_id
       OR NEW.firm_id IS DISTINCT FROM accounting.actor_firm()
       OR NEW.created_by IS DISTINCT FROM accounting.actor_user()
       OR NOT accounting.book_allowed(NEW.book_id)
       OR NOT (
           accounting.book_review_allowed(NEW.book_id)
           OR EXISTS (SELECT 1 FROM accounting.book_duty_roles bdr
                      WHERE bdr.book_id = NEW.book_id AND bdr.firm_id = NEW.firm_id
                        AND bdr.user_id = NEW.created_by
                        AND bdr.role = 'archive_manager' AND bdr.state = 'active')
       ) THEN
        RAISE EXCEPTION 'Current archive actor and book grant required' USING ERRCODE='42501';
    END IF;
    PERFORM accounting.lock_company_write(b.firm_id, b.company_id);
    IF b.period IS DISTINCT FROM NEW.period THEN
        RAISE EXCEPTION 'Archive must match the current active book period' USING ERRCODE='23514';
    END IF;
    SELECT * INTO p FROM accounting.monthly_delivery_packages mp
    WHERE mp.id = NEW.source_package_id AND mp.book_id = NEW.book_id
      AND mp.firm_id = NEW.firm_id AND mp.company_id = NEW.company_id;
    IF NOT FOUND OR p.period IS DISTINCT FROM NEW.period
       OR p.version IS DISTINCT FROM NEW.source_package_version
       OR p.manifest_sha256 IS DISTINCT FROM NEW.source_manifest_sha256
       OR p.version IS DISTINCT FROM (SELECT MAX(version) FROM accounting.monthly_delivery_packages
                                      WHERE book_id = NEW.book_id AND period = NEW.period) THEN
        RAISE EXCEPTION 'Archive must reference the latest frozen monthly package' USING ERRCODE='23514';
    END IF;
    IF NEW.version IS DISTINCT FROM (SELECT COALESCE(MAX(version), 0) + 1 FROM accounting.archive_packages
                                     WHERE book_id = NEW.book_id AND period = NEW.period)
       OR NEW.archive_no IS DISTINCT FROM ('ARC-' || replace(NEW.period, '-', '') || '-' || lpad(NEW.version::TEXT, 4, '0')) THEN
        RAISE EXCEPTION 'Archive version and number must be consecutive' USING ERRCODE='23514';
    END IF;
    IF NEW.supersedes_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM accounting.archive_packages prev
        WHERE prev.id = NEW.supersedes_id AND prev.book_id = NEW.book_id
          AND prev.firm_id = NEW.firm_id AND prev.company_id = NEW.company_id
          AND prev.version = NEW.version - 1) THEN
        RAISE EXCEPTION 'Archive supersedes must reference the previous version' USING ERRCODE='23514';
    END IF;
    payload := NEW.manifest_json::JSONB;
    IF payload->>'archive_id' IS DISTINCT FROM NEW.id
       OR payload->>'archive_no' IS DISTINCT FROM NEW.archive_no
       OR payload->>'book_id' IS DISTINCT FROM NEW.book_id
       OR payload->>'company_id' IS DISTINCT FROM NEW.company_id
       OR payload->>'period' IS DISTINCT FROM NEW.period
       OR payload->>'version' IS DISTINCT FROM NEW.version::TEXT
       OR payload->>'source_package_id' IS DISTINCT FROM NEW.source_package_id
       OR payload->>'source_package_version' IS DISTINCT FROM NEW.source_package_version::TEXT
       OR payload->>'source_manifest_sha256' IS DISTINCT FROM NEW.source_manifest_sha256
       OR payload->>'basis_fingerprint' IS DISTINCT FROM NEW.basis_fingerprint
       OR payload->>'items_sha256' IS DISTINCT FROM NEW.items_sha256
       OR payload->>'item_count' IS DISTINCT FROM NEW.item_count::TEXT
       OR payload->>'missing_count' IS DISTINCT FROM NEW.missing_count::TEXT
       OR encode(sha256(convert_to(NEW.manifest_json, 'UTF8')), 'hex') IS DISTINCT FROM NEW.manifest_sha256 THEN
        RAISE EXCEPTION 'Archive manifest differs from frozen record' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION accounting.archive_items_guard()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, accounting, pg_temp
AS $$
DECLARE
    p RECORD;
BEGIN
    SELECT * INTO p FROM accounting.archive_packages WHERE id = NEW.archive_id;
    IF NOT FOUND OR p.book_id IS DISTINCT FROM NEW.book_id OR p.firm_id IS DISTINCT FROM NEW.firm_id
       OR p.company_id IS DISTINCT FROM NEW.company_id
       OR p.created_by IS DISTINCT FROM accounting.actor_user()
       OR NEW.firm_id IS DISTINCT FROM accounting.actor_firm() THEN
        RAISE EXCEPTION 'Archive item must belong to its archive package' USING ERRCODE='42501';
    END IF;
    IF NEW.ordinal > p.item_count + p.missing_count
       OR EXISTS (SELECT 1 FROM accounting.archive_items i
                  WHERE i.archive_id = NEW.archive_id AND i.ordinal = NEW.ordinal) THEN
        RAISE EXCEPTION 'Archive item ordinal exceeds package count' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION accounting.archive_immutable()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, accounting, pg_temp
AS $$
BEGIN
    RAISE EXCEPTION 'Voucher archive is append-only' USING ERRCODE='55000';
END;
$$;

REVOKE ALL ON FUNCTION accounting.archive_packages_guard() FROM PUBLIC;
REVOKE ALL ON FUNCTION accounting.archive_items_guard() FROM PUBLIC;
REVOKE ALL ON FUNCTION accounting.archive_immutable() FROM PUBLIC;

DROP TRIGGER IF EXISTS archive_packages_insert_guard_trg ON accounting.archive_packages;
CREATE TRIGGER archive_packages_insert_guard_trg
    BEFORE INSERT ON accounting.archive_packages
    FOR EACH ROW EXECUTE FUNCTION accounting.archive_packages_guard();
DROP TRIGGER IF EXISTS archive_packages_company_write ON accounting.archive_packages;
CREATE TRIGGER archive_packages_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.archive_packages
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
DROP TRIGGER IF EXISTS archive_packages_immutable ON accounting.archive_packages;
CREATE TRIGGER archive_packages_immutable
    BEFORE UPDATE OR DELETE ON accounting.archive_packages
    FOR EACH ROW EXECUTE FUNCTION accounting.archive_immutable();

DROP TRIGGER IF EXISTS archive_items_insert_guard_trg ON accounting.archive_items;
CREATE TRIGGER archive_items_insert_guard_trg
    BEFORE INSERT ON accounting.archive_items
    FOR EACH ROW EXECUTE FUNCTION accounting.archive_items_guard();
DROP TRIGGER IF EXISTS archive_items_company_write ON accounting.archive_items;
CREATE TRIGGER archive_items_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.archive_items
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
DROP TRIGGER IF EXISTS archive_items_immutable ON accounting.archive_items;
CREATE TRIGGER archive_items_immutable
    BEFORE UPDATE OR DELETE ON accounting.archive_items
    FOR EACH ROW EXECUTE FUNCTION accounting.archive_immutable();
