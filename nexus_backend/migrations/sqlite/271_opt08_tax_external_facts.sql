-- compatibility: incremental
-- OPT08 税务外部事实核验（append-only）：
-- 本地确认（tax_return_runs.status='confirmed'）只代表企业/代理机构在系统内的本地确认，
-- 不等同于已向税务机关申报。外部申报回执、缴款回执与资金流水核验都必须由有权复核人
-- 对人工登记的外部证据逐条核验并留痕；核验记录只能追加，撤销/改判以新行 supersede 旧行，
-- 不得修改或删除历史核验记录。本迁移不改变任何既有表或生产权威设置。
CREATE TABLE IF NOT EXISTS tax_external_verifications (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    period TEXT NOT NULL CHECK (length(period) = 7),
    target_kind TEXT NOT NULL CHECK (target_kind IN ('filing_receipt','payment_receipt','payment_fund')),
    return_id TEXT NOT NULL REFERENCES tax_return_runs(id),
    receipt_id TEXT NOT NULL REFERENCES tax_filing_receipts(id),
    receipt_type TEXT NOT NULL CHECK (receipt_type IN ('filing','payment')),
    bank_line_id TEXT REFERENCES bank_statement_lines(id),
    return_version_no INTEGER NOT NULL CHECK (return_version_no >= 1),
    return_fingerprint TEXT NOT NULL CHECK (length(return_fingerprint) = 64),
    receipt_amount_cents INTEGER NOT NULL CHECK (receipt_amount_cents >= 0),
    amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
    return_total_cents INTEGER NOT NULL CHECK (return_total_cents >= 0),
    decision TEXT NOT NULL CHECK (decision IN ('verified','rejected','revoked')),
    checks_json TEXT NOT NULL DEFAULT '[]' CHECK (length(checks_json) <= 20000),
    failed_json TEXT NOT NULL DEFAULT '[]' CHECK (length(failed_json) <= 20000),
    note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 500),
    supersedes_id TEXT REFERENCES tax_external_verifications(id),
    verified_by TEXT NOT NULL REFERENCES users(id),
    verified_at TEXT NOT NULL,
    CHECK (
        (target_kind = 'filing_receipt' AND receipt_type = 'filing' AND bank_line_id IS NULL)
        OR (target_kind = 'payment_receipt' AND receipt_type = 'payment' AND bank_line_id IS NULL)
        OR (target_kind = 'payment_fund' AND receipt_type = 'payment' AND bank_line_id IS NOT NULL)
    ),
    CHECK (decision <> 'revoked' OR length(note) >= 3),
    CHECK (decision <> 'verified' OR failed_json = '[]'),
    CHECK (supersedes_id IS NULL OR supersedes_id <> id)
);
CREATE INDEX IF NOT EXISTS idx_tax_external_verifications_scope
    ON tax_external_verifications (book_id, period, target_kind, receipt_id);
CREATE INDEX IF NOT EXISTS idx_tax_external_verifications_return
    ON tax_external_verifications (return_id, return_version_no, target_kind);
CREATE INDEX IF NOT EXISTS idx_tax_external_verifications_bank_line
    ON tax_external_verifications (bank_line_id, decision);

CREATE TRIGGER IF NOT EXISTS tax_external_verifications_no_update
BEFORE UPDATE ON tax_external_verifications
BEGIN
    SELECT RAISE(ABORT, '税务外部事实核验记录只能追加，不得修改');
END;

CREATE TRIGGER IF NOT EXISTS tax_external_verifications_no_delete
BEFORE DELETE ON tax_external_verifications
BEGIN
    SELECT RAISE(ABORT, '税务外部事实核验记录只能追加，不得删除');
END;
