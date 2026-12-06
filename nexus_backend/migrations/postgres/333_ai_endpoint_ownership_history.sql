-- compatibility: incremental
--
-- R04 review: a creator's *current* job title cannot prove where an endpoint
-- was registered.  The same person may have been a manager of another firm at
-- registration time, or may have moved firms afterwards.  Migration 332 could
-- only see today's memberships, so its single-manager inference is not
-- trustworthy historical evidence.  Revert it to "pending" and keep the
-- original creator/created_at for a human/authorized inventory.  Explicit
-- firm_id scope and explicit platform declarations are preserved.
UPDATE accounting.ai_trusted_endpoints
SET firm_id = NULL,
    ownership = 'pending',
    ownership_reason = 'historical_membership_ambiguous'
WHERE ownership = 'firm'
  AND ownership_reason = 'single_manager_membership';
