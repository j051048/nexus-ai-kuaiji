-- compatibility: incremental
-- H3 电子签章/CA 接入点、时间戳验签与 PDF/A、OFD 归档合规：
-- 转换产物、签章证据、时间戳证据与验证运行记录只增、不可改、不可删。
-- 不包含真实 CA 签发、真实可信时间戳服务、真实电子印章或证书撤销检查；
-- 联邦信任锚只来自部署环境变量。真实 PDF/A、OFD 外部验证与长期保存策略见验收文档。
CREATE TABLE IF NOT EXISTS archive_conversions (
    id TEXT PRIMARY KEY,
    archive_id TEXT NOT NULL,
    book_id TEXT NOT NULL,
    firm_id TEXT NOT NULL,
    company_id TEXT NOT NULL,
    format TEXT NOT NULL CHECK (format IN ('pdfa-1b', 'ofd-1')),
    source_manifest_sha256 TEXT NOT NULL CHECK (length(source_manifest_sha256)=64 AND source_manifest_sha256 NOT GLOB '*[^a-f0-9]*'),
    output_sha256 TEXT NOT NULL CHECK (length(output_sha256)=64 AND output_sha256 NOT GLOB '*[^a-f0-9]*'),
    output_size INTEGER NOT NULL CHECK (output_size > 0),
    output_bytes BLOB NOT NULL CHECK (length(output_bytes) = output_size),
    validation_json TEXT NOT NULL CHECK (json_valid(validation_json) AND json_type(validation_json) = 'object' AND length(CAST(validation_json AS BLOB)) <= 200000),
    generated_at TEXT NOT NULL CHECK (length(generated_at) BETWEEN 1 AND 40),
    idempotency_key TEXT NOT NULL CHECK (length(idempotency_key) BETWEEN 1 AND 100),
    request_fingerprint TEXT NOT NULL CHECK (length(request_fingerprint)=64 AND request_fingerprint NOT GLOB '*[^a-f0-9]*'),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    UNIQUE (archive_id, format),
    UNIQUE (book_id, created_by, idempotency_key),
    FOREIGN KEY (archive_id, book_id, firm_id, company_id)
        REFERENCES archive_packages(id, book_id, firm_id, company_id)
);
CREATE INDEX IF NOT EXISTS idx_archive_conversions_archive
    ON archive_conversions(archive_id, format);

CREATE TABLE IF NOT EXISTS archive_signatures (
    id TEXT PRIMARY KEY,
    archive_id TEXT NOT NULL,
    book_id TEXT NOT NULL,
    firm_id TEXT NOT NULL,
    company_id TEXT NOT NULL,
    target_type TEXT NOT NULL CHECK (target_type IN ('manifest', 'conversion')),
    target_id TEXT NOT NULL CHECK (length(target_id) BETWEEN 1 AND 100),
    target_sha256 TEXT NOT NULL CHECK (length(target_sha256)=64 AND target_sha256 NOT GLOB '*[^a-f0-9]*'),
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json) AND json_type(payload_json) = 'object' AND length(CAST(payload_json AS BLOB)) <= 20000),
    payload_sha256 TEXT NOT NULL CHECK (length(payload_sha256)=64 AND payload_sha256 NOT GLOB '*[^a-f0-9]*'),
    algorithm TEXT NOT NULL CHECK (algorithm IN ('rsa-pss-sha256', 'ecdsa-p256-sha256')),
    signature_value BLOB NOT NULL CHECK (length(signature_value) BETWEEN 1 AND 16384),
    certificate_chain_pem TEXT NOT NULL CHECK (length(trim(certificate_chain_pem)) BETWEEN 1 AND 40000),
    signer_subject TEXT NOT NULL CHECK (length(trim(signer_subject)) BETWEEN 1 AND 1000),
    signer_serial TEXT NOT NULL CHECK (length(trim(signer_serial)) BETWEEN 1 AND 200),
    cert_not_before TEXT NOT NULL CHECK (length(cert_not_before) BETWEEN 1 AND 40),
    cert_not_after TEXT NOT NULL CHECK (length(cert_not_after) BETWEEN 1 AND 40),
    verified_at TEXT NOT NULL CHECK (length(verified_at) BETWEEN 1 AND 40),
    verification_json TEXT NOT NULL CHECK (json_valid(verification_json) AND json_type(verification_json) = 'object' AND length(CAST(verification_json AS BLOB)) <= 200000),
    idempotency_key TEXT NOT NULL CHECK (length(idempotency_key) BETWEEN 1 AND 100),
    request_fingerprint TEXT NOT NULL CHECK (length(request_fingerprint)=64 AND request_fingerprint NOT GLOB '*[^a-f0-9]*'),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    UNIQUE (book_id, created_by, idempotency_key),
    FOREIGN KEY (archive_id, book_id, firm_id, company_id)
        REFERENCES archive_packages(id, book_id, firm_id, company_id)
);
CREATE INDEX IF NOT EXISTS idx_archive_signatures_archive
    ON archive_signatures(archive_id, target_type, created_at);

