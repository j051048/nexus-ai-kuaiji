-- compatibility: incremental
-- V2-FIX01 R01/R03：来源核准业务字段与结算业务回执幂等登记（镜像 275）。
SET LOCAL search_path=accounting,pg_catalog;

ALTER TABLE accounting.payment_sources ADD COLUMN IF NOT EXISTS approved_period TEXT NOT NULL DEFAULT '';
ALTER TABLE accounting.payment_orders ADD COLUMN IF NOT EXISTS funding_source_approval TEXT;

CREATE TABLE IF NOT EXISTS accounting.payment_settlement_receipts(
  id TEXT PRIMARY KEY,
  firm_id TEXT NOT NULL,
  company_id TEXT NOT NULL,
  book_id TEXT NOT NULL REFERENCES accounting.books(id),
  source_id TEXT NOT NULL REFERENCES accounting.payment_sources(id),
  order_id TEXT,
  kind TEXT NOT NULL CHECK(kind IN('paid','refund')),
  request_key TEXT NOT NULL,
  receipt_key TEXT NOT NULL,
  request_hash TEXT NOT NULL,
  amount_cents BIGINT NOT NULL CHECK(amount_cents > 0),
  result_json TEXT NOT NULL,
  created_by TEXT NOT NULL REFERENCES accounting.users(id),
  created_at TEXT NOT NULL,
  UNIQUE(book_id, request_key),
  UNIQUE(book_id, kind, receipt_key)
);
CREATE INDEX IF NOT EXISTS payment_settlement_receipts_source
  ON accounting.payment_settlement_receipts(book_id, source_id, kind);

ALTER TABLE accounting.payment_settlement_receipts ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.payment_settlement_receipts FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS payment_settlement_receipts_read ON accounting.payment_settlement_receipts;
CREATE POLICY payment_settlement_receipts_read ON accounting.payment_settlement_receipts
  FOR SELECT TO accounting_app
  USING (firm_id = accounting.actor_firm()
    AND (accounting.book_allowed(book_id) OR accounting.book_payment_member(book_id)));
DROP POLICY IF EXISTS payment_settlement_receipts_insert ON accounting.payment_settlement_receipts;
CREATE POLICY payment_settlement_receipts_insert ON accounting.payment_settlement_receipts
  FOR INSERT TO accounting_app
  WITH CHECK (firm_id = accounting.actor_firm()
    AND (accounting.book_allowed(book_id, true) OR accounting.book_payment_member(book_id))
    AND created_by = accounting.actor_user());

-- 出纳/资金审批人持付款岗位但不一定有账套写权限，结算回写需允许资金岗位成员更新来源。
DROP POLICY IF EXISTS payment_sources_update ON accounting.payment_sources;
CREATE POLICY payment_sources_update ON accounting.payment_sources
  FOR UPDATE TO accounting_app
  USING (firm_id = accounting.actor_firm()
    AND (accounting.book_allowed(book_id, true) OR accounting.book_payment_member(book_id)))
  WITH CHECK (firm_id = accounting.actor_firm()
    AND (accounting.book_allowed(book_id, true) OR accounting.book_payment_member(book_id)));

REVOKE ALL ON accounting.payment_settlement_receipts
  FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.payment_settlement_receipts TO accounting_app;

CREATE OR REPLACE FUNCTION accounting.settlement_receipts_append_only() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION 'settlement receipts are append-only';
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS payment_settlement_receipts_no_update ON accounting.payment_settlement_receipts;
CREATE TRIGGER payment_settlement_receipts_no_update
  BEFORE UPDATE ON accounting.payment_settlement_receipts
  FOR EACH ROW EXECUTE FUNCTION accounting.settlement_receipts_append_only();
DROP TRIGGER IF EXISTS payment_settlement_receipts_no_delete ON accounting.payment_settlement_receipts;
CREATE TRIGGER payment_settlement_receipts_no_delete
  BEFORE DELETE ON accounting.payment_settlement_receipts
  FOR EACH ROW EXECUTE FUNCTION accounting.settlement_receipts_append_only();
