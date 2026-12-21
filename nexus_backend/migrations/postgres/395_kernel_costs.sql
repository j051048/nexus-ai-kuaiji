-- compatibility: incremental
CREATE UNIQUE INDEX kernel_run_scope ON accounting.kernel_runs(id,firm_id,company_id,actor_id);
CREATE TABLE accounting.kernel_model_attempts (
 id TEXT PRIMARY KEY, run_id TEXT NOT NULL, seq INTEGER NOT NULL CHECK(seq BETWEEN 1 AND 3),
 firm_id TEXT NOT NULL,company_id TEXT NOT NULL,created_by TEXT NOT NULL,
 generation INTEGER NOT NULL,step INTEGER NOT NULL,request_hash TEXT NOT NULL,policy_hash TEXT NOT NULL,
 input_bound INTEGER NOT NULL CHECK(input_bound BETWEEN 1 AND 12000),
 output_bound INTEGER NOT NULL CHECK(output_bound BETWEEN 1 AND 1200),
 UNIQUE(run_id,seq),UNIQUE(id,firm_id,company_id,created_by),
 FOREIGN KEY(run_id,firm_id,company_id,created_by) REFERENCES accounting.kernel_runs(id,firm_id,company_id,actor_id)
);

ALTER TABLE accounting.kernel_model_attempts ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.kernel_model_attempts FORCE ROW LEVEL SECURITY;
REVOKE ALL ON accounting.kernel_model_attempts FROM PUBLIC,accounting_app,accounting_system,accounting_worker,accounting_projection;
GRANT SELECT ON accounting.kernel_model_attempts TO accounting_app;
CREATE POLICY kernel_attempts_visible ON accounting.kernel_model_attempts FOR SELECT TO accounting_app
 USING(EXISTS(SELECT 1 FROM accounting.kernel_runs r WHERE r.id=run_id));
ALTER TABLE accounting.model_costs ADD COLUMN kernel_attempt_id TEXT UNIQUE;
ALTER TABLE accounting.model_costs ADD CONSTRAINT kernel_cost_scope
 FOREIGN KEY(kernel_attempt_id,firm_id,company_id,created_by) REFERENCES accounting.kernel_model_attempts(id,firm_id,company_id,created_by);
ALTER TABLE accounting.model_costs DROP CONSTRAINT model_cost_source_kind;
ALTER TABLE accounting.model_costs ADD CONSTRAINT model_cost_source_kind CHECK(
 (kernel_attempt_id IS NULL AND chat_turn_id IS NULL AND intake_run_id IS NULL AND run_id IS NOT NULL AND event_id IS NOT NULL AND kind IN('ocr','proposal')) OR
 (kernel_attempt_id IS NULL AND chat_turn_id IS NULL AND intake_run_id IS NOT NULL AND intake_run_id=id AND run_id IS NULL AND event_id IS NULL AND kind='ocr') OR
 (kernel_attempt_id IS NULL AND chat_turn_id IS NOT NULL AND chat_turn_id=id AND run_id IS NULL AND intake_run_id IS NULL AND event_id IS NULL AND kind='chat') OR
 (kernel_attempt_id IS NOT NULL AND kernel_attempt_id=id AND chat_turn_id IS NULL AND run_id IS NULL AND intake_run_id IS NULL AND event_id IS NULL AND kind='chat'));
CREATE OR REPLACE FUNCTION accounting.model_cost_chat_identity_guard() RETURNS TRIGGER LANGUAGE plpgsql SET search_path=pg_catalog,accounting,pg_temp AS $$
BEGIN
 IF NEW.chat_turn_id IS DISTINCT FROM OLD.chat_turn_id OR NEW.kernel_attempt_id IS DISTINCT FROM OLD.kernel_attempt_id
 THEN RAISE EXCEPTION 'Model cost source is immutable' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION accounting.kernel_reserve(rid TEXT, gen INT, aid TEXT, token TEXT, vendor TEXT,
 model_name TEXT, price TEXT, request_hash TEXT, settings_hash TEXT, in_bound INT, out_bound INT, cap BIGINT)
 RETURNS TEXT LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,accounting,pg_temp AS $$
DECLARE r accounting.kernel_runs; p accounting.model_company_policies; month_key TEXT;
 exposure NUMERIC; total NUMERIC; n INT; in_use INT; out_use INT; unknown INT;
