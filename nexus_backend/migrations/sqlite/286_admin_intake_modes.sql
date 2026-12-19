-- compatibility: incremental
-- The source of documents changes the setup checklist, never permissions.
CREATE TABLE admin_intake_modes (
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    mode TEXT NOT NULL CHECK (mode IN ('internal','file','interface','mixed')),
    version INTEGER NOT NULL CHECK (version > 0),
    updated_by TEXT NOT NULL REFERENCES users(id),
    updated_at TEXT NOT NULL,
    PRIMARY KEY(firm_id,company_id)
);