CREATE TABLE IF NOT EXISTS archive_timestamps (
    id TEXT PRIMARY KEY,
    archive_id TEXT NOT NULL,
    book_id TEXT NOT NULL,
    firm_id TEXT NOT NULL,
    company_id TEXT NOT NULL,
    target_type TEXT NOT NULL CHECK (target_type IN ('manifest', 'conversion')),
    target_id TEXT NOT NULL CHECK (length(target_id) BETWEEN 1 AND 100),
    target_sha256 TEXT NOT NULL CHECK (length(target_sha256)=64 AND target_sha256 NOT GLOB '*[^a-f0-9]*'),
    token_format TEXT NOT NULL CHECK (token_format = 'nexus-test-tsa-v1'),
    message_imprint TEXT NOT NULL CHECK (length(message_imprint)=64 AND message_imprint NOT GLOB '*[^a-f0-9]*'),
    tsa_serial TEXT NOT NULL CHECK (length(trim(tsa_serial)) BETWEEN 1 AND 200),
    gen_time TEXT NOT NULL CHECK (length(gen_time) BETWEEN 1 AND 40),
    token_json TEXT NOT NULL CHECK (json_valid(token_json) AND json_type(token_json) = 'object' AND length(CAST(token_json AS BLOB)) <= 20000),
    token_sha256 TEXT NOT NULL CHECK (length(token_sha256)=64 AND token_sha256 NOT GLOB '*[^a-f0-9]*'),
    algorithm TEXT NOT NULL CHECK (algorithm IN ('rsa-pss-sha256', 'ecdsa-p256-sha256')),
    signature_value BLOB NOT NULL CHECK (length(signature_value) BETWEEN 1 AND 16384),
    certificate_chain_pem TEXT NOT NULL CHECK (length(trim(certificate_chain_pem)) BETWEEN 1 AND 40000),
    tsa_certificate_pem TEXT NOT NULL CHECK (length(trim(tsa_certificate_pem)) BETWEEN 1 AND 10000),
    tsa_subject TEXT NOT NULL CHECK (length(trim(tsa_subject)) BETWEEN 1 AND 1000),
    verification_json TEXT NOT NULL CHECK (json_valid(verification_json) AND json_type(verification_json) = 'object' AND length(CAST(verification_json AS BLOB)) <= 200000),
    idempotency_key TEXT NOT NULL CHECK (length(idempotency_key) BETWEEN 1 AND 100),
    request_fingerprint TEXT NOT NULL CHECK (length(request_fingerprint)=64 AND request_fingerprint NOT GLOB '*[^a-f0-9]*'),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    UNIQUE (book_id, created_by, idempotency_key),
    CHECK (message_imprint = target_sha256),
    FOREIGN KEY (archive_id, book_id, firm_id, company_id)
        REFERENCES archive_packages(id, book_id, firm_id, company_id)
);
CREATE INDEX IF NOT EXISTS idx_archive_timestamps_archive
    ON archive_timestamps(archive_id, target_type, created_at);

