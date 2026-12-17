-- compatibility: incremental
-- OPT03: freeze the reconciled source scope/version and a stable fingerprint on
-- every reconciliation run. Historical runs are left untouched (NULL): missing
-- freeze evidence is never backfilled or fabricated and such legacy runs cannot
-- be signed off or pass the deactivation gate until re-run on current sources.
ALTER TABLE tplus_recon_runs ADD COLUMN freeze_version INTEGER
    CHECK (freeze_version IS NULL OR freeze_version >= 1);
ALTER TABLE tplus_recon_runs ADD COLUMN frozen_at TEXT;
ALTER TABLE tplus_recon_runs ADD COLUMN source_scope_json TEXT
    CHECK (source_scope_json IS NULL OR length(source_scope_json) <= 200000);
ALTER TABLE tplus_recon_runs ADD COLUMN snapshot_fingerprint TEXT
    CHECK (snapshot_fingerprint IS NULL OR length(snapshot_fingerprint) = 64);
CREATE INDEX idx_tplus_recon_runs_frozen ON tplus_recon_runs (task_id, snapshot_fingerprint);
