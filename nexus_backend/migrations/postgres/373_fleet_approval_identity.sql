-- compatibility: incremental
-- Fence decisions in the existing append-only, tenant-scoped ledger.
CREATE UNIQUE INDEX IF NOT EXISTS ledger_fleet_revision
    ON accounting.ledger_audit_events(book_id,entity_id,((details_json::jsonb->>'revision')::int))
    WHERE action='fleet_step';

CREATE OR REPLACE FUNCTION accounting.fleet_approval_identity_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,accounting,pg_temp AS $$
DECLARE
    entry jsonb := NEW.details_json::jsonb;
    prior jsonb;
    maker text;
    current_version int;
    phase text;
    op text := entry->>'step';
    destination text := entry->>'state';
    who text := accounting.actor_user();
    finance boolean;
    leader boolean;
    accepted boolean := false;
BEGIN
    SELECT created_by,version INTO maker,current_version FROM accounting.accounting_documents
     WHERE id=NEW.entity_id AND book_id=NEW.book_id AND company_id=NEW.company_id
       AND firm_id=NEW.firm_id AND document_type='arrears_settlement' AND status='draft'
     FOR UPDATE;
    IF NOT FOUND OR NEW.entity_type <> 'arrears_profile' OR who IS NULL
       OR NEW.actor_id IS DISTINCT FROM who OR NEW.firm_id IS DISTINCT FROM accounting.actor_firm()
       OR accounting.book_allowed(NEW.book_id,true) IS NOT TRUE
       OR (entry->>'owner') IS DISTINCT FROM maker
       OR (entry->>'doc_version')::int IS DISTINCT FROM current_version THEN
        RAISE insufficient_privilege USING MESSAGE='invalid fleet authority or document';
    END IF;
    SELECT details_json::jsonb INTO prior FROM accounting.ledger_audit_events
     WHERE action='fleet_step' AND book_id=NEW.book_id AND entity_id=NEW.entity_id
     ORDER BY (details_json::jsonb->>'revision')::int DESC LIMIT 1;
    phase := coalesce(prior->>'state','new');
    IF (entry->>'revision')::int IS DISTINCT FROM coalesce((prior->>'revision')::int,0)+1 THEN
        RAISE insufficient_privilege USING MESSAGE='invalid fleet revision';
    END IF;
    finance := who <> maker AND who IS DISTINCT FROM (prior->>'leader')
               AND accounting.book_review_allowed(NEW.book_id);
    leader := who <> maker AND who IS DISTINCT FROM (prior->>'reviewer')
              AND accounting.company_manager(NEW.company_id);
    IF op='request' THEN
        accepted := who=maker AND phase IN ('new','returned') AND destination='review'
          AND NOT (entry ?| ARRAY['leader','reviewer','rechecked_by','handoff_id','receipt','signed_id'])
          AND length(entry->>'evidence')>0;
    ELSIF op='cancel' THEN
        accepted := who=maker AND phase NOT IN ('new','handed','received','cancelled') AND destination='cancelled';
    ELSIF op='return' THEN
        accepted := destination='returned' AND ((phase='leader' AND leader)
            OR (phase IN ('review','pending_signature','recheck','ready') AND finance));
    ELSIF op='review' THEN
        accepted := finance AND phase='review' AND entry->>'reviewer'=who AND
          destination=CASE WHEN prior->>'signer'<>'' AND prior->>'kind'='regular'
             AND prior->>'waiver'='0' AND prior->>'deposit'='0' THEN 'ready' ELSE 'leader' END;
    ELSIF op='authorize' THEN
        accepted := leader AND phase='leader' AND entry->>'leader'=who AND
          ((prior->>'signer'<>'' AND destination='ready') OR
           (prior->>'signer'='' AND destination='pending_signature' AND length(prior->>'policy_ref')>0
              AND entry->>'allow_deferred'='true'));
    ELSIF op='sign' THEN
        accepted := who=maker AND phase='pending_signature' AND destination='recheck'
          AND length(entry->>'signed_id')>0 AND length(entry->>'signer')>0;
    ELSIF op='recheck' THEN
        accepted := finance AND phase='recheck' AND destination='ready' AND entry->>'rechecked_by'=who;
    ELSIF op='handoff' THEN
        accepted := who=maker AND phase='ready' AND destination='handed'
          AND length(entry->>'handoff_id')>0 AND length(prior->>'signer')>0;
    ELSIF op='receive' THEN
        accepted := who=maker AND phase='handed' AND destination='received'
          AND length(entry->>'receipt')>=3 AND entry->>'handoff_id'=prior->>'handoff_id';
    END IF;
    IF op NOT IN ('return','cancel') AND (entry->>'signer'='' OR prior->>'signer'='') AND NOT EXISTS (
       SELECT 1 FROM accounting.fsc_caliber_rules r JOIN accounting.accounting_documents d
         ON d.company_id=r.company_id AND d.firm_id=r.firm_id AND d.period BETWEEN r.period_from AND r.period_to
        WHERE d.id=NEW.entity_id AND r.subject='arrears_settlement' AND r.status='active'
          AND r.id=entry->'rule'->>'id' AND r.fingerprint=entry->'rule'->>'fingerprint'
          AND r.pending_allowed_json ? 'deferred_signature'
          AND NOT (r.pending_forbidden_json ? 'deferred_signature')
    ) THEN
        RAISE insufficient_privilege USING MESSAGE='deferred signature not authorized';
    END IF;
    IF accepted IS NOT TRUE OR (op NOT IN ('request','cancel','return') AND (
        current_version IS DISTINCT FROM (prior->>'doc_version')::int + CASE WHEN op='sign' THEN 1 ELSE 0 END
        OR EXISTS (
          SELECT 1 FROM jsonb_object_keys(prior) AS k
          WHERE k NOT IN ('revision','doc_version','step','state','note','issue','prior_files')
            AND NOT (op='sign' AND k='signer') AND entry->k IS DISTINCT FROM prior->k
        )
    )) THEN
        RAISE insufficient_privilege USING MESSAGE='invalid fleet approval transition';
    END IF;
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION accounting.fleet_approval_identity_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS fleet_approval_identity ON accounting.ledger_audit_events;
CREATE TRIGGER fleet_approval_identity BEFORE INSERT ON accounting.ledger_audit_events
FOR EACH ROW WHEN (NEW.action='fleet_step') EXECUTE FUNCTION accounting.fleet_approval_identity_guard();
