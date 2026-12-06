-- compatibility: incremental
-- P0-02A: an endpoint registered by firm A must not be visible or writable by
-- firm B. Existing rows stay NULL (= platform-shared reference data, readable
-- by every firm and writable only by migrations/operations), so a deployment
-- never silently grants one firm authority over another firm's endpoint.

ALTER TABLE accounting.ai_trusted_endpoints
  ADD COLUMN IF NOT EXISTS firm_id TEXT REFERENCES accounting.firms(id);

-- Replace the pre-tenant PUBLIC policies installed by 263.
DROP POLICY IF EXISTS ai_trusted_endpoints_runtime ON accounting.ai_trusted_endpoints;
DROP POLICY IF EXISTS ai_endpoint_capabilities_runtime ON accounting.ai_endpoint_capabilities;

CREATE POLICY ai_trusted_endpoints_tenant_read ON accounting.ai_trusted_endpoints
  FOR SELECT TO accounting_app
  USING (firm_id IS NULL OR firm_id = accounting.actor_firm());

CREATE POLICY ai_trusted_endpoints_tenant_insert ON accounting.ai_trusted_endpoints
  FOR INSERT TO accounting_app
  WITH CHECK (firm_id IS NOT NULL AND firm_id = accounting.actor_firm());

-- No UPDATE/DELETE policy on purpose: the directory is append-only for firms.

CREATE POLICY ai_endpoint_capabilities_tenant ON accounting.ai_endpoint_capabilities
  FOR ALL TO accounting_app
  USING (EXISTS (
    SELECT 1 FROM accounting.ai_trusted_endpoints e
    WHERE e.id = endpoint_id
      AND (e.firm_id IS NULL OR e.firm_id = accounting.actor_firm())
  ))
  WITH CHECK (EXISTS (
    SELECT 1 FROM accounting.ai_trusted_endpoints e
    WHERE e.id = endpoint_id AND e.firm_id = accounting.actor_firm()
  ));
