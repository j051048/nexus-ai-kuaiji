-- compatibility: incremental
-- H3 电子签章/CA 接入点、时间戳验签与 PDF/A、OFD 归档合规：
-- 转换产物、签章证据、时间戳证据与验证运行记录只增、不可改、不可删。
-- 不包含真实 CA 签发、真实可信时间戳服务、真实电子印章或证书撤销检查；
-- 信任锚只来自部署环境变量。
SET LOCAL search_path = accounting, pg_catalog;

CREATE TABLE IF NOT EXISTS accounting.archive_conversions (
    id TEXT PRIMARY KEY,
    archive_id TEXT NOT NULL,
    book_id TEXT NOT NULL,
    firm_id TEXT NOT NULL,
    company_id TEXT NOT NULL,
    format TEXT NOT NULL CHECK (format IN ('pdfa-1b', 'ofd-1')),
    source_manifest_sha256 TEXT NOT NULL CHECK (source_manifest_sha256 ~ '^[0-9a-f]{64}$'),
    output_sha256 TEXT NOT NULL CHECK (output_sha256 ~ '^[0-9a-f]{64}$'),
    output_size INTEGER NOT NULL CHECK (output_size > 0),
    output_bytes BYTEA NOT NULL CHECK (octet_length(output_bytes) = output_size),
    validation_json TEXT NOT NULL CHECK (jsonb_typeof(validation_json::jsonb) = 'object' AND octet_length(validation_json) <= 200000),
    generated_at TEXT NOT NULL CHECK (char_length(generated_at) BETWEEN 1 AND 40),
    idempotency_key TEXT NOT NULL CHECK (char_length(btrim(idempotency_key)) BETWEEN 1 AND 100),
    request_fingerprint TEXT NOT NULL CHECK (request_fingerprint ~ '^[0-9a-f]{64}$'),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    UNIQUE (archive_id, format),
    UNIQUE (book_id, created_by, idempotency_key),
    FOREIGN KEY (archive_id, book_id, firm_id, company_id)
        REFERENCES accounting.archive_packages(id, book_id, firm_id, company_id)
);
CREATE INDEX IF NOT EXISTS idx_archive_conversions_archive
    ON accounting.archive_conversions (archive_id, format);

CREATE TABLE IF NOT EXISTS accounting.archive_signatures (
    id TEXT PRIMARY KEY,
    archive_id TEXT NOT NULL,
    book_id TEXT NOT NULL,
    firm_id TEXT NOT NULL,
    company_id TEXT NOT NULL,
    target_type TEXT NOT NULL CHECK (target_type IN ('manifest', 'conversion')),
    target_id TEXT NOT NULL CHECK (char_length(target_id) BETWEEN 1 AND 100),
    target_sha256 TEXT NOT NULL CHECK (target_sha256 ~ '^[0-9a-f]{64}$'),
    payload_json TEXT NOT NULL CHECK (jsonb_typeof(payload_json::jsonb) = 'object' AND octet_length(payload_json) <= 20000),
    payload_sha256 TEXT NOT NULL CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
    algorithm TEXT NOT NULL CHECK (algorithm IN ('rsa-pss-sha256', 'ecdsa-p256-sha256')),
    signature_value BYTEA NOT NULL CHECK (octet_length(signature_value) BETWEEN 1 AND 16384),
    certificate_chain_pem TEXT NOT NULL CHECK (char_length(btrim(certificate_chain_pem)) BETWEEN 1 AND 40000),
    signer_subject TEXT NOT NULL CHECK (char_length(btrim(signer_subject)) BETWEEN 1 AND 1000),
    signer_serial TEXT NOT NULL CHECK (char_length(btrim(signer_serial)) BETWEEN 1 AND 200),
    cert_not_before TEXT NOT NULL CHECK (char_length(cert_not_before) BETWEEN 1 AND 40),
    cert_not_after TEXT NOT NULL CHECK (char_length(cert_not_after) BETWEEN 1 AND 40),
    verified_at TEXT NOT NULL CHECK (char_length(verified_at) BETWEEN 1 AND 40),
    verification_json TEXT NOT NULL CHECK (jsonb_typeof(verification_json::jsonb) = 'object' AND octet_length(verification_json) <= 200000),
    idempotency_key TEXT NOT NULL CHECK (char_length(btrim(idempotency_key)) BETWEEN 1 AND 100),
    request_fingerprint TEXT NOT NULL CHECK (request_fingerprint ~ '^[0-9a-f]{64}$'),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    UNIQUE (book_id, created_by, idempotency_key),
    FOREIGN KEY (archive_id, book_id, firm_id, company_id)
        REFERENCES accounting.archive_packages(id, book_id, firm_id, company_id)
);
CREATE INDEX IF NOT EXISTS idx_archive_signatures_archive
    ON accounting.archive_signatures (archive_id, target_type, created_at);

