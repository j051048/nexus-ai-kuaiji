-- compatibility: incremental
-- V2-FIX01 R01/R03：来源核准业务字段与结算业务回执幂等登记。
ALTER TABLE payment_sources ADD COLUMN approved_period TEXT NOT NULL DEFAULT '';
ALTER TABLE payment_orders ADD COLUMN funding_source_approval TEXT;

CREATE TABLE payment_settlement_receipts (
  id TEXT PRIMARY KEY,
  firm_id TEXT NOT NULL,
  company_id TEXT NOT NULL,
  book_id TEXT NOT NULL REFERENCES books(id),
  source_id TEXT NOT NULL REFERENCES payment_sources(id),
  order_id TEXT,
  kind TEXT NOT NULL CHECK (kind IN ('paid', 'refund')),
  request_key TEXT NOT NULL,
  receipt_key TEXT NOT NULL,
  request_hash TEXT NOT NULL,
  amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
  result_json TEXT NOT NULL,
  created_by TEXT NOT NULL REFERENCES users(id),
  created_at TEXT NOT NULL,
  UNIQUE (book_id, request_key),
  UNIQUE (book_id, kind, receipt_key)
);
CREATE INDEX idx_payment_settlement_receipts_source
  ON payment_settlement_receipts (book_id, source_id, kind);

CREATE TRIGGER payment_settlement_receipts_no_update
BEFORE UPDATE ON payment_settlement_receipts
BEGIN
  SELECT RAISE(ABORT, 'settlement receipts are append-only');
END;

CREATE TRIGGER payment_settlement_receipts_no_delete
BEFORE DELETE ON payment_settlement_receipts
BEGIN
  SELECT RAISE(ABORT, 'settlement receipts are append-only');
END;
