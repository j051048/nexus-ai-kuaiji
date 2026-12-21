-- compatibility: incremental
-- Only opaque book/goal combinations. No user IDs, source data or worker credentials.
CREATE TABLE accounting.kernel_consumer_signals (
    scope_key TEXT PRIMARY KEY CHECK (scope_key ~ '^[0-9a-f]{64}$'),
    at_ms BIGINT NOT NULL CHECK (at_ms >= 0)
);
ALTER TABLE accounting.kernel_consumer_signals ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.kernel_consumer_signals FORCE ROW LEVEL SECURITY;
REVOKE ALL ON accounting.kernel_consumer_signals FROM PUBLIC,accounting_app,accounting_system,accounting_projection,accounting_worker;
GRANT SELECT,INSERT,UPDATE(at_ms) ON accounting.kernel_consumer_signals TO accounting_worker;
CREATE POLICY kernel_pulse ON accounting.kernel_consumer_signals FOR ALL TO accounting_worker
 USING (at_ms >= 0) WITH CHECK (at_ms >= 0);

CREATE OR REPLACE FUNCTION accounting.kernel_last_signal(target_key text)
RETURNS bigint LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,accounting
AS $$ SELECT at_ms FROM accounting.kernel_consumer_signals WHERE scope_key=target_key $$;
REVOKE ALL ON FUNCTION accounting.kernel_last_signal(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION accounting.kernel_last_signal(text) TO accounting_app;

-- Dispatch can append exactly the fenced terminal event, no command data or evidence access.
GRANT INSERT(run_id,seq,state,code,at_ms) ON accounting.kernel_events TO accounting_worker;
CREATE POLICY kernel_stop_event ON accounting.kernel_events FOR INSERT TO accounting_worker
 WITH CHECK (
   ((state='failed' AND code IN ('failed','timeout','queue_timeout')) OR
     (state IN ('revoked','stale') AND code=state))
   AND EXISTS (SELECT 1 FROM accounting.kernel_runs r
     WHERE r.id=kernel_events.run_id AND r.state=kernel_events.state
       AND r.version=kernel_events.seq AND r.updated_ms=kernel_events.at_ms AND r.lease_until=0)
 );
