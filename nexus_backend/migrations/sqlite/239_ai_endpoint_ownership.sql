-- compatibility: incremental
-- R04: a pre-upgrade endpoint row only belongs to a firm when there is one
-- trustworthy owner.  Creator in several firms, no creator, or a creator who
-- was not a firm manager stays "pending": audited, hidden, and unusable for
-- egress until an operator resolves it.  Shared rows need an explicit,
-- audited declaration; they are never inferred from a NULL firm_id.

ALTER TABLE ai_trusted_endpoints
  ADD COLUMN ownership TEXT NOT NULL DEFAULT 'pending'
  CHECK(ownership IN ('firm','shared','pending'));
ALTER TABLE ai_trusted_endpoints
  ADD COLUMN ownership_reason TEXT NOT NULL DEFAULT '';

CREATE TABLE ai_endpoint_shared_declarations(
 protocol TEXT NOT NULL CHECK(protocol IN('https','http')),
 host TEXT NOT NULL,
 port INTEGER NOT NULL CHECK(port BETWEEN 1 AND 65535),
 path_prefix TEXT NOT NULL DEFAULT '',
 reason TEXT NOT NULL CHECK(length(trim(reason)) BETWEEN 3 AND 1000),
 declared_by TEXT NOT NULL,
 declared_at TEXT NOT NULL,
 PRIMARY KEY(protocol,host,port,path_prefix)
);

UPDATE ai_trusted_endpoints
SET ownership='firm',
    ownership_reason='existing_firm_scope'
WHERE firm_id IS NOT NULL;

UPDATE ai_trusted_endpoints
SET firm_id=(SELECT m.firm_id FROM memberships m WHERE m.user_id=created_by),
    ownership='firm',
    ownership_reason='single_manager_membership'
WHERE firm_id IS NULL
  AND (SELECT COUNT(*) FROM memberships m WHERE m.user_id=created_by)=1
  AND (SELECT m.role FROM memberships m WHERE m.user_id=created_by)
      IN ('owner','admin');

UPDATE ai_trusted_endpoints
SET ownership='shared', ownership_reason='explicit_declaration'
WHERE firm_id IS NULL AND ownership='pending'
  AND EXISTS(
    SELECT 1 FROM ai_endpoint_shared_declarations d
    WHERE d.protocol=ai_trusted_endpoints.protocol
      AND d.host=ai_trusted_endpoints.host
      AND d.port=ai_trusted_endpoints.port
      AND d.path_prefix=ai_trusted_endpoints.path_prefix
  );

UPDATE ai_trusted_endpoints
SET ownership_reason=CASE
    WHEN created_by IS NULL OR trim(created_by)='' THEN 'missing_creator'
    WHEN (SELECT COUNT(*) FROM memberships m WHERE m.user_id=created_by)>1 THEN 'creator_in_multiple_firms'
    ELSE 'creator_not_manager'
  END
WHERE ownership='pending';

CREATE INDEX ai_trusted_endpoints_visibility
  ON ai_trusted_endpoints(ownership,firm_id);
