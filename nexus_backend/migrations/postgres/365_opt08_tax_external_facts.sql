-- compatibility: incremental
-- OPT08 税务外部事实核验（append-only，镜像 271_opt08_tax_external_facts.sql）。
-- 本地确认不等同于外部申报；核验记录只能追加，不得修改或删除，撤销/改判以新行 supersede。
SET LOCAL search_path=accounting,pg_catalog;

CREATE TABLE IF NOT EXISTS accounting.tax_external_verifications (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    period TEXT NOT NULL CHECK (char_length(period) = 7),
    target_kind TEXT NOT NULL CHECK (target_kind IN ('filing_receipt','payment_receipt','payment_fund')),
    return_id TEXT NOT NULL REFERENCES accounting.tax_return_runs(id),
    receipt_id TEXT NOT NULL REFERENCES accounting.tax_filing_receipts(id),
    receipt_type TEXT NOT NULL CHECK (receipt_type IN ('filing','payment')),
    bank_line_id TEXT REFERENCES accounting.bank_statement_lines(id),
    return_version_no INTEGER NOT NULL CHECK (return_version_no >= 1),
    return_fingerprint TEXT NOT NULL CHECK (char_length(return_fingerprint) = 64),
    receipt_amount_cents BIGINT NOT NULL CHECK (receipt_amount_cents >= 0),
    amount_cents BIGINT NOT NULL CHECK (amount_cents >= 0),
    return_total_cents BIGINT NOT NULL CHECK (return_total_cents >= 0),
    decision TEXT NOT NULL CHECK (decision IN ('verified','rejected','revoked')),
    checks_json TEXT NOT NULL DEFAULT '[]' CHECK (char_length(checks_json) <= 20000),
    failed_json TEXT NOT NULL DEFAULT '[]' CHECK (char_length(failed_json) <= 20000),
    note TEXT NOT NULL DEFAULT '' CHECK (char_length(note) <= 500),
    supersedes_id TEXT REFERENCES accounting.tax_external_verifications(id),
    verified_by TEXT NOT NULL REFERENCES accounting.users(id),
    verified_at TEXT NOT NULL,
    CHECK (
        (target_kind = 'filing_receipt' AND receipt_type = 'filing' AND bank_line_id IS NULL)
        OR (target_kind = 'payment_receipt' AND receipt_type = 'payment' AND bank_line_id IS NULL)
        OR (target_kind = 'payment_fund' AND receipt_type = 'payment' AND bank_line_id IS NOT NULL)
    ),
    CHECK (decision <> 'revoked' OR char_length(note) >= 3),
    CHECK (decision <> 'verified' OR failed_json = '[]'),
    CHECK (supersedes_id IS NULL OR supersedes_id <> id)
);
CREATE INDEX IF NOT EXISTS idx_tax_external_verifications_scope
    ON accounting.tax_external_verifications (book_id, period, target_kind, receipt_id);
CREATE INDEX IF NOT EXISTS idx_tax_external_verifications_return
    ON accounting.tax_external_verifications (return_id, return_version_no, target_kind);
CREATE INDEX IF NOT EXISTS idx_tax_external_verifications_bank_line
    ON accounting.tax_external_verifications (bank_line_id, decision);

CREATE OR REPLACE FUNCTION accounting.tax_external_verifications_append_only()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '税务外部事实核验记录只能追加，不得修改或删除' USING ERRCODE='23514';
END;
$$;
REVOKE ALL ON FUNCTION accounting.tax_external_verifications_append_only() FROM PUBLIC;

DROP TRIGGER IF EXISTS tax_external_verifications_no_update ON accounting.tax_external_verifications;
CREATE TRIGGER tax_external_verifications_no_update
    BEFORE UPDATE OR DELETE ON accounting.tax_external_verifications
    FOR EACH ROW EXECUTE FUNCTION accounting.tax_external_verifications_append_only();

-- 租户隔离与最小权限：仅允许读取与追加，不授予 UPDATE/DELETE（与禁改删触发器一致）。
ALTER TABLE accounting.tax_external_verifications ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.tax_external_verifications FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS tax_external_verifications_read ON accounting.tax_external_verifications;
CREATE POLICY tax_external_verifications_read ON accounting.tax_external_verifications
    FOR SELECT TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id));
DROP POLICY IF EXISTS tax_external_verifications_insert ON accounting.tax_external_verifications;
CREATE POLICY tax_external_verifications_insert ON accounting.tax_external_verifications
    FOR INSERT TO accounting_app
    WITH CHECK (firm_id = accounting.actor_firm()
        AND accounting.book_allowed(book_id, true)
        AND verified_by = accounting.actor_user());

REVOKE ALL ON accounting.tax_external_verifications
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.tax_external_verifications TO accounting_app;
