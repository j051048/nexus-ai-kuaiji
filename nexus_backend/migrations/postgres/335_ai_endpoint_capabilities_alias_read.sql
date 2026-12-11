-- compatibility: incremental
-- First-come shared registrations: a firm that aliased another firm's endpoint
-- must be able to read the endpoint's declared capabilities (for policy
-- selection and worker resolution).  Writes stay owner-only.

DROP POLICY IF EXISTS ai_endpoint_capabilities_tenant ON accounting.ai_endpoint_capabilities;

CREATE POLICY ai_endpoint_capabilities_tenant ON accounting.ai_endpoint_capabilities
  FOR ALL TO accounting_app
  USING (EXISTS (
    SELECT 1 FROM accounting.ai_trusted_endpoints e
    WHERE e.id=endpoint_id
      AND (
        e.ownership='shared'
        OR (
          e.ownership='firm'
          AND (
            e.firm_id=accounting.actor_firm()
            OR EXISTS (
              SELECT 1 FROM accounting.ai_endpoint_firm_aliases a
              WHERE a.endpoint_id=e.id AND a.firm_id=accounting.actor_firm()
            )
          )
        )
      )
  ))
  WITH CHECK (EXISTS (
    SELECT 1 FROM accounting.ai_trusted_endpoints e
    WHERE e.id=endpoint_id AND e.ownership='firm' AND e.firm_id=accounting.actor_firm()
  ));
