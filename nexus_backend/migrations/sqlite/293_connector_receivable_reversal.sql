-- compatibility: incremental
-- Only a posted, reviewed source document and its explicit connector link can
-- retire the originating AR item. A reversal is never a payment allocation.
CREATE INDEX IF NOT EXISTS idx_connector_ar_item ON connector_record_links(book_id,entity_id,record_id)
 WHERE channel='chuguan_receivable' AND engine='subledger' AND status='linked';

CREATE VIEW IF NOT EXISTS c01_income_receivables AS
 SELECT i.id AS item_id,i.book_id,v.id AS voucher_id,d.document_id,s.record_id,r.voucher_date AS reversed_on
 FROM subledger_items i
 JOIN connector_record_links l ON l.book_id=i.book_id AND l.entity_id=i.id
  AND l.firm_id=i.firm_id AND l.company_id=i.company_id AND l.channel='chuguan_receivable'
  AND l.engine='subledger' AND l.entity_type='subledger_item' AND l.status='linked'
 JOIN connector_record_links s ON s.book_id=i.book_id AND s.record_id=l.record_id
  AND s.firm_id=i.firm_id AND s.company_id=i.company_id AND s.channel=l.channel
  AND s.engine='receivable_register' AND s.entity_type='income_confirmation' AND s.status='linked'
 JOIN accounting_document_vouchers d ON d.book_id=i.book_id AND d.document_id=s.entity_id
  AND d.kind='generation' AND d.voucher_id=i.source_id
 JOIN vouchers v ON v.book_id=i.book_id AND v.id=d.voucher_id AND v.review_request_id=d.review_request_id
  AND v.review_mode='independent' AND v.review_maker_id<>v.review_reviewer_id
 LEFT JOIN vouchers r ON r.book_id=i.book_id AND r.reversal_of=v.id AND r.relation_kind='reversal'
 WHERE i.kind='receivable' AND i.source_kind='voucher';

DROP VIEW IF EXISTS c01_item_residuals;
CREATE VIEW IF NOT EXISTS c01_item_residuals AS
 SELECT i.id,i.book_id,
  CASE WHEN EXISTS (SELECT 1 FROM c01_income_receivables x
   WHERE x.item_id=i.id AND x.book_id=i.book_id AND x.reversed_on IS NOT NULL)
   THEN 0 ELSE i.amount_cents END
  -COALESCE((SELECT SUM(a.amount_cents) FROM subledger_allocations a
   WHERE a.item_id=i.id AND NOT EXISTS (SELECT 1 FROM subledger_allocation_reversals r
    WHERE r.allocation_id=a.id)),0) AS cents
 FROM subledger_items i WHERE i.status IN ('open','partial','settled');

CREATE TRIGGER IF NOT EXISTS income_allocation_guard BEFORE INSERT ON subledger_allocations
 WHEN EXISTS (SELECT 1 FROM c01_income_receivables x
  WHERE x.item_id=NEW.item_id AND x.reversed_on IS NOT NULL)
BEGIN
 SELECT RAISE(ABORT,'Income reversal conflicts with allocation');
END;
CREATE TRIGGER IF NOT EXISTS income_reversal_guard BEFORE INSERT ON vouchers
 WHEN NEW.relation_kind='reversal' AND EXISTS (
  SELECT 1 FROM c01_income_receivables x
  JOIN subledger_allocations a ON a.item_id=x.item_id
  WHERE x.voucher_id=NEW.reversal_of AND NOT EXISTS (
   SELECT 1 FROM subledger_allocation_reversals r WHERE r.allocation_id=a.id))
BEGIN
 SELECT RAISE(ABORT,'Income reversal conflicts with allocation');
END;
