-- compatibility: incremental
-- Target-side review evidence for an inactive, detached template. No source identifiers.
CREATE TABLE journal_template_copies (
 template_id TEXT PRIMARY KEY,
 book_id TEXT NOT NULL, firm_id TEXT NOT NULL, company_id TEXT NOT NULL,
 target_digest TEXT NOT NULL CHECK(length(target_digest)=64),
 created_by TEXT NOT NULL REFERENCES users(id),
 created_at TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected')),
 reviewed_by TEXT REFERENCES users(id), reviewed_at TEXT, reason TEXT,
 CHECK((status='pending' AND reviewed_by IS NULL AND reviewed_at IS NULL AND reason IS NULL)
    OR (status<>'pending' AND reviewed_by IS NOT NULL AND reviewed_by<>created_by
        AND reviewed_at IS NOT NULL AND reason IS NOT NULL AND length(trim(reason)) BETWEEN 3 AND 200)),
 FOREIGN KEY(book_id,firm_id,company_id) REFERENCES books(id,firm_id,company_id),
 FOREIGN KEY(template_id,book_id) REFERENCES journal_templates(id,book_id)
);
CREATE INDEX template_copy_book ON journal_template_copies(book_id,status);
CREATE TRIGGER template_copy_immutable BEFORE UPDATE ON journal_template_copies
WHEN OLD.status<>'pending' OR NEW.status='pending'
 OR (OLD.template_id,OLD.book_id,OLD.company_id,OLD.firm_id,OLD.target_digest,OLD.created_by,OLD.created_at)
  IS NOT (NEW.template_id,NEW.book_id,NEW.company_id,NEW.firm_id,NEW.target_digest,NEW.created_by,NEW.created_at)
BEGIN SELECT RAISE(ABORT,'immutable template copy'); END;
CREATE TRIGGER template_copy_retain BEFORE DELETE ON journal_template_copies
BEGIN SELECT RAISE(ABORT,'immutable template copy'); END;
CREATE TRIGGER template_copy_review BEFORE UPDATE ON journal_templates
WHEN EXISTS(SELECT 1 FROM journal_template_copies c WHERE c.template_id=OLD.id AND c.status<>'approved')
BEGIN SELECT RAISE(ABORT,'template copy needs independent approval'); END;