CREATE TABLE IF NOT EXISTS accounting.archive_timestamps (
    id TEXT PRIMARY KEY,
    archive_id TEXT NOT NULL,
    book_id TEXT NOT NULL,
    firm_id TEXT NOT NULL,
    company_id TEXT NOT NULL,
    target_type TEXT NOT NULL CHECK (target_type IN ('manifest', 'conversion')),
    target_id TEXT NOT NULL CHECK (char_length(target_id) BETWEEN 1 AND 100),
    target_sha256 TEXT NOT NULL CHECK (target_sha256 ~ '^[0-9a-f]{64}$'),
    token_format TEXT NOT NULL CHECK (token_format = 'nexus-test-tsa-v1'),
    message_imprint TEXT NOT NULL CHECK (message_imprint ~ '^[0-9a-f]{64}$'),
    tsa_serial TEXT NOT NULL CHECK (char_length(btrim(tsa_serial)) BETWEEN 1 AND 200),
    gen_time TEXT NOT NULL CHECK (char_length(gen_time) BETWEEN 1 AND 40),
    token_json TEXT NOT NULL CHECK (jsonb_typeof(token_json::jsonb) = 'object' AND octet_length(token_json) <= 20000),
    token_sha256 TEXT NOT NULL CHECK (token_sha256 ~ '^[0-9a-f]{64}$'),
    algorithm TEXT NOT NULL CHECK (algorithm IN ('rsa-pss-sha256', 'ecdsa-p256-sha256')),
    signature_value BYTEA NOT NULL CHECK (octet_length(signature_value) BETWEEN 1 AND 16384),
    certificate_chain_pem TEXT NOT NULL CHECK (char_length(btrim(certificate_chain_pem)) BETWEEN 1 AND 40000),
    tsa_certificate_pem TEXT NOT NULL CHECK (char_length(btrim(tsa_certificate_pem)) BETWEEN 1 AND 10000),
    tsa_subject TEXT NOT NULL CHECK (char_length(btrim(tsa_subject)) BETWEEN 1 AND 1000),
    verification_json TEXT NOT NULL CHECK (jsonb_typeof(verification_json::jsonb) = 'object' AND octet_length(verification_json) <= 200000),
    idempotency_key TEXT NOT NULL CHECK (char_length(btrim(idempotency_key)) BETWEEN 1 AND 100),
    request_fingerprint TEXT NOT NULL CHECK (request_fingerprint ~ '^[0-9a-f]{64}$'),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    UNIQUE (book_id, created_by, idempotency_key),
    CHECK (message_imprint = target_sha256),
    FOREIGN KEY (archive_id, book_id, firm_id, company_id)
        REFERENCES accounting.archive_packages(id, book_id, firm_id, company_id)
);
CREATE INDEX IF NOT EXISTS idx_archive_timestamps_archive
    ON accounting.archive_timestamps (archive_id, target_type, created_at);

CREATE TABLE IF NOT EXISTS accounting.archive_verification_runs (
    id TEXT PRIMARY KEY,
    archive_id TEXT NOT NULL,
    book_id TEXT NOT NULL,
    firm_id TEXT NOT NULL,
    company_id TEXT NOT NULL,
    verdict TEXT NOT NULL CHECK (verdict IN ('passed', 'failed')),
    checks_json TEXT NOT NULL CHECK (jsonb_typeof(checks_json::jsonb) = 'array' AND octet_length(checks_json) <= 200000),
    conversion_count INTEGER NOT NULL CHECK (conversion_count >= 0),
    signature_count INTEGER NOT NULL CHECK (signature_count >= 0),
    timestamp_count INTEGER NOT NULL CHECK (timestamp_count >= 0),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    FOREIGN KEY (archive_id, book_id, firm_id, company_id)
        REFERENCES accounting.archive_packages(id, book_id, firm_id, company_id)
);
CREATE INDEX IF NOT EXISTS idx_archive_verification_runs_archive
    ON accounting.archive_verification_runs (archive_id, created_at DESC);