BEGIN
 IF NOT pg_has_role(session_user,'accounting_worker','MEMBER') THEN RETURN 'authorization_changed'; END IF;
 SELECT * INTO r FROM accounting.kernel_runs WHERE id=rid AND actor_id=accounting.actor_user() AND firm_id=accounting.actor_firm();
 IF r.id IS NULL OR NOT accounting.book_review_allowed(r.book_id) THEN RETURN 'authorization_changed'; END IF;
 PERFORM accounting.lock_company_write(r.firm_id,r.company_id);
 SELECT * INTO r FROM accounting.kernel_runs WHERE id=rid FOR UPDATE;
 IF r.mode<>'planner' OR r.state<>'running' OR gen IS DISTINCT FROM r.generation
    OR r.lease_until<=EXTRACT(EPOCH FROM clock_timestamp())*1000
    OR NOT EXISTS(SELECT 1 FROM accounting.ai_company_settings s WHERE s.company_id=r.company_id AND s.firm_id=r.firm_id AND s.enabled=1)
 THEN RETURN 'authorization_changed'; END IF;
 IF token IS NULL OR length(token)<16 OR NOT accounting.valid_model_pricing(price,vendor,model_name)
    OR (price::jsonb->>'configured')::boolean IS NOT TRUE THEN RETURN 'pricing_missing'; END IF;
 SELECT * INTO p FROM accounting.model_company_policies WHERE firm_id=r.firm_id AND company_id=r.company_id;
 IF p.quota_enabled IS DISTINCT FROM 1 OR p.chat_reserve_micro<=0 OR cap IS NULL OR cap<=0
 THEN RETURN 'policy_invalid'; END IF;
 SELECT count(*),coalesce(sum(a.input_bound),0),coalesce(sum(a.output_bound),0),
        count(*) FILTER (WHERE c.state IN ('reserved','sent','uncertain')),
        coalesce(sum(CASE WHEN c.state='released' THEN 0 ELSE coalesce(c.confirmed_micro,c.estimated_micro,c.reserved_micro) END),0)
 INTO n,in_use,out_use,unknown,total FROM accounting.kernel_model_attempts a
 JOIN accounting.model_costs c ON c.kernel_attempt_id=a.id WHERE a.run_id=rid;
 IF unknown>0 OR n>=3 OR in_use+in_bound>12000 OR out_use+out_bound>1200 OR total+p.chat_reserve_micro>cap THEN RETURN 'quota_exhausted'; END IF;
 IF EXISTS(SELECT 1 FROM accounting.model_costs WHERE firm_id=r.firm_id AND company_id=r.company_id AND overrun=1) THEN RETURN 'quota_overrun'; END IF;
 month_key:=to_char(clock_timestamp() AT TIME ZONE 'Asia/Shanghai','YYYY-MM');
 SELECT coalesce(sum(CASE WHEN period=month_key THEN CASE WHEN state='released' THEN 0 ELSE coalesce(confirmed_micro,estimated_micro,reserved_micro) END
    WHEN period<month_key AND state IN ('reserved','sent','uncertain') THEN reserved_micro ELSE 0 END),0) INTO exposure
 FROM accounting.model_costs WHERE firm_id=r.firm_id AND company_id=r.company_id AND period<=month_key;
 IF exposure+p.chat_reserve_micro>p.monthly_limit_micro THEN RETURN 'quota_exhausted'; END IF;
 INSERT INTO accounting.kernel_model_attempts VALUES(aid,rid,n+1,r.firm_id,r.company_id,r.actor_id,gen,r.reads,request_hash,settings_hash,in_bound,out_bound);
 INSERT INTO accounting.model_costs(id,kernel_attempt_id,firm_id,company_id,kind,created_by,period,provider,model,charge_token,pricing_json,quota_enabled,reserved_micro,state,created_at)
 VALUES(aid,aid,r.firm_id,r.company_id,'chat',r.actor_id,month_key,vendor,model_name,token,price,1,p.chat_reserve_micro,'reserved',accounting.ocr_utc_now());
 RETURN 'reserved';
END $$;

CREATE OR REPLACE FUNCTION accounting.kernel_mark_sent(aid TEXT,token TEXT) RETURNS BOOLEAN LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,accounting,pg_temp AS $$
DECLARE r accounting.kernel_runs;
BEGIN
 IF NOT pg_has_role(session_user,'accounting_worker','MEMBER') THEN RETURN false; END IF;
 SELECT k.* INTO r FROM accounting.kernel_runs k JOIN accounting.kernel_model_attempts a ON a.run_id=k.id AND a.generation=k.generation
 WHERE a.id=aid AND k.firm_id=accounting.actor_firm() AND k.actor_id=accounting.actor_user() AND k.state='running' FOR UPDATE OF k;
 IF r.id IS NULL OR NOT accounting.book_review_allowed(r.book_id) OR r.lease_until<=EXTRACT(EPOCH FROM clock_timestamp())*1000
 OR NOT EXISTS(SELECT 1 FROM accounting.ai_company_settings s WHERE s.company_id=r.company_id AND s.firm_id=r.firm_id AND s.enabled=1) THEN RETURN false; END IF;
 PERFORM accounting.lock_company_write(r.firm_id,r.company_id);
 UPDATE accounting.model_costs SET state='sent',sent_at=accounting.ocr_utc_now(),version=version+1 WHERE kernel_attempt_id=aid AND charge_token=token AND state='reserved';
 RETURN FOUND;
END $$;

CREATE OR REPLACE FUNCTION accounting.kernel_usage(rid TEXT) RETURNS TABLE(seq INTEGER,step INTEGER,state TEXT,amount BIGINT,period TEXT,input_tokens BIGINT,output_tokens BIGINT)
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,accounting,pg_temp AS $$
 SELECT a.seq,a.step,c.state,(CASE WHEN c.state='released' THEN 0 ELSE coalesce(c.confirmed_micro,c.estimated_micro,c.reserved_micro) END)::bigint,c.period,c.input_tokens::bigint,c.output_tokens::bigint
 FROM accounting.kernel_runs r JOIN accounting.kernel_model_attempts a ON a.run_id=r.id
 JOIN accounting.model_costs c ON c.kernel_attempt_id=a.id
 WHERE r.id=rid AND r.actor_id=accounting.actor_user() AND r.firm_id=accounting.actor_firm()
 AND accounting.book_review_allowed(r.book_id) ORDER BY a.seq
$$;
REVOKE ALL ON FUNCTION accounting.kernel_reserve(TEXT,INT,TEXT,TEXT,TEXT,TEXT,TEXT,TEXT,TEXT,INT,INT,BIGINT), accounting.kernel_mark_sent(TEXT,TEXT),accounting.kernel_usage(TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION accounting.kernel_reserve(TEXT,INT,TEXT,TEXT,TEXT,TEXT,TEXT,TEXT,TEXT,INT,INT,BIGINT), accounting.kernel_mark_sent(TEXT,TEXT),accounting.kernel_usage(TEXT) TO accounting_app;
