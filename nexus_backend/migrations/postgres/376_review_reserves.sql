-- compatibility: incremental
-- Reveal only eligible read-only reserve identities to a book reviewer.
CREATE OR REPLACE FUNCTION accounting.review_reserves(target TEXT)
 RETURNS TABLE(user_id TEXT,name TEXT)
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,accounting,pg_temp AS $$
 SELECT a.user_id,u.name FROM accounting.access_all_book_roles a
 JOIN accounting.users u ON u.id=a.user_id AND u.active=1
 JOIN accounting.memberships m ON m.user_id=a.user_id AND m.firm_id=a.firm_id AND m.role='reviewer'
 WHERE a.firm_id=accounting.actor_firm() AND a.book_id=target AND a.role='viewer'
 AND (
    accounting.book_review_allowed(target)
    OR (accounting.book_allowed(target) AND (a.user_id=accounting.actor_user() OR EXISTS (
      SELECT 1 FROM accounting.book_duty_roles r WHERE r.book_id=target
       AND r.firm_id=a.firm_id AND r.user_id=accounting.actor_user()
       AND r.role='archive_manager' AND r.state='active'
    )) AND EXISTS (
      SELECT 1 FROM accounting.book_review_delegations g
       WHERE g.firm_id=a.firm_id AND g.book_id=target AND g.to_user_id=a.user_id
       AND g.status='active' AND g.starts_at::timestamptz<=now() AND g.ends_at::timestamptz>now()
    ))
 )
 AND NOT EXISTS (SELECT 1 FROM accounting.book_duty_roles d WHERE d.book_id=target AND d.user_id=a.user_id AND d.state='active')
 AND NOT EXISTS (SELECT 1 FROM accounting.book_payment_roles p WHERE p.book_id=target AND p.user_id=a.user_id AND p.state='active')
 AND NOT EXISTS (SELECT 1 FROM accounting.book_document_voucher_roles v WHERE v.book_id=target AND v.user_id=a.user_id AND v.state='active')
 AND NOT EXISTS (SELECT 1 FROM accounting.book_funding_authorizations f WHERE f.book_id=target AND f.user_id=a.user_id AND f.state='active')
 ORDER BY u.name,a.user_id
$$;
REVOKE ALL ON FUNCTION accounting.review_reserves(TEXT) FROM PUBLIC,accounting_worker,accounting_system;
GRANT EXECUTE ON FUNCTION accounting.review_reserves(TEXT) TO accounting_app;