-- Row level security ----------------------------------------------------------
ALTER TABLE accounting.archive_conversions ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.archive_conversions FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS archive_conversions_read ON accounting.archive_conversions;
CREATE POLICY archive_conversions_read ON accounting.archive_conversions
    FOR SELECT TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id) AND accounting.book_allowed(book_id));
DROP POLICY IF EXISTS archive_conversions_insert ON accounting.archive_conversions;
CREATE POLICY archive_conversions_insert ON accounting.archive_conversions
    FOR INSERT TO accounting_app
    WITH CHECK (firm_id = accounting.actor_firm() AND created_by = accounting.actor_user() AND accounting.book_allowed(book_id));
REVOKE ALL ON accounting.archive_conversions
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.archive_conversions TO accounting_app;

ALTER TABLE accounting.archive_signatures ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.archive_signatures FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS archive_signatures_read ON accounting.archive_signatures;
CREATE POLICY archive_signatures_read ON accounting.archive_signatures
    FOR SELECT TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id) AND accounting.book_allowed(book_id));
DROP POLICY IF EXISTS archive_signatures_insert ON accounting.archive_signatures;
CREATE POLICY archive_signatures_insert ON accounting.archive_signatures
    FOR INSERT TO accounting_app
    WITH CHECK (firm_id = accounting.actor_firm() AND created_by = accounting.actor_user() AND accounting.book_allowed(book_id));
REVOKE ALL ON accounting.archive_signatures
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.archive_signatures TO accounting_app;

ALTER TABLE accounting.archive_timestamps ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.archive_timestamps FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS archive_timestamps_read ON accounting.archive_timestamps;
CREATE POLICY archive_timestamps_read ON accounting.archive_timestamps
    FOR SELECT TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id) AND accounting.book_allowed(book_id));
DROP POLICY IF EXISTS archive_timestamps_insert ON accounting.archive_timestamps;
CREATE POLICY archive_timestamps_insert ON accounting.archive_timestamps
    FOR INSERT TO accounting_app
    WITH CHECK (firm_id = accounting.actor_firm() AND created_by = accounting.actor_user() AND accounting.book_allowed(book_id));
REVOKE ALL ON accounting.archive_timestamps
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.archive_timestamps TO accounting_app;

ALTER TABLE accounting.archive_verification_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.archive_verification_runs FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS archive_verification_runs_read ON accounting.archive_verification_runs;
CREATE POLICY archive_verification_runs_read ON accounting.archive_verification_runs
    FOR SELECT TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.company_visible(company_id) AND accounting.book_allowed(book_id));
DROP POLICY IF EXISTS archive_verification_runs_insert ON accounting.archive_verification_runs;
CREATE POLICY archive_verification_runs_insert ON accounting.archive_verification_runs
    FOR INSERT TO accounting_app
    WITH CHECK (firm_id = accounting.actor_firm() AND created_by = accounting.actor_user() AND accounting.book_allowed(book_id));
REVOKE ALL ON accounting.archive_verification_runs
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.archive_verification_runs TO accounting_app;

-- Guard functions -------------------------------------------------------------
CREATE OR REPLACE FUNCTION accounting.archive_compliance_actor_allowed(target_book TEXT, target_firm TEXT, target_actor TEXT)
RETURNS BOOLEAN
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, accounting, pg_temp
AS $$
    SELECT target_firm IS NOT DISTINCT FROM accounting.actor_firm()
       AND target_actor IS NOT DISTINCT FROM accounting.actor_user()
       AND accounting.book_allowed(target_book)
       AND (accounting.book_review_allowed(target_book)
            OR EXISTS (SELECT 1 FROM accounting.book_duty_roles bdr
                       WHERE bdr.book_id = target_book AND bdr.firm_id = target_firm
                         AND bdr.user_id = target_actor
                         AND bdr.role = 'archive_manager' AND bdr.state = 'active'))
