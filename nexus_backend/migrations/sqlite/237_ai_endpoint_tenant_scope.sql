-- compatibility: incremental
-- P0-02A: scope trusted AI endpoints to the firm that registered them.
-- SQLite has no RLS; the service layer filters by firm_id and the column is
-- nullable so pre-existing rows remain shared reference data (read-only in the
-- service because only NULL rows are visible to every firm).

ALTER TABLE ai_trusted_endpoints ADD COLUMN firm_id TEXT REFERENCES firms(id);
