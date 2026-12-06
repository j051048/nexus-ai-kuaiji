-- compatibility: incremental
-- R04: legacy trusted endpoints were registered before firm scoping.  A NULL
-- firm_id is not proof of a platform-shared endpoint, so ownership is
-- re-derived only from untrusted-free evidence: exactly one firm-manager
-- membership for the recorded creator.  Everything else is "pending" and is
-- neither readable by other firms nor usable for new egress.  Shared rows
-- require an explicit declaration row; a NULL firm_id alone is never enough.

ALTER TABLE accounting.ai_trusted_endpoints
  ADD COLUMN IF NOT EXISTS ownership TEXT NOT NULL DEFAULT 'pending'
  CHECK(ownership IN ('firm','shared','pending'));
ALTER TABLE accounting.ai_trusted_endpoints
  ADD COLUMN IF NOT EXISTS ownership_reason TEXT NOT NULL DEFAULT '';

CREATE TABLE IF NOT EXISTS accounting.ai_endpoint_shared_declarations(
 protocol TEXT NOT NULL CHECK(protocol IN('https','http')),
 host TEXT NOT NULL,
 port INTEGER NOT NULL CHECK(port BETWEEN 1 AND 65535),
 path_prefix TEXT NOT NULL DEFAULT '',
 reason TEXT NOT NULL CHECK(length(btrim(reason)) BETWEEN 3 AND 1000),
 declared_by TEXT NOT NULL,
 declared_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(protocol,host,port,path_prefix)
);

UPDATE accounting.ai_trusted_endpoints
SET ownership='firm', ownership_reason='existing_firm_scope'
WHERE firm_id IS NOT NULL;

WITH unique_manager AS (
  SELECT m.user_id, min(m.firm_id) AS firm_id
  FROM accounting.memberships m
  WHERE m.role IN ('owner','admin')
  GROUP BY m.user_id
  HAVING count(*)=1
)
UPDATE accounting.ai_trusted_endpoints e
SET firm_id=u.firm_id,
    ownership='firm',
    ownership_reason='single_manager_membership'
FROM unique_manager u
WHERE e.firm_id IS NULL AND e.created_by=u.user_id;

UPDATE accounting.ai_trusted_endpoints e
SET ownership='shared', ownership_reason='explicit_declaration'
WHERE e.firm_id IS NULL AND e.ownership='pending'
  AND EXISTS(
    SELECT 1 FROM accounting.ai_endpoint_shared_declarations d
    WHERE d.protocol=e.protocol AND d.host=e.host AND d.port=e.port
      AND d.path_prefix=e.path_prefix
  );

UPDATE accounting.ai_trusted_endpoints e
SET ownership_reason=CASE
    WHEN e.created_by IS NULL OR btrim(e.created_by)='' THEN 'missing_creator'
    WHEN (SELECT count(*) FROM accounting.memberships m WHERE m.user_id=e.created_by)>1
      THEN 'creator_in_multiple_firms'
    ELSE 'creator_not_manager'
  END
WHERE e.ownership='pending';

CREATE INDEX IF NOT EXISTS ai_trusted_endpoints_visibility
  ON accounting.ai_trusted_endpoints(ownership,firm_id);

DROP POLICY IF EXISTS ai_trusted_endpoints_tenant_read ON accounting.ai_trusted_endpoints;
DROP POLICY IF EXISTS ai_trusted_endpoints_tenant_insert ON accounting.ai_trusted_endpoints;
DROP POLICY IF EXISTS ai_endpoint_capabilities_tenant ON accounting.ai_endpoint_capabilities;

CREATE POLICY ai_trusted_endpoints_tenant_read ON accounting.ai_trusted_endpoints
  FOR SELECT TO accounting_app
  USING (
    ownership='shared'
    OR (ownership='firm' AND firm_id=accounting.actor_firm())
  );

CREATE POLICY ai_trusted_endpoints_tenant_insert ON accounting.ai_trusted_endpoints
  FOR INSERT TO accounting_app
  WITH CHECK (ownership='firm' AND firm_id=accounting.actor_firm());

CREATE POLICY ai_endpoint_capabilities_tenant ON accounting.ai_endpoint_capabilities
  FOR ALL TO accounting_app
  USING (EXISTS (
    SELECT 1 FROM accounting.ai_trusted_endpoints e
    WHERE e.id=endpoint_id
      AND (e.ownership='shared' OR (e.ownership='firm' AND e.firm_id=accounting.actor_firm()))
  ))
  WITH CHECK (EXISTS (
    SELECT 1 FROM accounting.ai_trusted_endpoints e
    WHERE e.id=endpoint_id AND e.ownership='firm' AND e.firm_id=accounting.actor_firm()
  ));
