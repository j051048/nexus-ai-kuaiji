-- compatibility: incremental
-- A vacant post must not reactivate legacy exports or broaden delegation.
-- Assignment history is retained. An individual's own grant must still be active.
CREATE OR REPLACE FUNCTION accounting.kernel_goal_allowed(target TEXT, target_goal TEXT)
RETURNS BOOLEAN LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path=pg_catalog,accounting,pg_temp AS $$
DECLARE
 f TEXT:=accounting.actor_firm(); u TEXT:=accounting.actor_user();
 fr TEXT:=accounting.firm_role(f); br TEXT; duties TEXT[]; payments TEXT[]; funding TEXT[];
 managed BOOLEAN; manager BOOLEAN:=accounting.firm_manager(f);
 separated BOOLEAN; delegated BOOLEAN; maker BOOLEAN; reviewer BOOLEAN; archive BOOLEAN;
 voucher BOOLEAN; base_review BOOLEAN; can_review BOOLEAN; explicit_funds BOOLEAN;
BEGIN
 IF target_goal NOT IN ('delivery_blocker','tplus_report','settlement','tplus_receipt')
 OR NOT accounting.book_allowed(target,false) THEN RETURN false; END IF;
 SELECT a.role INTO br FROM accounting.effective_book_access a
 WHERE a.book_id=target AND a.firm_id=f AND a.user_id=u;
 SELECT EXISTS(SELECT 1 FROM accounting.firm_review_controls r
 WHERE r.firm_id=f AND r.management_review_separation) INTO separated;
 SELECT ARRAY(SELECT d.role FROM accounting.book_duty_roles d
 WHERE d.book_id=target AND d.firm_id=f AND d.user_id=u AND d.state='active') INTO duties;
 SELECT ARRAY(SELECT d.role FROM accounting.book_payment_roles d
 WHERE d.book_id=target AND d.firm_id=f AND d.user_id=u AND d.state='active') INTO payments;
 SELECT ARRAY(SELECT d.auth_role FROM accounting.book_funding_authorizations d
 WHERE d.book_id=target AND d.firm_id=f AND d.user_id=u AND d.state='active') INTO funding;
 SELECT EXISTS(SELECT 1 FROM accounting.book_document_voucher_roles d
 WHERE d.book_id=target AND d.firm_id=f AND d.user_id=u AND d.state='active') INTO voucher;
 SELECT EXISTS(SELECT 1 FROM accounting.book_duty_roles d WHERE d.book_id=target
 AND d.firm_id=f AND d.role='archive_manager') INTO managed;
 delegated:=NOT separated AND (NOT managed OR (fr='reviewer' AND br='viewer'
 AND cardinality(duties)+cardinality(payments)+cardinality(funding)=0 AND NOT voucher))
 AND EXISTS(SELECT 1 FROM accounting.book_review_delegations d
 WHERE d.book_id=target AND d.firm_id=f AND d.to_user_id=u AND d.status='active'
 AND d.starts_at::timestamptz<=now() AND d.ends_at::timestamptz>now());
 maker:=duties && ARRAY['accounting_operator','funds_operator','tax_operator'];
 reviewer:=duties && ARRAY['review_supervisor','independent_reviewer'];
 archive:='archive_manager'=ANY(duties);
 base_review:=COALESCE(delegated,false) OR COALESCE(br='reviewer' AND
 fr IN ('owner','admin','reviewer') AND NOT(manager AND separated),false);
 can_review:=(manager AND NOT separated) OR base_review OR
 (reviewer AND (fr IS NULL OR fr='reviewer') AND br='viewer');
 IF (maker AND (reviewer OR base_review OR 'treasury_approver'=ANY(payments)))
 OR (reviewer AND NOT base_review AND br IN ('editor','reviewer'))
 OR (reviewer AND manager AND separated)
 OR ('cashier'=ANY(payments) AND (reviewer OR can_review OR 'treasury_approver'=ANY(payments)))
 OR (archive AND (cardinality(duties)>1 OR cardinality(payments)>0 OR voucher OR base_review
     OR (br='reviewer' AND fr IS NOT NULL) OR (fr IS NOT NULL AND fr NOT IN ('owner','admin','reviewer'))))
 THEN RETURN false; END IF;
 IF can_review THEN RETURN true; END IF;
 IF target_goal='tplus_receipt' THEN RETURN archive; END IF;
 IF target_goal<>'settlement' THEN RETURN false; END IF;
 IF fr='operator' AND 'accounting_operator'=ANY(duties) AND EXISTS(
 SELECT 1 FROM accounting.book_access a WHERE a.firm_id=f AND a.book_id=target
 AND a.user_id=u AND a.role='editor') THEN RETURN true; END IF;
 IF fr IS NOT NULL AND fr NOT IN ('operator','reviewer','admin','owner') THEN RETURN false; END IF;
 SELECT EXISTS(SELECT 1 FROM accounting.book_funding_policies d WHERE d.book_id=target
 AND d.firm_id=f AND d.mode='explicit') INTO explicit_funds;
 IF explicit_funds THEN RETURN 'payment_maker'=ANY(funding); END IF;
 RETURN 'cashier'=ANY(payments) OR 'funds_operator'=ANY(duties);
END $$;
REVOKE ALL ON FUNCTION accounting.kernel_goal_allowed(TEXT,TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION accounting.kernel_goal_allowed(TEXT,TEXT) TO accounting_app;

CREATE OR REPLACE FUNCTION accounting.kernel_receipt_content_allowed(target TEXT)
RETURNS BOOLEAN LANGUAGE sql STABLE SECURITY DEFINER
SET search_path=pg_catalog,accounting,pg_temp AS $$
 SELECT accounting.book_allowed(target,false) AND (
   EXISTS (SELECT 1 FROM accounting.book_duty_roles d
    WHERE d.book_id=target AND d.firm_id=accounting.actor_firm()
    AND d.user_id=accounting.actor_user() AND d.role='archive_manager' AND d.state='active')
   OR (accounting.firm_manager(accounting.actor_firm()) AND NOT EXISTS (
    SELECT 1 FROM accounting.firm_review_controls c
    WHERE c.firm_id=accounting.actor_firm() AND c.management_review_separation))
   OR (accounting.firm_role(accounting.actor_firm())='reviewer' AND EXISTS (
    SELECT 1 FROM accounting.effective_book_access a WHERE a.book_id=target
    AND a.firm_id=accounting.actor_firm() AND a.user_id=accounting.actor_user() AND a.role='reviewer')
    AND NOT EXISTS (SELECT 1 FROM accounting.book_duty_roles d
    WHERE d.book_id=target AND d.firm_id=accounting.actor_firm()
    AND d.role='archive_manager'))
 )
$$;
REVOKE ALL ON FUNCTION accounting.kernel_receipt_content_allowed(TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION accounting.kernel_receipt_content_allowed(TEXT) TO accounting_app;
