-- compatibility: incremental
-- Transitional first-come shared registration (SQLite mirror of PG 334).
-- The original UNIQUE(protocol,host,port,path_prefix) stays in place.  A
-- second firm registering the same URL receives an alias to the first row;
-- it never creates a duplicate endpoint and never claims ownership.
CREATE TABLE IF NOT EXISTS ai_endpoint_url_registry(
 protocol TEXT NOT NULL CHECK(protocol IN('https','http')),
 host TEXT NOT NULL,
 port INTEGER NOT NULL CHECK(port BETWEEN 1 AND 65535),
 path_prefix TEXT NOT NULL DEFAULT '',
 endpoint_id TEXT NOT NULL UNIQUE REFERENCES ai_trusted_endpoints(id),
 first_firm_id TEXT REFERENCES firms(id),
 created_at TEXT NOT NULL,
 PRIMARY KEY(protocol,host,port,path_prefix)
);

INSERT OR IGNORE INTO ai_endpoint_url_registry(
 protocol,host,port,path_prefix,endpoint_id,first_firm_id,created_at)
SELECT protocol,host,port,path_prefix,id,firm_id,created_at
FROM ai_trusted_endpoints
ORDER BY created_at,id;

CREATE TABLE IF NOT EXISTS ai_endpoint_firm_aliases(
 endpoint_id TEXT NOT NULL REFERENCES ai_trusted_endpoints(id),
 firm_id TEXT NOT NULL REFERENCES firms(id),
 created_by TEXT REFERENCES users(id),
 created_at TEXT NOT NULL,
 PRIMARY KEY(endpoint_id,firm_id)
);

INSERT OR IGNORE INTO ai_endpoint_firm_aliases(endpoint_id,firm_id,created_by,created_at)
SELECT id,firm_id,created_by,created_at FROM ai_trusted_endpoints WHERE firm_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS ai_endpoint_firm_aliases_firm
  ON ai_endpoint_firm_aliases(firm_id,endpoint_id);
CREATE INDEX IF NOT EXISTS ai_trusted_endpoints_visibility
  ON ai_trusted_endpoints(ownership,firm_id);
