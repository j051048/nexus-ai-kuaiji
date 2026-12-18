-- compatibility: incremental
-- The bank status endpoint is never an alternative to independent approval.
CREATE OR REPLACE FUNCTION accounting.payment_approval_identity_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,accounting,pg_temp AS $$
DECLARE
  principal text;
  authorized boolean;
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.status <> 'draft' OR NEW.approver_user_id IS NOT NULL THEN
      RAISE insufficient_privilege USING MESSAGE = 'payment must start as an unapproved draft';
    END IF;
    RETURN NEW;
  END IF;
  IF (NEW.book_id,NEW.company_id,NEW.firm_id,NEW.maker_user_id) IS DISTINCT FROM
     (OLD.book_id,OLD.company_id,OLD.firm_id,OLD.maker_user_id) THEN
    RAISE insufficient_privilege USING MESSAGE = 'payment identity is immutable';
  END IF;
  IF NEW.status <> OLD.status AND NOT (
      (OLD.status='draft' AND NEW.status='pending_approval')
      OR (OLD.status='pending_approval' AND NEW.status IN ('draft','approved'))
      OR (OLD.status='approved' AND NEW.status='queued_for_bank')
      OR (OLD.status='queued_for_bank' AND NEW.status='submitted')
      OR (OLD.status='submitted' AND NEW.status IN ('succeeded','failed','bounced','bank_unknown'))
      OR (OLD.status='bank_unknown' AND NEW.status IN ('succeeded','failed','bounced'))
    ) THEN
    RAISE insufficient_privilege USING MESSAGE = 'invalid payment transition';
  END IF;
  IF NEW.status <> 'approved' OR OLD.status = 'approved' THEN
    IF NEW.approver_user_id IS DISTINCT FROM OLD.approver_user_id THEN
      RAISE insufficient_privilege USING MESSAGE = 'payment approval is immutable';
    END IF;
    RETURN NEW;
  END IF;
  principal := accounting.firm_role(NEW.firm_id);
  IF NEW.approver_user_id IS NULL OR NEW.approver_user_id IS DISTINCT FROM accounting.actor_user()
     OR NEW.approver_user_id=NEW.maker_user_id OR NOT accounting.book_allowed(NEW.book_id)
     OR (principal IS NOT NULL AND principal NOT IN ('owner','admin','reviewer'))
     OR (principal IN ('owner','admin') AND EXISTS (
       SELECT 1 FROM accounting.firm_review_controls c
       WHERE c.firm_id=NEW.firm_id AND c.management_review_separation
     )) THEN
    RAISE insufficient_privilege USING MESSAGE = 'independent payment approver required';
  END IF;
  IF EXISTS (SELECT 1 FROM accounting.book_funding_policies
             WHERE book_id=NEW.book_id AND mode='explicit') THEN
    authorized := EXISTS (
      SELECT 1 FROM accounting.book_funding_authorizations
      WHERE book_id=NEW.book_id AND firm_id=NEW.firm_id AND user_id=NEW.approver_user_id
        AND auth_role='payment_approver' AND state='active'
    );
  ELSE
    authorized := accounting.book_payment_role(NEW.book_id,'treasury_approver');
  END IF;
  IF authorized IS NOT TRUE THEN
    RAISE insufficient_privilege USING MESSAGE = 'payment approval role required';
  END IF;
  RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.payment_approval_identity_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS payment_approval_identity ON accounting.payment_orders;
CREATE TRIGGER payment_approval_identity BEFORE INSERT OR UPDATE ON accounting.payment_orders
  FOR EACH ROW EXECUTE FUNCTION accounting.payment_approval_identity_guard();
