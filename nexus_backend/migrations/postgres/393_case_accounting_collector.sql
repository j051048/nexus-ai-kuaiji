-- compatibility: incremental
-- T78: use existing redacted collector channel. Assignment never grants review.
CREATE OR REPLACE FUNCTION accounting.case_collector(target_case TEXT) RETURNS BOOLEAN
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,accounting,pg_temp AS $$
 SELECT EXISTS(
   SELECT 1 FROM accounting.case_tasks t
   WHERE t.id=target_case AND t.firm_id=accounting.actor_firm() AND t.kind='exception'
     AND t.event_id IS NULL AND t.assignee_id=accounting.actor_user()
     AND accounting.book_allowed(t.book_id,true)
     AND (accounting.business_finance(t.firm_id,t.company_id) OR EXISTS(
       SELECT 1 FROM accounting.book_duty_roles d
       JOIN accounting.memberships m ON m.firm_id=d.firm_id AND m.user_id=d.user_id
       JOIN accounting.access_all_book_roles a ON a.firm_id=d.firm_id
         AND a.book_id=d.book_id AND a.user_id=d.user_id
       WHERE d.firm_id=t.firm_id AND d.book_id=t.book_id AND d.user_id=t.assignee_id
         AND d.state='active' AND d.role='accounting_operator'
         AND m.role='operator' AND a.role IN ('editor','reviewer'))))
$$;

CREATE OR REPLACE FUNCTION accounting.case_visible(target_case TEXT) RETURNS BOOLEAN
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,accounting,pg_temp AS $$
 SELECT accounting.case_manage(target_case) OR accounting.case_recipient(target_case)
   OR accounting.case_collector(target_case)
$$;

CREATE OR REPLACE FUNCTION accounting.case_assignee_allowed(target_case TEXT,target_user TEXT) RETURNS BOOLEAN
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,accounting,pg_temp AS $$
 WITH target AS(
  SELECT t.*,COALESCE(t.book_id,bm.book_id) AS current_book FROM accounting.case_tasks t
   LEFT JOIN accounting.business_mappings bm ON bm.event_id=t.event_id WHERE t.id=target_case
 ), candidate AS(
  SELECT t.firm_id,t.event_id,t.kind,t.current_book,u.id AS user_id,
   (SELECT m.role FROM accounting.memberships m WHERE m.firm_id=t.firm_id AND m.user_id=u.id) AS firm_role,
   (SELECT cm.role FROM accounting.company_memberships cm WHERE cm.company_id=t.company_id AND cm.user_id=u.id) AS company_role,
   (SELECT a.role FROM accounting.access_all_book_roles a WHERE a.book_id=t.current_book AND a.firm_id=t.firm_id AND a.user_id=u.id) AS book_role,
   (SELECT e.applicant_id FROM accounting.business_events e WHERE e.id=t.event_id) AS applicant_id
  FROM target t JOIN accounting.users u ON u.id=target_user AND u.active=1
 )
 SELECT accounting.case_manage(target_case) AND EXISTS(SELECT 1 FROM candidate c WHERE
  (c.event_id IS NOT NULL AND c.company_role='finance' AND c.applicant_id<>c.user_id)
  OR (c.current_book IS NOT NULL AND (c.firm_role IN ('owner','admin') OR
   (c.book_role='reviewer' AND (c.firm_role='reviewer' OR (c.firm_role IS NULL AND c.company_role='finance')))))
  OR (c.event_id IS NULL AND c.kind='exception' AND c.firm_id=accounting.actor_firm()
   AND (c.company_role='finance' OR (c.firm_role='operator' AND EXISTS(
    SELECT 1 FROM accounting.book_duty_roles d WHERE d.firm_id=c.firm_id AND d.book_id=c.current_book
      AND d.user_id=c.user_id AND d.state='active' AND d.role='accounting_operator')))
   AND c.book_role IN ('editor','reviewer')
   AND (c.firm_role IS NULL OR c.firm_role IN ('owner','admin','operator','reviewer')))
 )
$$;