$$;

CREATE OR REPLACE FUNCTION accounting.archive_conversions_guard()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, accounting, pg_temp
AS $$
DECLARE
    p RECORD;
    valid_flag BOOLEAN;
BEGIN
    IF NOT accounting.archive_compliance_actor_allowed(NEW.book_id, NEW.firm_id, NEW.created_by) THEN
        RAISE EXCEPTION 'Current archive compliance actor required' USING ERRCODE='42501';
    END IF;
    SELECT * INTO p FROM accounting.archive_packages WHERE id = NEW.archive_id;
    IF NOT FOUND OR p.book_id IS DISTINCT FROM NEW.book_id OR p.firm_id IS DISTINCT FROM NEW.firm_id
       OR p.company_id IS DISTINCT FROM NEW.company_id THEN
        RAISE EXCEPTION 'Archive conversion must belong to its archive package' USING ERRCODE='42501';
    END IF;
    PERFORM accounting.lock_company_write(p.firm_id, p.company_id);
    valid_flag := COALESCE((NEW.validation_json::jsonb ->> 'valid')::boolean, false);
    IF NEW.source_manifest_sha256 IS DISTINCT FROM p.manifest_sha256
       OR NEW.output_size IS DISTINCT FROM octet_length(NEW.output_bytes)
       OR encode(sha256(NEW.output_bytes), 'hex') IS DISTINCT FROM NEW.output_sha256
       OR NOT valid_flag THEN
        RAISE EXCEPTION 'Archive conversion must match archive manifest and validation' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION accounting.archive_signatures_guard()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, accounting, pg_temp
AS $$
DECLARE
    p RECORD;
    target_ok BOOLEAN;
    payload JSONB;
BEGIN
    IF NOT accounting.archive_compliance_actor_allowed(NEW.book_id, NEW.firm_id, NEW.created_by) THEN
        RAISE EXCEPTION 'Current archive compliance actor required' USING ERRCODE='42501';
    END IF;
    SELECT * INTO p FROM accounting.archive_packages WHERE id = NEW.archive_id;
    IF NOT FOUND OR p.book_id IS DISTINCT FROM NEW.book_id OR p.firm_id IS DISTINCT FROM NEW.firm_id
       OR p.company_id IS DISTINCT FROM NEW.company_id THEN
        RAISE EXCEPTION 'Archive signature must belong to its archive package' USING ERRCODE='42501';
    END IF;
    PERFORM accounting.lock_company_write(p.firm_id, p.company_id);
    IF NEW.target_type = 'manifest' THEN
        target_ok := NEW.target_id IS NOT DISTINCT FROM p.id
            AND NEW.target_sha256 IS NOT DISTINCT FROM p.manifest_sha256;
    ELSE
        SELECT EXISTS (
            SELECT 1 FROM accounting.archive_conversions c
            WHERE c.id = NEW.target_id AND c.archive_id = p.id
              AND c.book_id = NEW.book_id AND c.firm_id = NEW.firm_id
              AND c.company_id = NEW.company_id AND c.output_sha256 = NEW.target_sha256
        ) INTO target_ok;
    END IF;
    IF NOT target_ok THEN
        RAISE EXCEPTION 'Archive signature target must match archive or conversion' USING ERRCODE='23514';
    END IF;
    payload := NEW.payload_json::jsonb;
    IF payload->>'purpose' IS DISTINCT FROM 'nexus-archive-signature-v1'
       OR payload->>'archive_id' IS DISTINCT FROM NEW.archive_id
       OR payload->>'archive_no' IS DISTINCT FROM p.archive_no
       OR payload->>'manifest_sha256' IS DISTINCT FROM p.manifest_sha256
       OR payload->>'target_type' IS DISTINCT FROM NEW.target_type
       OR payload->>'target_id' IS DISTINCT FROM NEW.target_id
       OR payload->>'target_sha256' IS DISTINCT FROM NEW.target_sha256
       OR encode(sha256(convert_to(NEW.payload_json, 'UTF8')), 'hex') IS DISTINCT FROM NEW.payload_sha256 THEN
        RAISE EXCEPTION 'Archive signature payload must bind archive and target' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION accounting.archive_timestamps_guard()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, accounting, pg_temp
