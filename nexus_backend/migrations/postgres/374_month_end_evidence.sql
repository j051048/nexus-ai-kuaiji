-- compatibility: incremental
-- Append-only inputs and decisions. One stream per book and evidence kind.
CREATE TABLE IF NOT EXISTS accounting.month_end_evidence (
 id TEXT PRIMARY KEY,
 firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
 company_id TEXT NOT NULL REFERENCES accounting.companies(id),
 book_id TEXT NOT NULL REFERENCES accounting.books(id),
 period TEXT NOT NULL,
 kind TEXT NOT NULL CHECK(kind IN ('paid','workbook','external','adjustment')),
 revision INTEGER NOT NULL CHECK(revision>0),
 step TEXT NOT NULL CHECK(step IN ('upload','sign')),
 actor_id TEXT NOT NULL REFERENCES accounting.users(id),
 created_at TEXT NOT NULL,
 digest TEXT NOT NULL CHECK(length(digest)=64),
 source_b64 TEXT NOT NULL,
 result_json TEXT NOT NULL,
 UNIQUE(book_id,kind,revision)
);

ALTER TABLE accounting.month_end_evidence ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.month_end_evidence FORCE ROW LEVEL SECURITY;
REVOKE ALL ON accounting.month_end_evidence FROM PUBLIC, accounting_worker, accounting_system, accounting_projection, accounting_app;
GRANT SELECT,INSERT ON accounting.month_end_evidence TO accounting_app;
DROP POLICY IF EXISTS month_end_read ON accounting.month_end_evidence;
CREATE POLICY month_end_read ON accounting.month_end_evidence FOR SELECT TO accounting_app
 USING (firm_id=accounting.actor_firm() AND (accounting.book_allowed(book_id,true) OR accounting.book_review_allowed(book_id)));
DROP POLICY IF EXISTS month_end_write ON accounting.month_end_evidence;
CREATE POLICY month_end_write ON accounting.month_end_evidence FOR INSERT TO accounting_app
 WITH CHECK (firm_id=accounting.actor_firm() AND actor_id=accounting.actor_user()
 AND (kind<>'adjustment' OR step<>'sign' OR accounting.firm_role(firm_id) IN ('owner','admin'))
 AND ((step='upload' AND accounting.book_allowed(book_id,true))
 OR (step='sign' AND accounting.book_review_allowed(book_id)))
 AND EXISTS(SELECT 1 FROM accounting.books b WHERE b.id=month_end_evidence.book_id
 AND b.company_id=month_end_evidence.company_id AND b.firm_id=month_end_evidence.firm_id
 AND b.period=month_end_evidence.period));
DROP TRIGGER IF EXISTS month_end_scope ON accounting.month_end_evidence;
CREATE TRIGGER month_end_scope BEFORE INSERT OR UPDATE OR DELETE ON accounting.month_end_evidence
 FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();

CREATE OR REPLACE FUNCTION accounting.guard_month_evidence() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,accounting,pg_temp AS $$
DECLARE
 prev accounting.month_end_evidence%ROWTYPE;
BEGIN
 SELECT * INTO prev FROM accounting.month_end_evidence WHERE book_id=NEW.book_id AND kind=NEW.kind
 ORDER BY revision DESC LIMIT 1;
 IF NEW.revision<>coalesce(prev.revision,0)+1
 OR NEW.kind<>'external' AND EXISTS(SELECT 1 FROM accounting.internal_period_locks WHERE book_id=NEW.book_id AND period=NEW.period)
 OR NEW.step='sign' AND (prev.step IS DISTINCT FROM 'upload' OR prev.actor_id=NEW.actor_id
 OR prev.digest<>NEW.digest OR NEW.source_b64<>'' OR NEW.result_json<>prev.result_json
 OR prev.result_json::jsonb->>'status' IS DISTINCT FROM 'ready') THEN
    RAISE insufficient_privilege USING MESSAGE='invalid month-end evidence transition';
 END IF;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION accounting.guard_month_evidence() FROM PUBLIC;
DROP TRIGGER IF EXISTS month_end_transition ON accounting.month_end_evidence;
CREATE TRIGGER month_end_transition BEFORE INSERT ON accounting.month_end_evidence
 FOR EACH ROW EXECUTE FUNCTION accounting.guard_month_evidence();

-- An old green run cannot be consumed through a direct period-lock insert.
CREATE OR REPLACE FUNCTION accounting.guard_month_lock() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,accounting,pg_temp AS $$
DECLARE
 last_sheet accounting.month_end_evidence%ROWTYPE;
 frozen jsonb;
 reviewer text;
BEGIN
 SELECT * INTO last_sheet FROM accounting.month_end_evidence
 WHERE book_id=NEW.book_id AND kind='workbook' ORDER BY revision DESC LIMIT 1;
 SELECT c.reviewed_by, check_row->'detail' INTO reviewer, frozen
 FROM accounting.internal_close_runs c CROSS JOIN LATERAL jsonb_array_elements(c.checks_json::jsonb) check_row
 WHERE c.id=NEW.close_run_id AND c.book_id=NEW.book_id AND check_row->>'code'='unposted_periodic';
 IF NOT EXISTS(SELECT 1 FROM accounting.rr_book_permissions p
      WHERE p.book_id=NEW.book_id AND p.user_id=reviewer AND p.can_review)
 OR (last_sheet.id IS NOT NULL AND (
      last_sheet.step<>'sign' OR last_sheet.digest IS DISTINCT FROM frozen->>'digest'
      OR last_sheet.revision::text IS DISTINCT FROM frozen->>'revision'
      OR NOT EXISTS(SELECT 1 FROM accounting.rr_book_permissions p
          WHERE p.book_id=NEW.book_id AND p.user_id=last_sheet.actor_id AND p.can_review)))
 OR EXISTS(
    SELECT 1 FROM accounting.payment_ledger_entries e WHERE e.book_id=NEW.book_id AND e.source_type='oa_paid_list'
    AND split_part(e.source_ref,':',1) IN ('weaver_oa_paid','chuguan_payment')
    AND ((split_part(e.source_ref,':',1)='weaver_oa_paid' AND e.document_id IS NULL)
       OR NOT EXISTS (
       SELECT 1 FROM accounting.month_end_evidence m JOIN accounting.rr_book_permissions p
       ON p.book_id=m.book_id AND p.user_id=m.actor_id AND p.can_review
       WHERE m.book_id=e.book_id AND m.kind='paid' AND m.step='sign'
       AND (m.result_json::jsonb->'entries'->>e.id)::int=e.version-CASE WHEN e.document_id IS NULL THEN 0 ELSE 1 END)))
 THEN RAISE check_violation USING MESSAGE='month-end evidence or reviewer changed';
 END IF;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION accounting.guard_month_lock() FROM PUBLIC;
DROP TRIGGER IF EXISTS month_lock_evidence ON accounting.internal_period_locks;
CREATE TRIGGER month_lock_evidence BEFORE INSERT ON accounting.internal_period_locks
 FOR EACH ROW EXECUTE FUNCTION accounting.guard_month_lock();
