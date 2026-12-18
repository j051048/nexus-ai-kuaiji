-- compatibility: incremental
-- OPT 金额一致性：354/359 新建台账中部分 *_cents 列仍为 32 位 INTEGER，
-- 与金额上限（例如 1e12 分）及「*_cents 一律 BIGINT」的金额类型契约不符。
-- 仅前向拓宽列类型，不改数据、约束及历史迁移字节。
SET LOCAL search_path=accounting,pg_catalog;

ALTER TABLE accounting.stamp_duty_contracts
    ALTER COLUMN amount_cents TYPE BIGINT;
ALTER TABLE accounting.stamp_duty_runs
    ALTER COLUMN total_cents TYPE BIGINT;
ALTER TABLE accounting.stamp_duty_filings
    ALTER COLUMN amount_cents TYPE BIGINT;
ALTER TABLE accounting.stamp_duty_reconciliations
    ALTER COLUMN filing_total_cents TYPE BIGINT,
    ALTER COLUMN payment_total_cents TYPE BIGINT;
ALTER TABLE accounting.stamp_duty_voucher_links
    ALTER COLUMN total_cents TYPE BIGINT;
ALTER TABLE accounting.group_consolidation_adjustment_lines
    ALTER COLUMN debit_cents TYPE BIGINT,
    ALTER COLUMN credit_cents TYPE BIGINT;
