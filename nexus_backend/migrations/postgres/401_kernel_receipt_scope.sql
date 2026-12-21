-- compatibility: incremental
-- A reviewer may keep access to the receipt summary after losing export.
-- Keep earlier detail-bearing runs (and child evidence) out of that projection.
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
    AND d.role='archive_manager' AND d.state='active'))
 )
$$;
REVOKE ALL ON FUNCTION accounting.kernel_receipt_content_allowed(TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION accounting.kernel_receipt_content_allowed(TEXT) TO accounting_app;

-- Keep the actor, firm, goal, period and book checks of kernel_scope in force.
CREATE POLICY kernel_receipt_visibility ON accounting.kernel_runs
 AS RESTRICTIVE FOR ALL TO accounting_app
 USING (goal <> 'tplus_receipt' OR
   ((scope_version NOT LIKE 'summary:%') = accounting.kernel_receipt_content_allowed(book_id)));
