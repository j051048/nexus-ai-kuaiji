-- compatibility: incremental
-- P2 B8 follow-up: explicit merge of duplicate exception pool items that came
-- from different sources. A manager merges a duplicate item into a surviving
-- target item; the duplicate keeps its own sources, events and traces (nothing
-- is deleted or moved) and is closed as resolved/duplicate pointing at the
-- target. The merged link is immutable once written and may only target an
-- unmerged item in the same company.
SET LOCAL search_path=accounting,pg_catalog;

ALTER TABLE accounting.exception_pool_items
    ADD COLUMN IF NOT EXISTS merged_into TEXT REFERENCES accounting.exception_pool_items(id);
ALTER TABLE accounting.exception_pool_items
    ADD COLUMN IF NOT EXISTS merged_at TEXT;
ALTER TABLE accounting.exception_pool_items
    ADD COLUMN IF NOT EXISTS merged_by TEXT REFERENCES accounting.users(id);

CREATE INDEX IF NOT EXISTS idx_exception_pool_items_merged_into
    ON accounting.exception_pool_items (merged_into);

CREATE OR REPLACE FUNCTION accounting.exception_pool_items_merge_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = accounting, pg_catalog
AS $$
BEGIN
    IF NEW.merged_into IS DISTINCT FROM OLD.merged_into
        OR NEW.merged_at IS DISTINCT FROM OLD.merged_at
        OR NEW.merged_by IS DISTINCT FROM OLD.merged_by THEN
        IF NEW.merged_into IS NULL
            OR NEW.merged_into = NEW.id
            OR NEW.merged_at IS NULL
            OR NEW.merged_by IS NULL
            OR OLD.merged_into IS NOT NULL THEN
            RAISE EXCEPTION 'exception pool merge link is immutable and requires target, time and actor'
                USING ERRCODE = '55000';
        END IF;
        IF NEW.status <> 'resolved'
            OR NEW.resolution_code IS DISTINCT FROM 'duplicate'
            OR NEW.resolution_note IS NULL
            OR char_length(btrim(NEW.resolution_note)) < 2 THEN
            RAISE EXCEPTION 'merged exception pool item must be resolved as duplicate with a note'
                USING ERRCODE = '55000';
        END IF;
        IF NOT EXISTS (
            SELECT 1 FROM accounting.exception_pool_items t
            WHERE t.id = NEW.merged_into
              AND t.firm_id = NEW.firm_id
              AND t.company_id = NEW.company_id
              AND t.merged_into IS NULL
        ) THEN
            RAISE EXCEPTION 'exception pool merge target must be an unmerged item in the same company'
                USING ERRCODE = '55000';
        END IF;
    END IF;
    IF NEW.merged_into IS NOT NULL AND (
        NEW.merged_at IS NULL
        OR NEW.merged_by IS NULL
        OR NEW.status <> 'resolved'
        OR NEW.resolution_code IS DISTINCT FROM 'duplicate'
        OR NEW.resolution_note IS NULL
        OR char_length(btrim(NEW.resolution_note)) < 2
    ) THEN
        RAISE EXCEPTION 'merged exception pool item must stay resolved as duplicate with a note'
            USING ERRCODE = '55000';
    END IF;
    RETURN NEW;
END;
$$;

REVOKE ALL ON FUNCTION accounting.exception_pool_items_merge_guard() FROM PUBLIC;

DROP TRIGGER IF EXISTS exception_pool_items_merge_guard_trg ON accounting.exception_pool_items;
CREATE TRIGGER exception_pool_items_merge_guard_trg
    BEFORE UPDATE ON accounting.exception_pool_items
    FOR EACH ROW EXECUTE FUNCTION accounting.exception_pool_items_merge_guard();