CREATE TABLE IF NOT EXISTS archive_verification_runs (
    id TEXT PRIMARY KEY,
    archive_id TEXT NOT NULL,
    book_id TEXT NOT NULL,
    firm_id TEXT NOT NULL,
    company_id TEXT NOT NULL,
    verdict TEXT NOT NULL CHECK (verdict IN ('passed', 'failed')),
    checks_json TEXT NOT NULL CHECK (json_valid(checks_json) AND json_type(checks_json) = 'array' AND length(CAST(checks_json AS BLOB)) <= 200000),
    conversion_count INTEGER NOT NULL CHECK (conversion_count >= 0),
    signature_count INTEGER NOT NULL CHECK (signature_count >= 0),
    timestamp_count INTEGER NOT NULL CHECK (timestamp_count >= 0),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    FOREIGN KEY (archive_id, book_id, firm_id, company_id)
        REFERENCES archive_packages(id, book_id, firm_id, company_id)
);
CREATE INDEX IF NOT EXISTS idx_archive_verification_runs_archive
    ON archive_verification_runs(archive_id, created_at DESC);

-- Insert guards ---------------------------------------------------------------
CREATE TRIGGER IF NOT EXISTS archive_conversions_insert_guard
BEFORE INSERT ON archive_conversions
BEGIN
    SELECT CASE WHEN NEW.created_by IS NOT accounting_actor_user()
        OR NEW.firm_id IS NOT accounting_actor_firm()
        OR NOT EXISTS (SELECT 1 FROM archive_packages p
                       WHERE p.id = NEW.archive_id AND p.book_id = NEW.book_id
                         AND p.firm_id = NEW.firm_id AND p.company_id = NEW.company_id)
        OR (NOT EXISTS (SELECT 1 FROM service_book_user_permissions
                        WHERE book_id = NEW.book_id AND user_id = NEW.created_by AND can_review)
            AND NOT EXISTS (SELECT 1 FROM book_duty_roles
                            WHERE book_id = NEW.book_id AND firm_id = NEW.firm_id
                              AND user_id = NEW.created_by
                              AND role = 'archive_manager' AND state = 'active'))
    THEN RAISE(ABORT, 'Current archive compliance actor and archive package required') END;
    SELECT CASE WHEN NEW.source_manifest_sha256 IS NOT (SELECT p.manifest_sha256 FROM archive_packages p WHERE p.id = NEW.archive_id)
        OR NEW.output_size IS NOT length(NEW.output_bytes)
        OR json_extract(NEW.validation_json, '$.valid') IS NOT 1
    THEN RAISE(ABORT, 'Archive conversion must match archive manifest and validation') END;
END;

