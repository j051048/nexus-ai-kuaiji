-- compatibility: incremental
-- OPT06 集团合并底稿来源冻结、发布与导出适用性（镜像 269_opt06_workpaper_freeze.sql）。
-- 历史底稿新增列保持 NULL，不补造；冻结清单与发布留痕由触发器保护。
SET LOCAL search_path=accounting,pg_catalog;

ALTER TABLE accounting.group_consolidation_workpapers ADD COLUMN IF NOT EXISTS freeze_version INTEGER CHECK (freeze_version IS NULL OR freeze_version >= 1);
ALTER TABLE accounting.group_consolidation_workpapers ADD COLUMN IF NOT EXISTS frozen_at TEXT;
ALTER TABLE accounting.group_consolidation_workpapers ADD COLUMN IF NOT EXISTS manifest_json TEXT CHECK (manifest_json IS NULL OR char_length(manifest_json) BETWEEN 2 AND 2000000);
ALTER TABLE accounting.group_consolidation_workpapers ADD COLUMN IF NOT EXISTS manifest_sha256 TEXT CHECK (manifest_sha256 IS NULL OR char_length(manifest_sha256) = 64);
ALTER TABLE accounting.group_consolidation_workpapers ADD COLUMN IF NOT EXISTS publish_note TEXT NOT NULL DEFAULT '' CHECK (char_length(publish_note) <= 1000);
ALTER TABLE accounting.group_consolidation_workpapers ADD COLUMN IF NOT EXISTS published_by TEXT REFERENCES accounting.users(id);
ALTER TABLE accounting.group_consolidation_workpapers ADD COLUMN IF NOT EXISTS published_at TEXT;
CREATE INDEX IF NOT EXISTS idx_group_consolidation_workpapers_published
    ON accounting.group_consolidation_workpapers (firm_id, group_id, period, status, published_at);

CREATE OR REPLACE FUNCTION accounting.group_consolidation_workpapers_freeze_guard()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NOT (
            (NEW.freeze_version IS NULL AND NEW.frozen_at IS NULL AND NEW.manifest_json IS NULL AND NEW.manifest_sha256 IS NULL)
            OR (NEW.freeze_version IS NOT NULL AND NEW.freeze_version >= 1 AND NEW.frozen_at IS NOT NULL
                AND NEW.manifest_json IS NOT NULL AND char_length(NEW.manifest_json) BETWEEN 2 AND 2000000
                AND NEW.manifest_sha256 IS NOT NULL AND char_length(NEW.manifest_sha256) = 64)
        ) OR NEW.published_by IS NOT NULL OR NEW.published_at IS NOT NULL OR NEW.publish_note <> '' THEN
            RAISE EXCEPTION 'workpaper freeze manifest must be complete or legacy' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.freeze_version IS DISTINCT FROM OLD.freeze_version OR NEW.frozen_at IS DISTINCT FROM OLD.frozen_at
        OR NEW.manifest_json IS DISTINCT FROM OLD.manifest_json OR NEW.manifest_sha256 IS DISTINCT FROM OLD.manifest_sha256 THEN
        RAISE EXCEPTION 'workpaper freeze manifest is immutable and never backfilled' USING ERRCODE='23514';
    END IF;
    IF NEW.publish_note IS DISTINCT FROM OLD.publish_note OR NEW.published_by IS DISTINCT FROM OLD.published_by
        OR NEW.published_at IS DISTINCT FROM OLD.published_at THEN
        IF OLD.published_at IS NOT NULL THEN
            RAISE EXCEPTION 'workpaper publication is immutable' USING ERRCODE='23514';
        END IF;
        IF OLD.status <> 'reviewed' OR NEW.status <> 'reviewed' THEN
            RAISE EXCEPTION 'workpaper can only be published after independent review' USING ERRCODE='23514';
        END IF;
        IF NEW.published_by IS NULL OR NEW.published_at IS NULL THEN
            RAISE EXCEPTION 'workpaper publication requires publisher and timestamp' USING ERRCODE='23514';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.group_consolidation_workpapers_freeze_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS group_consolidation_workpapers_freeze_guard_trg ON accounting.group_consolidation_workpapers;
CREATE TRIGGER group_consolidation_workpapers_freeze_guard_trg
    BEFORE INSERT OR UPDATE ON accounting.group_consolidation_workpapers
    FOR EACH ROW EXECUTE FUNCTION accounting.group_consolidation_workpapers_freeze_guard();
