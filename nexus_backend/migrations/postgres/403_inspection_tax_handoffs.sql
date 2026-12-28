-- compatibility: incremental
-- Keep user and grant RLS unchanged. This helper is private to the two
-- read-only functions below, not an application-visible membership directory.
CREATE OR REPLACE FUNCTION accounting.fsc_handoff_staff(target TEXT)
RETURNS TABLE(uid TEXT, display_name TEXT, ledger_role TEXT, duties TEXT[], maker BOOLEAN)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,accounting,pg_temp AS $$
 SELECT u.id,u.name,a.role,
   ARRAY(SELECT d.role FROM accounting.book_duty_roles d
         WHERE d.book_id=b.id AND d.firm_id=b.firm_id AND d.user_id=u.id AND d.state='active'),
   EXISTS(SELECT 1 FROM accounting.book_document_voucher_roles v
          WHERE v.book_id=b.id AND v.firm_id=b.firm_id AND v.user_id=u.id
            AND v.role='voucher_maker' AND v.state='active')
 FROM accounting.books b
 JOIN accounting.firm_clients fc ON fc.company_id=b.company_id AND fc.firm_id=b.firm_id AND fc.status='active'
 JOIN accounting.companies c ON c.id=b.company_id AND c.status='active'
 JOIN accounting.access_all_book_roles a ON a.book_id=b.id AND a.firm_id=b.firm_id
 JOIN accounting.memberships m ON m.user_id=a.user_id AND m.firm_id=a.firm_id
 JOIN accounting.users u ON u.id=m.user_id AND u.active=1
 WHERE b.id=target AND b.firm_id=accounting.actor_firm() AND accounting.actor_active()
   AND ((m.role='reviewer' AND a.role IN ('reviewer','viewer')) OR (m.role='operator' AND a.role='editor'))
   AND (a.role<>'reviewer' OR NOT EXISTS (
       SELECT 1 FROM accounting.book_payment_roles p WHERE p.book_id=b.id AND p.user_id=u.id
       AND p.firm_id=b.firm_id AND p.role='cashier' AND p.state='active'))
$$;
REVOKE ALL ON FUNCTION accounting.fsc_handoff_staff(TEXT) FROM PUBLIC,accounting_app,accounting_worker,accounting_system;

-- The item determines the tenant, book and duty. A non-reviewer may check
-- only the current assignee's continuing eligibility, not enumerate peers.
CREATE OR REPLACE FUNCTION accounting.fsc_inspection_handlers(target_item TEXT)
RETURNS TABLE(user_id TEXT,name TEXT)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,accounting,pg_temp AS $$
 SELECT s.uid,s.display_name
 FROM accounting.exception_pool_items p
 JOIN accounting.books b ON b.id=p.book_id AND b.firm_id=p.firm_id AND b.company_id=p.company_id
 CROSS JOIN LATERAL accounting.fsc_handoff_staff(b.id) s
 WHERE p.id=target_item AND p.firm_id=accounting.actor_firm() AND p.status<>'resolved'
   AND p.merged_into IS NULL AND split_part(p.dedup_key,':',1)='inspection'
   AND accounting.book_allowed(b.id,true)
   AND (accounting.book_review_allowed(b.id) OR p.assignee_id=s.uid)
   AND CASE
    WHEN split_part(p.dedup_key,':',2) IN ('sheetconfirm','close') THEN
      s.ledger_role='reviewer' AND NOT (s.duties && ARRAY['accounting_operator','tax_operator','funds_operator','archive_manager'])
    WHEN split_part(p.dedup_key,':',2) IN ('industry','sheetprepare','materials','followup_bank_intake','followup_auto_draft') THEN
      s.ledger_role='editor' AND 'accounting_operator'=ANY(s.duties)
      AND (split_part(p.dedup_key,':',2)<>'sheetprepare' OR s.maker)
      AND NOT (s.duties && ARRAY['review_supervisor','independent_reviewer','archive_manager'])
    WHEN split_part(p.dedup_key,':',2) IN ('invoice','followup_invoice') THEN
      s.ledger_role='editor' AND 'tax_operator'=ANY(s.duties)
    WHEN split_part(p.dedup_key,':',2) IN ('bank','followup_bank_import') THEN
      s.ledger_role='editor' AND 'funds_operator'=ANY(s.duties)
    WHEN split_part(p.dedup_key,':',2)='tplus' THEN
      s.ledger_role='viewer' AND 'archive_manager'=ANY(s.duties)
    ELSE false END
 ORDER BY s.display_name,s.uid
$$;
REVOKE ALL ON FUNCTION accounting.fsc_inspection_handlers(TEXT) FROM PUBLIC,accounting_worker,accounting_system;
GRANT EXECUTE ON FUNCTION accounting.fsc_inspection_handlers(TEXT) TO accounting_app;

-- Never return reviewer identities to tax clerks. Only current book IDs
-- lacking a distinct verifier are returned. Actual verification remains
-- subject to the independent service-side checks on every write.
CREATE OR REPLACE FUNCTION accounting.fsc_tax_verification_gaps(target TEXT)
RETURNS TABLE(kind TEXT,ref TEXT)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,accounting,pg_temp AS $$
 WITH scoped AS (
   SELECT b.id,b.company_id,b.firm_id,b.period FROM accounting.books b
   WHERE b.id=target AND b.firm_id=accounting.actor_firm() AND accounting.book_allowed(b.id,true)
 ), eligible AS (
   SELECT s.uid FROM scoped b CROSS JOIN LATERAL accounting.fsc_handoff_staff(b.id) s
   WHERE s.ledger_role='reviewer' AND NOT (s.duties && ARRAY['accounting_operator','tax_operator','funds_operator','archive_manager'])
 ), filings AS (
   SELECT f.id,f.created_by,f.external_ref,f.kind FROM scoped b JOIN accounting.tax_filings f
   ON f.book_id=b.id AND f.company_id=b.company_id AND f.firm_id=b.firm_id AND f.period=b.period
   WHERE f.status='filed' AND f.entry_kind<>'void'
    AND NOT EXISTS (SELECT 1 FROM accounting.tax_filings x WHERE x.book_id=b.id AND x.supersedes_id=f.id)
 )
 SELECT 'new'::TEXT,b.id FROM scoped b
 WHERE NOT EXISTS (SELECT 1 FROM eligible e WHERE e.uid<>accounting.actor_user())
 UNION ALL
 SELECT 'filing'::TEXT,f.id FROM filings f
 WHERE NOT EXISTS (SELECT 1 FROM eligible e WHERE e.uid<>accounting.actor_user() AND e.uid<>f.created_by)
 UNION ALL
 SELECT 'receipt'::TEXT,r.id FROM scoped b JOIN accounting.tax_filing_receipts r
 ON r.book_id=b.id AND r.company_id=b.company_id AND r.firm_id=b.firm_id AND r.period=b.period
 WHERE NOT EXISTS (SELECT 1 FROM eligible e WHERE e.uid<>r.created_by
   AND (r.receipt_type<>'filing' OR NOT EXISTS (SELECT 1 FROM filings f
     WHERE f.external_ref=r.external_ref AND f.kind=r.tax_kind AND f.created_by=e.uid)))
$$;
REVOKE ALL ON FUNCTION accounting.fsc_tax_verification_gaps(TEXT) FROM PUBLIC,accounting_worker,accounting_system;
GRANT EXECUTE ON FUNCTION accounting.fsc_tax_verification_gaps(TEXT) TO accounting_app;