CREATE TRIGGER IF NOT EXISTS archive_signatures_insert_guard
BEFORE INSERT ON archive_signatures
BEGIN
    SELECT CASE WHEN NEW.created_by IS NOT accounting_actor_user()
        OR NEW.firm_id IS NOT accounting_actor_firm()
        OR NOT EXISTS (SELECT 1 FROM archive_packages p
                       WHERE p.id = NEW.archive_id AND p.book_id = NEW.book_id
                         AND p.firm_id = NEW.firm_id AND p.company_id = NEW.company_id)
        OR (NOT EXISTS (SELECT 1 FROM service_book_user_permissions
                        WHERE book_id = NEW.book_id AND user_id = NEW.created_by AND can_review)
            AND NOT EXISTS (SELECT 1 FROM book_duty_roles
                            WHERE book_id = NEW.book_id AND firm_id = NEW.firm_id
                              AND user_id = NEW.created_by
                              AND role = 'archive_manager' AND state = 'active'))
    THEN RAISE(ABORT, 'Current archive compliance actor and archive package required') END;
    SELECT CASE WHEN NOT EXISTS (SELECT 1 FROM archive_packages p
        WHERE p.id = NEW.archive_id AND p.book_id = NEW.book_id
          AND ((NEW.target_type = 'manifest' AND NEW.target_id = p.id AND NEW.target_sha256 = p.manifest_sha256)
            OR (NEW.target_type = 'conversion' AND EXISTS (
                    SELECT 1 FROM archive_conversions c
                    WHERE c.id = NEW.target_id AND c.archive_id = p.id
                      AND c.book_id = NEW.book_id AND c.firm_id = NEW.firm_id
                      AND c.company_id = NEW.company_id AND c.output_sha256 = NEW.target_sha256))))
    THEN RAISE(ABORT, 'Archive signature target must match archive or conversion') END;
    SELECT CASE WHEN NOT EXISTS (SELECT 1 FROM archive_packages p
        WHERE p.id = NEW.archive_id
          AND json_extract(NEW.payload_json, '$.purpose') IS 'nexus-archive-signature-v1'
          AND json_extract(NEW.payload_json, '$.archive_id') IS NEW.archive_id
          AND json_extract(NEW.payload_json, '$.archive_no') IS p.archive_no
          AND json_extract(NEW.payload_json, '$.manifest_sha256') IS p.manifest_sha256
          AND json_extract(NEW.payload_json, '$.target_type') IS NEW.target_type
          AND json_extract(NEW.payload_json, '$.target_id') IS NEW.target_id
          AND json_extract(NEW.payload_json, '$.target_sha256') IS NEW.target_sha256)
    THEN RAISE(ABORT, 'Archive signature payload must bind archive and target') END;
END;

CREATE TRIGGER IF NOT EXISTS archive_timestamps_insert_guard
BEFORE INSERT ON archive_timestamps
BEGIN
    SELECT CASE WHEN NEW.created_by IS NOT accounting_actor_user()
        OR NEW.firm_id IS NOT accounting_actor_firm()
        OR NOT EXISTS (SELECT 1 FROM archive_packages p
                       WHERE p.id = NEW.archive_id AND p.book_id = NEW.book_id
                         AND p.firm_id = NEW.firm_id AND p.company_id = NEW.company_id)
        OR (NOT EXISTS (SELECT 1 FROM service_book_user_permissions
                        WHERE book_id = NEW.book_id AND user_id = NEW.created_by AND can_review)
            AND NOT EXISTS (SELECT 1 FROM book_duty_roles
                            WHERE book_id = NEW.book_id AND firm_id = NEW.firm_id
                              AND user_id = NEW.created_by
                              AND role = 'archive_manager' AND state = 'active'))
    THEN RAISE(ABORT, 'Current archive compliance actor and archive package required') END;
    SELECT CASE WHEN NOT EXISTS (SELECT 1 FROM archive_packages p
        WHERE p.id = NEW.archive_id AND p.book_id = NEW.book_id
          AND ((NEW.target_type = 'manifest' AND NEW.target_id = p.id AND NEW.target_sha256 = p.manifest_sha256)
            OR (NEW.target_type = 'conversion' AND EXISTS (
                    SELECT 1 FROM archive_conversions c
                    WHERE c.id = NEW.target_id AND c.archive_id = p.id
                      AND c.book_id = NEW.book_id AND c.firm_id = NEW.firm_id
                      AND c.company_id = NEW.company_id AND c.output_sha256 = NEW.target_sha256))))
    THEN RAISE(ABORT, 'Archive timestamp target must match archive or conversion') END;
    SELECT CASE WHEN json_valid(NEW.token_json) = 0
        OR json_extract(NEW.token_json, '$.version') IS NOT NEW.token_format
        OR json_extract(NEW.token_json, '$.hash_algorithm') IS NOT 'sha256'
        OR json_extract(NEW.token_json, '$.message_imprint') IS NOT NEW.message_imprint
        OR json_extract(NEW.token_json, '$.serial_number') IS NOT NEW.tsa_serial
        OR json_extract(NEW.token_json, '$.gen_time') IS NOT NEW.gen_time
    THEN RAISE(ABORT, 'Archive timestamp token differs from binding columns') END;
