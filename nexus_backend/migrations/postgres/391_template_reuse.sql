-- compatibility: incremental
-- Target-side review evidence for an inactive, detached template. No source identifiers.
CREATE TABLE accounting.journal_template_copies (
 template_id TEXT PRIMARY KEY,
 book_id TEXT NOT NULL, firm_id TEXT NOT NULL, company_id TEXT NOT NULL,
 target_digest TEXT NOT NULL CHECK(length(target_digest)=64),
 created_by TEXT NOT NULL REFERENCES accounting.users(id),
 created_at TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected')),
 reviewed_by TEXT REFERENCES accounting.users(id), reviewed_at TEXT, reason TEXT,
 CHECK((status='pending' AND reviewed_by IS NULL AND reviewed_at IS NULL AND reason IS NULL)
    OR (status<>'pending' AND reviewed_by IS NOT NULL AND reviewed_by<>created_by
        AND reviewed_at IS NOT NULL AND reason IS NOT NULL AND length(trim(reason)) BETWEEN 3 AND 200)),
 FOREIGN KEY(book_id,firm_id,company_id) REFERENCES accounting.books(id,firm_id,company_id),
 FOREIGN KEY(template_id,book_id) REFERENCES accounting.journal_templates(id,book_id)
);
CREATE INDEX template_copy_book ON accounting.journal_template_copies(book_id,status);
ALTER TABLE accounting.journal_template_copies ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.journal_template_copies FORCE ROW LEVEL SECURITY;
REVOKE ALL ON accounting.journal_template_copies FROM PUBLIC,accounting_app,accounting_worker,accounting_projection,accounting_system;
GRANT SELECT,INSERT ON accounting.journal_template_copies TO accounting_app;
GRANT UPDATE(status,reviewed_by,reviewed_at,reason) ON accounting.journal_template_copies TO accounting_app;
CREATE POLICY template_copy_read ON accounting.journal_template_copies FOR SELECT TO accounting_app
 USING(firm_id=accounting.actor_firm() AND accounting.book_allowed(book_id));
CREATE POLICY template_copy_insert ON accounting.journal_template_copies FOR INSERT TO accounting_app
 WITH CHECK(firm_id=accounting.actor_firm() AND accounting.firm_manager(firm_id)
  AND accounting.book_review_allowed(book_id) AND status='pending' AND created_by=accounting.actor_user()
  AND EXISTS(SELECT 1 FROM accounting.journal_templates t WHERE t.id=journal_template_copies.template_id
     AND t.book_id=journal_template_copies.book_id AND t.current_version=1 AND t.active=0
     AND t.created_by=accounting.actor_user()));
CREATE POLICY template_copy_decide ON accounting.journal_template_copies FOR UPDATE TO accounting_app
 USING(firm_id=accounting.actor_firm() AND status='pending' AND created_by<>accounting.actor_user()
    AND accounting.book_review_allowed(book_id))
 WITH CHECK(status IN ('approved','rejected') AND reviewed_by=accounting.actor_user()
    AND EXISTS(SELECT 1 FROM accounting.periods p WHERE p.book_id=journal_template_copies.book_id AND p.status='open'));
DROP TRIGGER IF EXISTS template_copy_scope ON accounting.journal_template_copies;
CREATE TRIGGER template_copy_scope BEFORE INSERT OR UPDATE ON accounting.journal_template_copies
 FOR EACH ROW WHEN (current_user='accounting_app') EXECUTE FUNCTION accounting.company_write_table_guard();
CREATE OR REPLACE FUNCTION accounting.guard_pending_template_copy() RETURNS trigger LANGUAGE plpgsql
 SET search_path=pg_catalog,accounting,pg_temp AS $$
 BEGIN
   IF EXISTS(SELECT 1 FROM accounting.journal_template_copies c WHERE c.template_id=OLD.id AND c.status<>'approved') THEN
     RAISE EXCEPTION 'template copy needs independent approval' USING ERRCODE='42501';
   END IF;
   RETURN NEW;
 END
$$;
REVOKE ALL ON FUNCTION accounting.guard_pending_template_copy() FROM PUBLIC;
DROP TRIGGER IF EXISTS template_copy_review ON accounting.journal_templates;
CREATE TRIGGER template_copy_review BEFORE UPDATE ON accounting.journal_templates
 FOR EACH ROW EXECUTE FUNCTION accounting.guard_pending_template_copy();
