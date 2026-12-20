-- compatibility: incremental
CREATE TABLE accounting.book_setup_events (
 book_id TEXT NOT NULL, firm_id TEXT NOT NULL, company_id TEXT NOT NULL, ledger_id TEXT NOT NULL,
 version INTEGER NOT NULL CHECK(version>0), state TEXT NOT NULL CHECK(state IN ('pending','active')),
 config_json TEXT NOT NULL, basis_hash TEXT NOT NULL CHECK(length(basis_hash)=64),
 created_by TEXT NOT NULL REFERENCES accounting.users(id), approved_by TEXT REFERENCES accounting.users(id),
 reason TEXT NOT NULL CHECK(length(trim(reason))>=3), created_at TEXT NOT NULL,
 PRIMARY KEY(book_id,version,state),
 CHECK((state='pending' AND approved_by IS NULL) OR
       (state='active' AND approved_by IS NOT NULL AND approved_by<>created_by)),
 FOREIGN KEY(book_id,firm_id,company_id) REFERENCES accounting.books(id,firm_id,company_id),
 FOREIGN KEY(ledger_id,firm_id,company_id) REFERENCES accounting.ledgers(id,firm_id,company_id)
);
ALTER TABLE accounting.book_setup_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.book_setup_events FORCE ROW LEVEL SECURITY;
REVOKE ALL ON accounting.book_setup_events FROM PUBLIC,accounting_app,accounting_worker;
GRANT SELECT,INSERT ON accounting.book_setup_events TO accounting_app;
CREATE POLICY setup_read ON accounting.book_setup_events FOR SELECT TO accounting_app
 USING (firm_id=accounting.actor_firm() AND accounting.book_allowed(book_id));
CREATE POLICY setup_add ON accounting.book_setup_events FOR INSERT TO accounting_app WITH CHECK (
 firm_id=accounting.actor_firm() AND accounting.book_review_allowed(book_id)
 AND (accounting.firm_manager(firm_id) OR accounting.ledger_manage(ledger_id))
 AND coalesce(approved_by,created_by)=accounting.actor_user());
-- Only expose a digest. Reviewers must not need management access to policy rows.
CREATE OR REPLACE FUNCTION accounting.book_setup_basis(target TEXT) RETURNS TEXT
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,accounting,pg_temp AS $$
 SELECT encode(sha256(convert_to(jsonb_build_array(
 b.firm_id,b.company_id,b.id,b.period,p.ledger_id,
 (SELECT jsonb_agg(to_jsonb(a) ORDER BY a.id) FROM accounting.accounting_policies a
    WHERE a.ledger_id=p.ledger_id AND a.status='active' AND a.effective_from<=b.period AND (a.effective_to IS NULL OR a.effective_to>=b.period)),
 (SELECT jsonb_agg(jsonb_build_array(ob.package_version_id,ob.snapshot_fingerprint,v.status,v.config_fingerprint) ORDER BY ob.id)
    FROM accounting.opening_bindings ob JOIN accounting.opening_package_versions v ON v.id=ob.package_version_id
    WHERE ob.book_id=b.id AND ob.ledger_id=p.ledger_id AND ob.status='active'),
 (SELECT jsonb_agg(jsonb_build_array(a.id,a.current_version,a.status,v.id,v.is_leaf,v.status,v.effective_from,v.effective_to,v.auxiliary_requirements) ORDER BY a.id)
    FROM accounting.ledger_accounts a JOIN accounting.ledger_account_versions v ON v.account_id=a.id AND v.version=a.current_version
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
-- Preserve assignments across periods and reserve only the latest pending request.
-- Do not expose another company's number or accounting setup to a ledger manager.
CREATE OR REPLACE FUNCTION accounting.book_setup_conflict(target TEXT, external_code TEXT) RETURNS BOOLEAN
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,accounting,pg_temp AS $$
 SELECT EXISTS (
   SELECT 1 FROM accounting.ledger_periods p JOIN accounting.book_setup_events e
     ON e.firm_id=p.firm_id AND e.ledger_id<>p.ledger_id
   WHERE p.book_id=target AND p.firm_id=accounting.actor_firm() AND accounting.actor_active()
     AND accounting.book_review_allowed(target)
     AND (accounting.firm_manager(p.firm_id) OR accounting.ledger_manage(p.ledger_id))
     AND lower(e.config_json::jsonb->>'external_id')=lower(external_code)
     AND (e.state='active' OR NOT EXISTS (SELECT 1 FROM accounting.book_setup_events n
          WHERE n.book_id=e.book_id AND n.version>e.version))
 )
$$;
REVOKE ALL ON FUNCTION accounting.book_setup_conflict(TEXT,TEXT) FROM PUBLIC,accounting_system,accounting_worker,accounting_projection;
GRANT EXECUTE ON FUNCTION accounting.book_setup_conflict(TEXT,TEXT) TO accounting_app;
CREATE OR REPLACE FUNCTION accounting.validate_book_setup() RETURNS trigger
 LANGUAGE plpgsql SET search_path=pg_catalog,accounting,pg_temp AS $$
BEGIN
 IF (coalesce(NEW.config_json::jsonb->>'external_id','')<>'' AND
       accounting.book_setup_conflict(NEW.book_id,NEW.config_json::jsonb->>'external_id'))
 OR NEW.basis_hash IS DISTINCT FROM accounting.book_setup_basis(NEW.book_id) OR NOT coalesce((EXISTS(SELECT 1 FROM accounting.ledger_periods p JOIN accounting.periods t ON t.book_id=p.book_id
 WHERE p.book_id=NEW.book_id AND p.ledger_id=NEW.ledger_id AND p.company_id=NEW.company_id AND p.firm_id=NEW.firm_id
 AND t.status='open' AND NOT EXISTS(SELECT 1 FROM accounting.internal_period_locks l WHERE l.book_id=p.book_id))
 AND NEW.firm_id=accounting.actor_firm() AND coalesce(NEW.approved_by,NEW.created_by)=accounting.actor_user()
 AND ((NEW.state='pending' AND NEW.version=(SELECT coalesce(max(version),0)+1 FROM accounting.book_setup_events WHERE book_id=NEW.book_id))
 OR (NEW.state='active' AND EXISTS(SELECT 1 FROM accounting.book_setup_events s WHERE s.book_id=NEW.book_id
 AND s.ledger_id=NEW.ledger_id AND s.version=NEW.version AND s.state='pending'
 AND s.created_by=NEW.created_by AND s.config_json=NEW.config_json AND s.basis_hash=NEW.basis_hash)
 AND NEW.version=(SELECT max(version) FROM accounting.book_setup_events WHERE book_id=NEW.book_id)))),false)
 THEN RAISE EXCEPTION 'invalid setup transition'; END IF;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION accounting.validate_book_setup() FROM PUBLIC;
DROP TRIGGER IF EXISTS setup_company ON accounting.book_setup_events;
CREATE TRIGGER setup_company BEFORE INSERT ON accounting.book_setup_events FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
DROP TRIGGER IF EXISTS setup_insert ON accounting.book_setup_events;
CREATE TRIGGER setup_insert BEFORE INSERT ON accounting.book_setup_events FOR EACH ROW EXECUTE FUNCTION accounting.validate_book_setup();
