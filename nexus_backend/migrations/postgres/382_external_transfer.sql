-- compatibility: incremental
-- External handovers are independent of personal online acknowledgements.
CREATE TABLE IF NOT EXISTS accounting.monthly_external_transfers (
 id TEXT PRIMARY KEY,
 firm_id TEXT NOT NULL,
 company_id TEXT NOT NULL,
 book_id TEXT NOT NULL REFERENCES accounting.books(id),
 report_id TEXT NOT NULL REFERENCES accounting.report_runs(id),
 report_version INTEGER NOT NULL CHECK(report_version>0),
 revision INTEGER NOT NULL CHECK(revision>0),
 stage TEXT NOT NULL CHECK(stage IN ('archive','unknown','handover','receipt','verify')),
 actor_id TEXT NOT NULL REFERENCES accounting.users(id),
 created_at TEXT NOT NULL,
 payload_json TEXT NOT NULL,
 original_b64 TEXT NOT NULL,
 UNIQUE(book_id,report_id,revision)
);

ALTER TABLE accounting.monthly_external_transfers ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.monthly_external_transfers FORCE ROW LEVEL SECURITY;
REVOKE ALL ON accounting.monthly_external_transfers FROM PUBLIC,accounting_worker,accounting_system,accounting_projection,accounting_app;
GRANT SELECT,INSERT ON accounting.monthly_external_transfers TO accounting_app;
CREATE POLICY transfer_read ON accounting.monthly_external_transfers FOR SELECT TO accounting_app
 USING (firm_id=accounting.actor_firm() AND accounting.book_allowed(book_id) AND (
     accounting.book_review_allowed(book_id) OR EXISTS (
        SELECT 1 FROM accounting.book_duty_roles d WHERE d.book_id=monthly_external_transfers.book_id
        AND d.user_id=accounting.actor_user() AND d.role='archive_manager' AND d.state='active')));
CREATE POLICY transfer_append ON accounting.monthly_external_transfers FOR INSERT TO accounting_app
 WITH CHECK (firm_id=accounting.actor_firm() AND actor_id=accounting.actor_user()
    AND accounting.book_allowed(book_id) AND (
       accounting.book_review_allowed(book_id)
       OR (stage IN ('unknown','handover','receipt') AND EXISTS (
        SELECT 1 FROM accounting.book_duty_roles d WHERE d.book_id=monthly_external_transfers.book_id
        AND d.user_id=accounting.actor_user() AND d.role='archive_manager' AND d.state='active'))));
DROP TRIGGER IF EXISTS transfer_write_scope ON accounting.monthly_external_transfers;
CREATE TRIGGER transfer_write_scope BEFORE INSERT ON accounting.monthly_external_transfers
 FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
DROP TRIGGER IF EXISTS transfer_immutable ON accounting.monthly_external_transfers;
CREATE TRIGGER transfer_immutable BEFORE UPDATE OR DELETE ON accounting.monthly_external_transfers
 FOR EACH ROW EXECUTE FUNCTION accounting.delivery_immutable();

-- Signers lack read access to source books and files. Return only a scoped boolean.
CREATE OR REPLACE FUNCTION accounting.monthly_handoff_current(target TEXT, item TEXT)
 RETURNS BOOLEAN LANGUAGE plpgsql STABLE SECURITY DEFINER
 SET search_path=pg_catalog,accounting,pg_temp AS $$
DECLARE b accounting.books; basis JSONB; mode TEXT; rule accounting.fsc_caliber_rules;
    ev accounting.month_end_evidence; batch accounting.tplus_export_batches;
    current_report TEXT; mapping TEXT;
