-- compatibility: incremental
-- A deterministic answer is computed from approved local policy and is never
-- dispatched to a supplier.  It therefore has no sent_at marker, but it still
-- needs an auditable completion state.  The flag is set only by the secured
-- assistant_finish call path and cannot be granted through the app role.
ALTER TABLE accounting.assistant_turns
 ADD COLUMN IF NOT EXISTS answered_locally BOOLEAN NOT NULL DEFAULT FALSE;
DO $$
DECLARE r RECORD;
BEGIN
 FOR r IN SELECT conname FROM pg_constraint
  WHERE conrelid='accounting.assistant_turns'::regclass AND contype='c'
   AND pg_get_constraintdef(oid) LIKE '%succeeded%'
   AND pg_get_constraintdef(oid) LIKE '%sent_at IS NOT NULL%'
 LOOP
  EXECUTE format('ALTER TABLE accounting.assistant_turns DROP CONSTRAINT %I',r.conname);
 END LOOP;
END $$;
ALTER TABLE accounting.assistant_turns DROP CONSTRAINT IF EXISTS assistant_turns_success_evidence;
ALTER TABLE accounting.assistant_turns ADD CONSTRAINT assistant_turns_success_evidence
 CHECK((status='succeeded' AND reply_json IS NOT NULL AND (sent_at IS NOT NULL OR answered_locally)) OR (status<>'succeeded' AND reply_json IS NULL));
DROP FUNCTION IF EXISTS accounting.assistant_finish(TEXT,TEXT,TEXT,TEXT,TEXT,TEXT);
CREATE OR REPLACE FUNCTION accounting.assistant_finish(target TEXT,token TEXT,outcome TEXT,answer TEXT DEFAULT NULL,code TEXT DEFAULT '',detail TEXT DEFAULT '',local_answer BOOLEAN DEFAULT FALSE) RETURNS BOOLEAN LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,accounting,pg_temp AS $$
 DECLARE t accounting.assistant_turns;stamp TEXT;state TEXT:=outcome;j JSONB;BEGIN
 IF NOT accounting.migration_worker_login() OR outcome NOT IN ('succeeded','failed','interrupted','stale','cancelled') OR length(code)>120 OR length(detail)>1000 THEN RAISE EXCEPTION 'Dedicated valid completion required' USING ERRCODE='42501';END IF;PERFORM pg_advisory_xact_lock(6420031786281903101);
 SELECT * INTO t FROM accounting.assistant_turns WHERE id=target AND status='running' AND lease_token=token AND lease_until::timestamptz>clock_timestamp() FOR UPDATE;IF t.id IS NULL THEN RETURN false;END IF;
 IF NOT accounting.assistant_execution_allowed(t.id) THEN state:='stale';END IF;
 IF state='succeeded' THEN
 j:=answer::jsonb;IF (t.sent_at IS NULL AND NOT local_answer AND NOT t.answered_locally) OR coalesce(jsonb_typeof(j)='object' AND jsonb_typeof(j->'answer')='string' AND length(j->>'answer') BETWEEN 1 AND 12000 AND jsonb_typeof(j->'citation_ids')='array' AND jsonb_array_length(j->'citation_ids')<=100 AND jsonb_typeof(j->'proposals')='array' AND jsonb_array_length(j->'proposals')<=3,false) IS NOT TRUE
 OR EXISTS(SELECT 1 FROM jsonb_array_elements_text(j->'citation_ids') r WHERE NOT EXISTS(SELECT 1 FROM jsonb_array_elements(t.snapshot_json::jsonb->'evidence') e WHERE e->>'id'=r.value))
 OR EXISTS(SELECT 1 FROM jsonb_array_elements(j->'proposals') p WHERE coalesce(p->>'kind','') NOT IN ('ocr_batch','proposal_batch','bank_drafts') OR coalesce(length(p->>'reason'),0) NOT BETWEEN 1 AND 1000)
 OR jsonb_array_length(j->'citation_ids')<>(SELECT count(DISTINCT value) FROM jsonb_array_elements_text(j->'citation_ids')) OR EXISTS(SELECT 1 FROM jsonb_array_elements(j->'citation_ids') r WHERE jsonb_typeof(r)<>'string') OR EXISTS(SELECT 1 FROM jsonb_array_elements(j->'proposals') p WHERE jsonb_typeof(p)<>'object' OR jsonb_typeof(p->'reason') IS DISTINCT FROM 'string' OR p-ARRAY['kind','reason']<>'{}'::jsonb) OR length(btrim(j->>'answer'))=0 OR j-ARRAY['answer','citation_ids','proposals']<>'{}'::jsonb THEN RAISE EXCEPTION 'Answer must be typed and cite only the frozen current scope' USING ERRCODE='23514';END IF;
 END IF;stamp:=accounting.ocr_utc_now();
 UPDATE accounting.assistant_turns SET status=state,reply_json=CASE WHEN state='succeeded' THEN answer ELSE NULL END,lease_token=NULL,lease_until=NULL,worker_id=NULL,error_code=CASE WHEN state='stale' THEN 'scope_changed' ELSE code END,error_detail=detail,answered_locally=CASE WHEN state='succeeded' THEN (answered_locally OR local_answer) ELSE answered_locally END,updated_at=stamp,finished_at=stamp WHERE id=t.id;
 IF state='succeeded' THEN INSERT INTO accounting.assistant_messages(id,conversation_id,turn_id,role,content_json,created_at) VALUES(md5(t.id||':assistant'),t.conversation_id,t.id,'assistant',answer,stamp);END IF;RETURN true;END $$;
REVOKE ALL ON FUNCTION accounting.assistant_finish(TEXT,TEXT,TEXT,TEXT,TEXT,TEXT,BOOLEAN) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION accounting.assistant_finish(TEXT,TEXT,TEXT,TEXT,TEXT,TEXT,BOOLEAN) TO accounting_worker;