AS $$
DECLARE
    p RECORD;
    target_ok BOOLEAN;
    token JSONB;
BEGIN
    IF NOT accounting.archive_compliance_actor_allowed(NEW.book_id, NEW.firm_id, NEW.created_by) THEN
        RAISE EXCEPTION 'Current archive compliance actor required' USING ERRCODE='42501';
    END IF;
    SELECT * INTO p FROM accounting.archive_packages WHERE id = NEW.archive_id;
    IF NOT FOUND OR p.book_id IS DISTINCT FROM NEW.book_id OR p.firm_id IS DISTINCT FROM NEW.firm_id
       OR p.company_id IS DISTINCT FROM NEW.company_id THEN
        RAISE EXCEPTION 'Archive timestamp must belong to its archive package' USING ERRCODE='42501';
    END IF;
    PERFORM accounting.lock_company_write(p.firm_id, p.company_id);
    IF NEW.target_type = 'manifest' THEN
        target_ok := NEW.target_id IS NOT DISTINCT FROM p.id
            AND NEW.target_sha256 IS NOT DISTINCT FROM p.manifest_sha256;
    ELSE
        SELECT EXISTS (
            SELECT 1 FROM accounting.archive_conversions c
            WHERE c.id = NEW.target_id AND c.archive_id = p.id
              AND c.book_id = NEW.book_id AND c.firm_id = NEW.firm_id
              AND c.company_id = NEW.company_id AND c.output_sha256 = NEW.target_sha256
        ) INTO target_ok;
    END IF;
    IF NOT target_ok THEN
        RAISE EXCEPTION 'Archive timestamp target must match archive or conversion' USING ERRCODE='23514';
    END IF;
    token := NEW.token_json::jsonb;
    IF token->>'version' IS DISTINCT FROM NEW.token_format
       OR token->>'hash_algorithm' IS DISTINCT FROM 'sha256'
       OR token->>'message_imprint' IS DISTINCT FROM NEW.message_imprint
       OR token->>'serial_number' IS DISTINCT FROM NEW.tsa_serial
       OR token->>'gen_time' IS DISTINCT FROM NEW.gen_time
       OR NEW.message_imprint IS DISTINCT FROM NEW.target_sha256
       OR encode(sha256(convert_to(NEW.token_json, 'UTF8')), 'hex') IS DISTINCT FROM NEW.token_sha256 THEN
        RAISE EXCEPTION 'Archive timestamp token differs from binding columns' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION accounting.archive_verification_runs_guard()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, accounting, pg_temp
AS $$
DECLARE
    p RECORD;
BEGIN
    IF NOT accounting.archive_compliance_actor_allowed(NEW.book_id, NEW.firm_id, NEW.created_by) THEN
        RAISE EXCEPTION 'Current archive compliance actor required' USING ERRCODE='42501';
    END IF;
    SELECT * INTO p FROM accounting.archive_packages WHERE id = NEW.archive_id;
    IF NOT FOUND OR p.book_id IS DISTINCT FROM NEW.book_id OR p.firm_id IS DISTINCT FROM NEW.firm_id
       OR p.company_id IS DISTINCT FROM NEW.company_id THEN
        RAISE EXCEPTION 'Archive verification must belong to its archive package' USING ERRCODE='42501';
    END IF;
    PERFORM accounting.lock_company_write(p.firm_id, p.company_id);
    IF NEW.conversion_count IS DISTINCT FROM (SELECT COUNT(*) FROM accounting.archive_conversions WHERE archive_id = NEW.archive_id)
       OR NEW.signature_count IS DISTINCT FROM (SELECT COUNT(*) FROM accounting.archive_signatures WHERE archive_id = NEW.archive_id)
       OR NEW.timestamp_count IS DISTINCT FROM (SELECT COUNT(*) FROM accounting.archive_timestamps WHERE archive_id = NEW.archive_id) THEN
        RAISE EXCEPTION 'Archive verification counts must match stored evidence' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION accounting.archive_compliance_immutable()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, accounting, pg_temp
AS $$
BEGIN
    RAISE EXCEPTION 'Archive compliance records are append-only' USING ERRCODE='55000';
END;
$$;