BEGIN
 SELECT * INTO b FROM accounting.books WHERE id=target AND firm_id=accounting.actor_firm();
 IF NOT FOUND THEN RETURN false; END IF;
 SELECT snapshot_json::jsonb#>'{manifest,tplus_basis}',report_id INTO basis,current_report
   FROM accounting.monthly_delivery_packages
   WHERE id=item AND book_id=b.id AND (accounting.book_allowed(target)
    OR (contact_user_id=accounting.actor_user() AND accounting.monthly_delivery_contact_eligible(target,accounting.actor_user())));
 IF NOT FOUND THEN
    SELECT payload_json::jsonb->'tplus_basis',report_id INTO basis,current_report
    FROM accounting.monthly_external_transfers WHERE id=item AND book_id=b.id
    AND accounting.book_allowed(target) AND (accounting.book_review_allowed(target) OR EXISTS (
     SELECT 1 FROM accounting.book_duty_roles d WHERE d.book_id=target AND d.user_id=accounting.actor_user()
        AND d.role='archive_manager' AND d.state='active'));
    IF NOT FOUND THEN RETURN false; END IF;
 END IF;
 SELECT coalesce((SELECT authority FROM accounting.ledger_authority_settings
    WHERE firm_id=b.firm_id AND company_id=b.company_id),'ours') INTO mode;
 SELECT * INTO rule FROM accounting.fsc_caliber_rules WHERE company_id=b.company_id
    AND firm_id=b.firm_id AND subject='financial_report' AND status='active'
    AND period_from<=b.period AND period_to>=b.period ORDER BY version DESC LIMIT 1;
 IF mode<>'external' AND coalesce(rule.authority_source,'') NOT IN ('external_tplus','tplus_external')
 THEN RETURN nullif(basis,'null'::jsonb) IS NULL; END IF;
 SELECT c.request_fingerprint INTO mapping FROM accounting.bridge_configurations c
    JOIN accounting.ledger_periods p ON p.ledger_id=c.ledger_id AND p.firm_id=c.firm_id
    WHERE p.book_id=b.id AND c.company_id=b.company_id AND c.firm_id=b.firm_id
    ORDER BY c.version DESC LIMIT 1;
 SELECT * INTO ev FROM accounting.month_end_evidence WHERE book_id=target AND kind='external'
    ORDER BY revision DESC LIMIT 1;
 SELECT * INTO batch FROM accounting.tplus_export_batches WHERE book_id=target
    AND period=b.period AND dataset='vouchers' ORDER BY created_at DESC,id DESC LIMIT 1;
 RETURN coalesce(basis->>'authority'=mode
    AND rule.id=basis#>>'{rule,id}' AND rule.fingerprint=basis#>>'{rule,fingerprint}'
    AND (basis->>'mapping') IS NOT DISTINCT FROM mapping
    AND ev.step='sign' AND ev.digest=basis#>>'{readback,digest}'
    AND ev.revision::text=basis#>>'{readback,revision}'
    AND ev.result_json::jsonb->>'scope'='ledger_v1' AND ev.result_json::jsonb->'errors'='[]'::jsonb
    AND EXISTS (SELECT 1 FROM accounting.rr_book_permissions p
        WHERE p.book_id=target AND p.user_id=ev.actor_id AND p.can_review)
    AND EXISTS (SELECT 1 FROM accounting.report_runs r
        WHERE r.id=current_report AND r.book_id=target AND r.status='published'
        AND r.id=ev.result_json::jsonb->>'report_id'
        AND r.content_hash=ev.result_json::jsonb->>'report_hash'
        AND r.version::text=ev.result_json::jsonb->>'report_version')
    AND batch.id=basis#>>'{receipt,batch_id}' AND batch.status='receipt_matched'
    AND batch.current_version::text=basis#>>'{receipt,batch_version}'
    AND EXISTS (SELECT 1 FROM accounting.tplus_export_receipts t
      WHERE t.id=basis#>>'{receipt,id}' AND t.batch_id=batch.id AND t.batch_version=batch.current_version
        AND t.result_status='matched' AND t.matched_count>0 AND t.diff_count=0),false);
END $$;
REVOKE ALL ON FUNCTION accounting.monthly_handoff_current(TEXT,TEXT) FROM PUBLIC,accounting_system,accounting_worker;
GRANT EXECUTE ON FUNCTION accounting.monthly_handoff_current(TEXT,TEXT) TO accounting_app;

CREATE OR REPLACE FUNCTION accounting.guard_external_transfer() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,accounting,pg_temp AS $$
DECLARE prev accounting.monthly_external_transfers; body JSONB;
BEGIN
 PERFORM accounting.lock_company_write(NEW.firm_id,NEW.company_id);
 IF NEW.actor_id IS DISTINCT FROM accounting.actor_user()
    OR NEW.firm_id IS DISTINCT FROM accounting.actor_firm()
    OR NOT EXISTS (SELECT 1 FROM accounting.books b JOIN accounting.report_runs r ON r.book_id=b.id
     WHERE b.id=NEW.book_id AND b.firm_id=NEW.firm_id AND b.company_id=NEW.company_id
       AND r.id=NEW.report_id AND r.version=NEW.report_version AND r.status='published'
       AND r.reviewed_by IS NOT NULL AND r.reviewed_by<>r.created_by) THEN
   RAISE EXCEPTION 'Reviewed published report and scoped actor required' USING ERRCODE='42501';
 END IF;
 SELECT * INTO prev FROM accounting.monthly_external_transfers
   WHERE book_id=NEW.book_id AND report_id=NEW.report_id ORDER BY revision DESC LIMIT 1;
 body:=NEW.payload_json::jsonb;
 IF NEW.revision<>coalesce(prev.revision,0)+1
    OR NOT coalesce(CASE NEW.stage
     WHEN 'archive' THEN prev.id IS NULL
     WHEN 'unknown' THEN prev.stage='archive'
     WHEN 'handover' THEN prev.stage IN ('archive','unknown')
     WHEN 'receipt' THEN prev.stage='handover'
     WHEN 'verify' THEN prev.stage='receipt' AND prev.actor_id<>NEW.actor_id
     END,false)
    OR (NEW.stage IN ('handover','receipt'))<>(length(NEW.original_b64)>0)
    OR (NEW.stage<>'archive' AND (body->'authorization' IS DISTINCT FROM prev.payload_json::jsonb->'authorization'
      OR body->'tplus_basis' IS DISTINCT FROM prev.payload_json::jsonb->'tplus_basis')) THEN
   RAISE EXCEPTION 'Invalid external transfer sequence' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION accounting.guard_external_transfer() FROM PUBLIC,accounting_app,accounting_worker,accounting_system;
DROP TRIGGER IF EXISTS transfer_guard ON accounting.monthly_external_transfers;
CREATE TRIGGER transfer_guard BEFORE INSERT ON accounting.monthly_external_transfers
 FOR EACH ROW EXECUTE FUNCTION accounting.guard_external_transfer();
