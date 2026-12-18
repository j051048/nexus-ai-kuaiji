-- compatibility: incremental
-- Preserve 221 history and tenant checks. Only the initial, unposted depreciation run may be prepared by B.
CREATE OR REPLACE FUNCTION accounting.periodic_asset_period_guard() RETURNS trigger
 LANGUAGE plpgsql SET search_path=pg_catalog,accounting,pg_temp AS $$
BEGIN
 IF TG_OP='UPDATE' AND (NEW.asset_id,NEW.book_id,NEW.period,NEW.kind,NEW.input_fingerprint)
   IS DISTINCT FROM (OLD.asset_id,OLD.book_id,OLD.period,OLD.kind,OLD.input_fingerprint) THEN
  RAISE EXCEPTION 'Periodic asset run identity is immutable' USING ERRCODE='23514';
 END IF;
 IF NEW.asset_id IS NOT NULL THEN
  IF NOT (accounting.book_review_allowed(NEW.book_id) OR (
   TG_OP='INSERT' AND NEW.status='generated' AND NEW.voucher_id IS NULL
   AND NEW.reconciliation_json IS NULL AND NEW.created_by=accounting.actor_user()
   AND accounting.book_allowed(NEW.book_id,true)
   AND EXISTS (
    SELECT 1 FROM accounting.book_duty_roles d
    JOIN accounting.memberships m ON m.firm_id=d.firm_id AND m.user_id=d.user_id AND m.role='operator'
    JOIN accounting.book_access ba ON ba.book_id=d.book_id AND ba.firm_id=d.firm_id AND ba.user_id=d.user_id AND ba.role='editor'
    JOIN accounting.periods p ON p.book_id=d.book_id AND p.period=NEW.period AND p.status='open'
    WHERE d.book_id=NEW.book_id AND d.firm_id=accounting.actor_firm()
     AND d.user_id=accounting.actor_user() AND d.role='accounting_operator' AND d.state='active'
     AND NOT EXISTS(SELECT 1 FROM accounting.internal_period_locks l WHERE l.book_id=d.book_id AND l.period=NEW.period)
   ))) OR NOT accounting.asset_history_allowed(NEW.asset_id,NEW.book_id) OR NOT EXISTS(
   SELECT 1 FROM accounting.periodic_assets a
   JOIN accounting.ledger_periods origin ON origin.book_id=a.book_id
   JOIN accounting.ledger_periods target ON target.book_id=NEW.book_id
   WHERE a.id=NEW.asset_id AND a.kind=NEW.kind AND a.status='active'
    AND origin.ledger_id=target.ledger_id AND origin.company_id=target.company_id
    AND origin.firm_id=target.firm_id AND origin.period<=target.period AND target.period=NEW.period
    AND accounting.book_allowed(a.book_id)
  ) THEN RAISE EXCEPTION 'Invalid asset period or review scope' USING ERRCODE='23514'; END IF;
  IF TG_OP='INSERT' AND EXISTS(SELECT 1 FROM accounting.periodic_runs r WHERE r.asset_id=NEW.asset_id
    AND r.period<>NEW.period AND r.status<>'void' AND (r.period>NEW.period OR r.status<>'posted')) THEN
   RAISE EXCEPTION 'Unfinished or later asset period exists' USING ERRCODE='23514';
  END IF;
  IF TG_OP='INSERT' AND NEW.reconciliation_json IS NULL AND EXISTS(SELECT 1 FROM accounting.periodic_runs r JOIN accounting.vouchers v
    ON v.reversal_of=r.voucher_id WHERE r.asset_id=NEW.asset_id AND r.status='posted') THEN
   RAISE EXCEPTION 'Corrected asset history requires reconciliation' USING ERRCODE='23514';
  END IF;
 END IF;
 RETURN NEW;
END $$;
