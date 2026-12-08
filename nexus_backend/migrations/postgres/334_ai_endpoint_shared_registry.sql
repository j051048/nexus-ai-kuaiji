-- compatibility: incremental
-- Transitional first-come shared registration for trusted AI endpoints.
--
-- The pre-scope global UNIQUE(protocol,host,port,path_prefix) is intentionally
-- retained: it is the uniqueness of the shared registry, not a per-firm
-- idempotency key.  A firm that registers an already-known supplier URL gets a
-- row in ai_endpoint_firm_aliases instead of a second endpoint row.  The
-- endpoint keeps its original owner; the alias is what makes it usable by the
-- second firm.  After 90 days the aliases can be audited and split or retired,
-- and the global constraint tightened by a later migration.  Nothing here
-- invents a historical owner: rows whose firm_id is NULL stay pending.

CREATE TABLE IF NOT EXISTS accounting.ai_endpoint_url_registry(
 protocol TEXT NOT NULL CHECK(protocol IN('https','http')),
 host TEXT NOT NULL,
 port INTEGER NOT NULL CHECK(port BETWEEN 1 AND 65535),
 path_prefix TEXT NOT NULL DEFAULT '',
 endpoint_id TEXT NOT NULL REFERENCES accounting.ai_trusted_endpoints(id),
 first_firm_id TEXT REFERENCES accounting.firms(id),
 created_at TEXT NOT NULL,
 PRIMARY KEY(protocol,host,port,path_prefix),
 UNIQUE(endpoint_id)
);

INSERT INTO accounting.ai_endpoint_url_registry(
 protocol,host,port,path_prefix,endpoint_id,first_firm_id,created_at)
SELECT DISTINCT ON (protocol,host,port,path_prefix)
 protocol,host,port,path_prefix,id,firm_id,created_at
FROM accounting.ai_trusted_endpoints
ORDER BY protocol,host,port,path_prefix,created_at,id
ON CONFLICT (protocol,host,port,path_prefix) DO NOTHING;

CREATE TABLE IF NOT EXISTS accounting.ai_endpoint_firm_aliases(
 endpoint_id TEXT NOT NULL REFERENCES accounting.ai_trusted_endpoints(id),
 firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
 created_by TEXT REFERENCES accounting.users(id),
 created_at TEXT NOT NULL,
 PRIMARY KEY(endpoint_id,firm_id)
);

INSERT INTO accounting.ai_endpoint_firm_aliases(endpoint_id,firm_id,created_by,created_at)
SELECT e.id,e.firm_id,e.created_by,e.created_at
FROM accounting.ai_trusted_endpoints e
WHERE e.firm_id IS NOT NULL
ON CONFLICT (endpoint_id,firm_id) DO NOTHING;

ALTER TABLE accounting.ai_endpoint_url_registry ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.ai_endpoint_url_registry FORCE ROW LEVEL SECURITY;
GRANT SELECT, INSERT ON accounting.ai_endpoint_url_registry TO accounting_app;
DROP POLICY IF EXISTS ai_endpoint_url_registry_read ON accounting.ai_endpoint_url_registry;
DROP POLICY IF EXISTS ai_endpoint_url_registry_insert ON accounting.ai_endpoint_url_registry;
CREATE POLICY ai_endpoint_url_registry_read ON accounting.ai_endpoint_url_registry
  FOR SELECT TO accounting_app USING (true);
CREATE POLICY ai_endpoint_url_registry_insert ON accounting.ai_endpoint_url_registry
  FOR INSERT TO accounting_app WITH CHECK (true);

ALTER TABLE accounting.ai_endpoint_firm_aliases ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.ai_endpoint_firm_aliases FORCE ROW LEVEL SECURITY;
GRANT SELECT, INSERT ON accounting.ai_endpoint_firm_aliases TO accounting_app;
DROP POLICY IF EXISTS ai_endpoint_firm_aliases_read ON accounting.ai_endpoint_firm_aliases;
DROP POLICY IF EXISTS ai_endpoint_firm_aliases_insert ON accounting.ai_endpoint_firm_aliases;
CREATE POLICY ai_endpoint_firm_aliases_read ON accounting.ai_endpoint_firm_aliases
  FOR SELECT TO accounting_app
  USING (firm_id = accounting.actor_firm());
CREATE POLICY ai_endpoint_firm_aliases_insert ON accounting.ai_endpoint_firm_aliases
  FOR INSERT TO accounting_app
  WITH CHECK (firm_id = accounting.actor_firm());

-- A firm may read an endpoint it has aliased even though the row is owned by
-- the first registrant.  Existing firm/shared policies still apply (permissive
-- policies are OR-ed).
DROP POLICY IF EXISTS ai_trusted_endpoints_tenant_alias_read ON accounting.ai_trusted_endpoints;
CREATE POLICY ai_trusted_endpoints_tenant_alias_read ON accounting.ai_trusted_endpoints
  FOR SELECT TO accounting_app
  USING (EXISTS (
    SELECT 1 FROM accounting.ai_endpoint_firm_aliases a
    WHERE a.endpoint_id = accounting.ai_trusted_endpoints.id
      AND a.firm_id = accounting.actor_firm()
  ));

-- Shared declarations remain an explicit operator action; keep the policies
-- introduced by migration 334's predecessor.
ALTER TABLE accounting.ai_endpoint_shared_declarations ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.ai_endpoint_shared_declarations FORCE ROW LEVEL SECURITY;
GRANT SELECT, INSERT ON accounting.ai_endpoint_shared_declarations TO accounting_app;
DROP POLICY IF EXISTS ai_endpoint_shared_declarations_read ON accounting.ai_endpoint_shared_declarations;
DROP POLICY IF EXISTS ai_endpoint_shared_declarations_insert ON accounting.ai_endpoint_shared_declarations;
CREATE POLICY ai_endpoint_shared_declarations_read ON accounting.ai_endpoint_shared_declarations
  FOR SELECT TO accounting_app USING (true);
CREATE POLICY ai_endpoint_shared_declarations_insert ON accounting.ai_endpoint_shared_declarations
  FOR INSERT TO accounting_app WITH CHECK (true);
