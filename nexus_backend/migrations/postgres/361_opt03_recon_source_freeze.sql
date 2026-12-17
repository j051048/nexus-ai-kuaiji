-- compatibility: incremental
-- OPT03: mirrors 267_opt03_recon_source_freeze.sql. Freeze the reconciled source
-- scope/version and a stable fingerprint on every reconciliation run. Historical
-- runs stay NULL (never backfilled or fabricated) and cannot be signed off or
-- pass the deactivation gate until re-run on current sources.
SET LOCAL search_path=accounting,pg_catalog;

ALTER TABLE accounting.tplus_recon_runs ADD COLUMN IF NOT EXISTS freeze_version INTEGER;
ALTER TABLE accounting.tplus_recon_runs ADD COLUMN IF NOT EXISTS frozen_at TEXT;
ALTER TABLE accounting.tplus_recon_runs ADD COLUMN IF NOT EXISTS source_scope_json TEXT;
ALTER TABLE accounting.tplus_recon_runs ADD COLUMN IF NOT EXISTS snapshot_fingerprint TEXT;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'tplus_recon_runs_freeze_version_check'
          AND conrelid = 'accounting.tplus_recon_runs'::regclass
    ) THEN
        ALTER TABLE accounting.tplus_recon_runs
            ADD CONSTRAINT tplus_recon_runs_freeze_version_check
            CHECK (freeze_version IS NULL OR freeze_version >= 1);
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'tplus_recon_runs_snapshot_fingerprint_check'
          AND conrelid = 'accounting.tplus_recon_runs'::regclass
    ) THEN
        ALTER TABLE accounting.tplus_recon_runs
            ADD CONSTRAINT tplus_recon_runs_snapshot_fingerprint_check
            CHECK (snapshot_fingerprint IS NULL OR length(snapshot_fingerprint) = 64);
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_tplus_recon_runs_frozen
    ON accounting.tplus_recon_runs (task_id, snapshot_fingerprint);
