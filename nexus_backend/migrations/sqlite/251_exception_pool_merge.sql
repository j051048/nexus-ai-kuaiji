-- compatibility: incremental
-- P2 B8 follow-up: explicit merge of duplicate exception pool items that came
-- from different sources. A manager merges a duplicate item into a surviving
-- target item; the duplicate keeps its own sources, events and traces (nothing
-- is deleted or moved) and is closed as resolved/duplicate pointing at the
-- target. The merged link is immutable once written and may only target an
-- unmerged item in the same company.

ALTER TABLE exception_pool_items ADD COLUMN merged_into TEXT REFERENCES exception_pool_items(id);
ALTER TABLE exception_pool_items ADD COLUMN merged_at TEXT;
ALTER TABLE exception_pool_items ADD COLUMN merged_by TEXT REFERENCES users(id);

CREATE INDEX IF NOT EXISTS idx_exception_pool_items_merged_into
    ON exception_pool_items (merged_into);

CREATE TRIGGER IF NOT EXISTS exception_pool_items_merge_guard
BEFORE UPDATE ON exception_pool_items
WHEN NEW.merged_into IS NOT OLD.merged_into
    OR NEW.merged_at IS NOT OLD.merged_at
    OR NEW.merged_by IS NOT OLD.merged_by
    OR (NEW.merged_into IS NOT NULL AND (
        NEW.merged_at IS NULL
        OR NEW.merged_by IS NULL
        OR NEW.status <> 'resolved'
        OR NEW.resolution_code IS NOT 'duplicate'
        OR NEW.resolution_note IS NULL
        OR length(trim(NEW.resolution_note)) < 2
    ))
BEGIN
    SELECT CASE
        WHEN NEW.merged_into IS NULL
            OR NEW.merged_into = NEW.id
            OR NEW.merged_at IS NULL
            OR NEW.merged_by IS NULL
            OR OLD.merged_into IS NOT NULL
        THEN RAISE(ABORT, 'exception pool merge link is immutable and requires target, time and actor')
        WHEN NEW.merged_into IS NOT NULL AND (
            NEW.status <> 'resolved'
            OR NEW.resolution_code IS NOT 'duplicate'
            OR NEW.resolution_note IS NULL
            OR length(trim(NEW.resolution_note)) < 2
        )
        THEN RAISE(ABORT, 'merged exception pool item must be resolved as duplicate with a note')
        WHEN NOT EXISTS (
            SELECT 1 FROM exception_pool_items t
            WHERE t.id = NEW.merged_into
              AND t.firm_id = NEW.firm_id
              AND t.company_id = NEW.company_id
              AND t.merged_into IS NULL
        )
        THEN RAISE(ABORT, 'exception pool merge target must be an unmerged item in the same company')
    END;
END;
