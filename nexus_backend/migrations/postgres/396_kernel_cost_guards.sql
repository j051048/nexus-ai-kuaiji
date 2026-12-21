-- compatibility: incremental
-- Only aggregate billing information for the same audience as company cost records.
CREATE OR REPLACE FUNCTION accounting.kernel_cost_counts(company TEXT, month_key TEXT)
 RETURNS TABLE(chat_requests BIGINT, investigation_requests BIGINT, investigations BIGINT)
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,accounting,pg_temp AS $$
 SELECT count(c.chat_turn_id),count(c.kernel_attempt_id),count(DISTINCT a.run_id)
 FROM accounting.model_costs c LEFT JOIN accounting.kernel_model_attempts a ON a.id=c.kernel_attempt_id
 WHERE c.firm_id=accounting.actor_firm() AND c.company_id=company AND c.period=month_key
 AND accounting.ops_company_allowed(c.firm_id,c.company_id)
 AND EXISTS(SELECT 1 FROM accounting.memberships m WHERE m.user_id=accounting.actor_user()
 AND m.firm_id=c.firm_id AND m.role IN ('owner','admin'))
$$;
REVOKE ALL ON FUNCTION accounting.kernel_cost_counts(TEXT,TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION accounting.kernel_cost_counts(TEXT,TEXT) TO accounting_app;

CREATE OR REPLACE FUNCTION accounting.kernel_cost_guard() RETURNS trigger
 LANGUAGE plpgsql SET search_path=pg_catalog,accounting,pg_temp AS $$
BEGIN
 IF OLD.kernel_attempt_id IS NOT NULL AND (
  (NEW.state='released' AND OLD.sent_at IS NOT NULL) OR
  (NEW.state='estimated' AND OLD.sent_at IS NULL) OR
  (NEW.state<>'reconciled' AND NOT pg_has_role(session_user,'accounting_worker','MEMBER') AND NEW.state<>'uncertain')
 ) THEN RAISE EXCEPTION 'Invalid planner settlement' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS kernel_cost_guard ON accounting.model_costs;
CREATE TRIGGER kernel_cost_guard BEFORE UPDATE ON accounting.model_costs
 FOR EACH ROW EXECUTE FUNCTION accounting.kernel_cost_guard();