END;

CREATE TRIGGER IF NOT EXISTS archive_verification_runs_insert_guard
BEFORE INSERT ON archive_verification_runs
BEGIN
    SELECT CASE WHEN NEW.created_by IS NOT accounting_actor_user()
        OR NEW.firm_id IS NOT accounting_actor_firm()
        OR NOT EXISTS (SELECT 1 FROM archive_packages p
                       WHERE p.id = NEW.archive_id AND p.book_id = NEW.book_id
                         AND p.firm_id = NEW.firm_id AND p.company_id = NEW.company_id)
        OR (NOT EXISTS (SELECT 1 FROM service_book_user_permissions
                        WHERE book_id = NEW.book_id AND user_id = NEW.created_by AND can_review)
            AND NOT EXISTS (SELECT 1 FROM book_duty_roles
                            WHERE book_id = NEW.book_id AND firm_id = NEW.firm_id
                              AND user_id = NEW.created_by
                              AND role = 'archive_manager' AND state = 'active'))
    THEN RAISE(ABORT, 'Current archive compliance actor and archive package required') END;
    SELECT CASE WHEN NEW.conversion_count IS NOT (SELECT COUNT(*) FROM archive_conversions WHERE archive_id = NEW.archive_id)
        OR NEW.signature_count IS NOT (SELECT COUNT(*) FROM archive_signatures WHERE archive_id = NEW.archive_id)
        OR NEW.timestamp_count IS NOT (SELECT COUNT(*) FROM archive_timestamps WHERE archive_id = NEW.archive_id)
    THEN RAISE(ABORT, 'Archive verification counts must match stored evidence') END;
END;

-- Append-only guards ----------------------------------------------------------
CREATE TRIGGER IF NOT EXISTS archive_conversions_no_update
BEFORE UPDATE ON archive_conversions
BEGIN SELECT RAISE(ABORT, 'Archive compliance records are append-only'); END;
CREATE TRIGGER IF NOT EXISTS archive_conversions_no_delete
BEFORE DELETE ON archive_conversions
BEGIN SELECT RAISE(ABORT, 'Archive compliance records are append-only'); END;
CREATE TRIGGER IF NOT EXISTS archive_signatures_no_update
BEFORE UPDATE ON archive_signatures
BEGIN SELECT RAISE(ABORT, 'Archive compliance records are append-only'); END;
CREATE TRIGGER IF NOT EXISTS archive_signatures_no_delete
BEFORE DELETE ON archive_signatures
BEGIN SELECT RAISE(ABORT, 'Archive compliance records are append-only'); END;
CREATE TRIGGER IF NOT EXISTS archive_timestamps_no_update
BEFORE UPDATE ON archive_timestamps
BEGIN SELECT RAISE(ABORT, 'Archive compliance records are append-only'); END;
CREATE TRIGGER IF NOT EXISTS archive_timestamps_no_delete
BEFORE DELETE ON archive_timestamps
BEGIN SELECT RAISE(ABORT, 'Archive compliance records are append-only'); END;
CREATE TRIGGER IF NOT EXISTS archive_verification_runs_no_update
BEFORE UPDATE ON archive_verification_runs
BEGIN SELECT RAISE(ABORT, 'Archive compliance records are append-only'); END;
CREATE TRIGGER IF NOT EXISTS archive_verification_runs_no_delete
BEFORE DELETE ON archive_verification_runs
BEGIN SELECT RAISE(ABORT, 'Archive compliance records are append-only'); END;
