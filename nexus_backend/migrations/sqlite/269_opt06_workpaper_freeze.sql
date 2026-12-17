-- compatibility: incremental
-- OPT06 集团合并底稿来源冻结、发布与导出适用性：
-- 冻结来源清单与稳定指纹（freeze_version/frozen_at/manifest_json/manifest_sha256），
-- 发布留痕（publish_note/published_by/published_at）。历史底稿新增列保持 NULL，不补造。
ALTER TABLE group_consolidation_workpapers ADD COLUMN freeze_version INTEGER CHECK (freeze_version IS NULL OR freeze_version >= 1);
ALTER TABLE group_consolidation_workpapers ADD COLUMN frozen_at TEXT;
ALTER TABLE group_consolidation_workpapers ADD COLUMN manifest_json TEXT CHECK (manifest_json IS NULL OR length(manifest_json) BETWEEN 2 AND 2000000);
ALTER TABLE group_consolidation_workpapers ADD COLUMN manifest_sha256 TEXT CHECK (manifest_sha256 IS NULL OR length(manifest_sha256) = 64);
ALTER TABLE group_consolidation_workpapers ADD COLUMN publish_note TEXT NOT NULL DEFAULT '' CHECK (length(publish_note) <= 1000);
ALTER TABLE group_consolidation_workpapers ADD COLUMN published_by TEXT REFERENCES users(id);
ALTER TABLE group_consolidation_workpapers ADD COLUMN published_at TEXT;

CREATE TRIGGER IF NOT EXISTS group_consolidation_workpapers_freeze_insert_guard
BEFORE INSERT ON group_consolidation_workpapers
WHEN NOT (
    (NEW.freeze_version IS NULL AND NEW.frozen_at IS NULL AND NEW.manifest_json IS NULL AND NEW.manifest_sha256 IS NULL)
    OR (NEW.freeze_version IS NOT NULL AND NEW.freeze_version >= 1 AND NEW.frozen_at IS NOT NULL
        AND NEW.manifest_json IS NOT NULL AND length(NEW.manifest_json) BETWEEN 2 AND 2000000
        AND NEW.manifest_sha256 IS NOT NULL AND length(NEW.manifest_sha256) = 64)
) OR NEW.published_by IS NOT NULL OR NEW.published_at IS NOT NULL OR NEW.publish_note <> ''
BEGIN
    SELECT RAISE(ABORT, 'workpaper freeze manifest must be complete or legacy');
END;

CREATE TRIGGER IF NOT EXISTS group_consolidation_workpapers_freeze_guard
BEFORE UPDATE OF freeze_version, frozen_at, manifest_json, manifest_sha256
ON group_consolidation_workpapers
WHEN NEW.freeze_version IS NOT OLD.freeze_version OR NEW.frozen_at IS NOT OLD.frozen_at
    OR NEW.manifest_json IS NOT OLD.manifest_json OR NEW.manifest_sha256 IS NOT OLD.manifest_sha256
BEGIN
    SELECT RAISE(ABORT, 'workpaper freeze manifest is immutable and never backfilled');
END;

CREATE TRIGGER IF NOT EXISTS group_consolidation_workpapers_publish_guard
BEFORE UPDATE OF publish_note, published_by, published_at
ON group_consolidation_workpapers
WHEN NEW.publish_note IS NOT OLD.publish_note OR NEW.published_by IS NOT OLD.published_by
    OR NEW.published_at IS NOT OLD.published_at
BEGIN
    SELECT CASE WHEN OLD.published_at IS NOT NULL THEN RAISE(ABORT, 'workpaper publication is immutable') END;
    SELECT CASE WHEN OLD.status <> 'reviewed' OR NEW.status <> 'reviewed' THEN RAISE(ABORT, 'workpaper can only be published after independent review') END;
    SELECT CASE WHEN NEW.published_by IS NULL OR NEW.published_at IS NULL THEN RAISE(ABORT, 'workpaper publication requires publisher and timestamp') END;
END;
