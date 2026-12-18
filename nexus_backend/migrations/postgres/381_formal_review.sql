-- compatibility: incremental
-- Future account revisions must not invalidate a prior period setup or its in-flight receipt.
CREATE OR REPLACE FUNCTION accounting.book_setup_basis(target TEXT) RETURNS TEXT
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,accounting,pg_temp AS $$
 SELECT encode(sha256(convert_to(jsonb_build_array(
 b.firm_id,b.company_id,b.id,b.period,p.ledger_id,
 (SELECT jsonb_agg(to_jsonb(a) ORDER BY a.id) FROM accounting.accounting_policies a
    WHERE a.ledger_id=p.ledger_id AND a.status='active' AND a.effective_from<=b.period AND (a.effective_to IS NULL OR a.effective_to>=b.period)),
 (SELECT jsonb_agg(jsonb_build_array(ob.package_version_id,ob.snapshot_fingerprint,v.status,v.config_fingerprint) ORDER BY ob.id)
    FROM accounting.opening_bindings ob JOIN accounting.opening_package_versions v ON v.id=ob.package_version_id
    WHERE ob.book_id=b.id AND ob.ledger_id=p.ledger_id AND ob.status='active'),
 (SELECT jsonb_agg(jsonb_build_array(a.id,v.version,a.status,v.id,v.is_leaf,v.status,v.effective_from,v.effective_to,v.auxiliary_requirements) ORDER BY a.id)
    FROM accounting.ledger_accounts a JOIN accounting.ledger_account_versions v ON v.account_id=a.id AND v.version=(
        SELECT MAX(av.version) FROM accounting.ledger_account_versions av
        WHERE av.account_id=a.id AND av.effective_from<=b.period)
    WHERE a.ledger_id=p.ledger_id),
 (SELECT jsonb_agg(jsonb_build_array(m.book_account_code,m.account_id,m.account_version,c.version,c.active,c.auxiliary_requirements) ORDER BY m.book_account_code)
    FROM accounting.ledger_account_mappings m JOIN accounting.accounts c ON c.book_id=m.book_id AND c.code=m.book_account_code
    WHERE m.book_id=b.id AND m.ledger_id=p.ledger_id),
 (SELECT jsonb_build_array(s.authority,s.version) FROM accounting.ledger_authority_settings s
    WHERE s.company_id=b.company_id AND s.firm_id=b.firm_id),
 (SELECT jsonb_build_array(t.id,t.version,t.authority_mode,t.fingerprint) FROM accounting.tax_pilot_profiles t
    WHERE t.company_id=b.company_id AND t.status='confirmed' ORDER BY t.version DESC LIMIT 1)
 )::text,'UTF8')),'hex')
 FROM accounting.books b JOIN accounting.ledger_periods p ON p.book_id=b.id AND p.company_id=b.company_id AND p.firm_id=b.firm_id
 WHERE b.id=target AND b.firm_id=accounting.actor_firm() AND accounting.actor_active() AND accounting.book_allowed(target)
$$;
REVOKE ALL ON FUNCTION accounting.book_setup_basis(TEXT) FROM PUBLIC,accounting_system,accounting_worker,accounting_projection;
GRANT EXECUTE ON FUNCTION accounting.book_setup_basis(TEXT) TO accounting_app;
CREATE INDEX audit_draft_posting_review_idx ON accounting.audit_events(book_id,object_id,id DESC)
 WHERE action IN ('draft.approve','draft.posting.recheck');
