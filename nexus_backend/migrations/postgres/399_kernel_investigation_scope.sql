-- compatibility: incremental
-- AKR01/02. Read-only inquiry permissions are separate from journal or export grants.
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
 AND d.firm_id=f AND d.role='archive_manager' AND d.state='active') INTO managed;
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

ALTER POLICY kernel_scope ON accounting.kernel_runs
 USING (actor_id=accounting.actor_user() AND firm_id=accounting.actor_firm()
 AND accounting.kernel_goal_allowed(book_id,goal))
 WITH CHECK (actor_id=accounting.actor_user() AND firm_id=accounting.actor_firm()
 AND accounting.kernel_goal_allowed(book_id,goal) AND EXISTS(
 SELECT 1 FROM accounting.books b WHERE b.id=kernel_runs.book_id AND b.firm_id=kernel_runs.firm_id
 AND b.company_id=kernel_runs.company_id AND b.period=kernel_runs.period));

ALTER POLICY template_scope ON accounting.kernel_templates
 USING(firm_id=accounting.actor_firm() AND accounting.kernel_goal_allowed(book_id,'delivery_blocker'));
ALTER POLICY template_insert ON accounting.kernel_templates
 WITH CHECK(firm_id=accounting.actor_firm() AND proposed_by=accounting.actor_user()
 AND state='pending' AND approved_by IS NULL AND accounting.kernel_goal_allowed(book_id,'delivery_blocker')
 AND EXISTS(SELECT 1 FROM accounting.kernel_runs r WHERE r.id=origin AND r.book_id=kernel_templates.book_id
 AND r.actor_id=proposed_by AND r.state='completed' AND r.goal='delivery_blocker'));
ALTER POLICY template_review ON accounting.kernel_templates
 USING(firm_id=accounting.actor_firm() AND accounting.firm_manager(firm_id)
 AND accounting.kernel_goal_allowed(book_id,'delivery_blocker'))
 WITH CHECK(firm_id=accounting.actor_firm() AND accounting.firm_manager(firm_id)
 AND accounting.kernel_goal_allowed(book_id,'delivery_blocker'));

-- Dispatch locks the one company from the selected queue row, before any row lock.
-- No changes to the dispatcher's existing column-level grants or visibility.
CREATE OR REPLACE FUNCTION accounting.kernel_lock_run(target TEXT) RETURNS VOID
LANGUAGE plpgsql VOLATILE SECURITY INVOKER SET search_path=pg_catalog,accounting,pg_temp AS $$
DECLARE f TEXT; c TEXT;
BEGIN
 SELECT firm_id,company_id INTO STRICT f,c FROM accounting.kernel_runs WHERE id=target;
 IF coalesce(current_setting('app.write_scope_company',true),'')<>'' AND
 (f IS DISTINCT FROM current_setting('app.write_scope_firm',true)
 OR c IS DISTINCT FROM current_setting('app.write_scope_company',true))
 THEN RAISE EXCEPTION 'Company write scope mismatch' USING ERRCODE='42501'; END IF;
 PERFORM set_config('app.write_scope_firm',f,true);
 PERFORM set_config('app.write_scope_company',c,true);
 PERFORM accounting.lock_company_write(f,c);
END $$;
REVOKE ALL ON FUNCTION accounting.kernel_lock_run(TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION accounting.kernel_lock_run(TEXT) TO accounting_worker;

DROP TRIGGER IF EXISTS batch2_company_write_gate ON accounting.kernel_runs;
CREATE TRIGGER batch2_company_write_gate BEFORE INSERT OR UPDATE OR DELETE ON accounting.kernel_runs
 FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
