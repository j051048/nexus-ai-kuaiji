-- compatibility: incremental
-- Only a new, opted-in generation is immediately eligible, like a manual retry.
-- Retain the installed company lock, actor, policy and evidence checks. No
-- existing job, dependency deadline, lease, scheduled retry or grant is changed.
DO $migration$
DECLARE
  fn regprocedure := 'accounting.worker_resume_proposal(text,text,text,text)'::regprocedure;
  definition text := pg_catalog.pg_get_functiondef(fn);
  previous CONSTANT text := 'available_at=stamp,dependency_deadline=';
  immediate CONSTANT text := 'available_at=''1970-01-01T00:00:00.000000+00:00'',dependency_deadline=';
BEGIN
  IF position('SECURITY DEFINER' in definition) = 0
     OR position('accounting.lock_company_write(' in definition) = 0
     OR position('generation=generation+1' in definition) = 0 THEN
    RAISE EXCEPTION 'Unexpected proposal resume contract' USING ERRCODE='55000';
  END IF;
  IF position(previous in definition) = 0
     AND length(definition)-length(replace(definition,immediate,'')) = length(immediate) THEN
    RETURN;
  END IF;
  IF position(immediate in definition) <> 0
     OR length(definition)-length(replace(definition,previous,'')) <> length(previous) THEN
    RAISE EXCEPTION 'Unexpected proposal resume scheduling expression' USING ERRCODE='55000';
  END IF;
  EXECUTE replace(definition, previous, immediate);
END
$migration$;