REVOKE ALL ON FUNCTION accounting.archive_compliance_actor_allowed(TEXT, TEXT, TEXT) FROM PUBLIC;
REVOKE ALL ON FUNCTION accounting.archive_conversions_guard() FROM PUBLIC;
REVOKE ALL ON FUNCTION accounting.archive_signatures_guard() FROM PUBLIC;
REVOKE ALL ON FUNCTION accounting.archive_timestamps_guard() FROM PUBLIC;
REVOKE ALL ON FUNCTION accounting.archive_verification_runs_guard() FROM PUBLIC;
REVOKE ALL ON FUNCTION accounting.archive_compliance_immutable() FROM PUBLIC;

-- Triggers: conversions -------------------------------------------------------
DROP TRIGGER IF EXISTS archive_conversions_insert_guard_trg ON accounting.archive_conversions;
CREATE TRIGGER archive_conversions_insert_guard_trg
    BEFORE INSERT ON accounting.archive_conversions
    FOR EACH ROW EXECUTE FUNCTION accounting.archive_conversions_guard();
DROP TRIGGER IF EXISTS archive_conversions_company_write ON accounting.archive_conversions;
CREATE TRIGGER archive_conversions_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.archive_conversions
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
DROP TRIGGER IF EXISTS archive_conversions_immutable ON accounting.archive_conversions;
CREATE TRIGGER archive_conversions_immutable
    BEFORE UPDATE OR DELETE ON accounting.archive_conversions
    FOR EACH ROW EXECUTE FUNCTION accounting.archive_compliance_immutable();

-- Triggers: signatures --------------------------------------------------------
DROP TRIGGER IF EXISTS archive_signatures_insert_guard_trg ON accounting.archive_signatures;
CREATE TRIGGER archive_signatures_insert_guard_trg
    BEFORE INSERT ON accounting.archive_signatures
    FOR EACH ROW EXECUTE FUNCTION accounting.archive_signatures_guard();
DROP TRIGGER IF EXISTS archive_signatures_company_write ON accounting.archive_signatures;
CREATE TRIGGER archive_signatures_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.archive_signatures
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
DROP TRIGGER IF EXISTS archive_signatures_immutable ON accounting.archive_signatures;
CREATE TRIGGER archive_signatures_immutable
    BEFORE UPDATE OR DELETE ON accounting.archive_signatures
    FOR EACH ROW EXECUTE FUNCTION accounting.archive_compliance_immutable();

-- Triggers: timestamps --------------------------------------------------------
DROP TRIGGER IF EXISTS archive_timestamps_insert_guard_trg ON accounting.archive_timestamps;
CREATE TRIGGER archive_timestamps_insert_guard_trg
    BEFORE INSERT ON accounting.archive_timestamps
    FOR EACH ROW EXECUTE FUNCTION accounting.archive_timestamps_guard();
DROP TRIGGER IF EXISTS archive_timestamps_company_write ON accounting.archive_timestamps;
CREATE TRIGGER archive_timestamps_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.archive_timestamps
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
DROP TRIGGER IF EXISTS archive_timestamps_immutable ON accounting.archive_timestamps;
CREATE TRIGGER archive_timestamps_immutable
    BEFORE UPDATE OR DELETE ON accounting.archive_timestamps
    FOR EACH ROW EXECUTE FUNCTION accounting.archive_compliance_immutable();

-- Triggers: verification runs -------------------------------------------------
DROP TRIGGER IF EXISTS archive_verification_runs_insert_guard_trg ON accounting.archive_verification_runs;
CREATE TRIGGER archive_verification_runs_insert_guard_trg
    BEFORE INSERT ON accounting.archive_verification_runs
    FOR EACH ROW EXECUTE FUNCTION accounting.archive_verification_runs_guard();
DROP TRIGGER IF EXISTS archive_verification_runs_company_write ON accounting.archive_verification_runs;
CREATE TRIGGER archive_verification_runs_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.archive_verification_runs
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
DROP TRIGGER IF EXISTS archive_verification_runs_immutable ON accounting.archive_verification_runs;
CREATE TRIGGER archive_verification_runs_immutable
    BEFORE UPDATE OR DELETE ON accounting.archive_verification_runs
    FOR EACH ROW EXECUTE FUNCTION accounting.archive_compliance_immutable();
