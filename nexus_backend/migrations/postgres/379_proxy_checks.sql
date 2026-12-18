-- compatibility: incremental
CREATE TABLE IF NOT EXISTS accounting.writeoff_proxy_checks(
 id TEXT PRIMARY KEY,
 firm_id TEXT NOT NULL,
 company_id TEXT NOT NULL,
 book_id TEXT NOT NULL REFERENCES accounting.books(id),
 receipt_id TEXT NOT NULL REFERENCES accounting.writeoff_receipts(id),
 item_id TEXT NOT NULL REFERENCES accounting.subledger_items(id),
 document_id TEXT NOT NULL REFERENCES accounting.accounting_documents(id),
 version INTEGER NOT NULL CHECK(version>0),
 attachment_id TEXT NOT NULL REFERENCES accounting.accounting_document_attachments(id),
 sha256 TEXT NOT NULL CHECK(length(sha256)=64),
 amount_cents BIGINT NOT NULL CHECK(amount_cents>0),
 confirmed_by TEXT NOT NULL REFERENCES accounting.users(id),
 granted_at TEXT NOT NULL,
 reason TEXT NOT NULL CHECK(length(trim(reason)) BETWEEN 4 AND 300),
 created_at TEXT NOT NULL,
 UNIQUE(book_id,receipt_id,confirmed_by,granted_at,attachment_id,version)
);
CREATE INDEX IF NOT EXISTS wo_proxy_proof ON accounting.writeoff_proxy_checks(book_id,sha256);

ALTER TABLE accounting.writeoff_proxy_checks ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.writeoff_proxy_checks FORCE ROW LEVEL SECURITY;
REVOKE ALL ON accounting.writeoff_proxy_checks FROM PUBLIC,accounting_worker,accounting_system,accounting_projection,accounting_app;
GRANT SELECT,INSERT ON accounting.writeoff_proxy_checks TO accounting_app;
DROP POLICY IF EXISTS proxy_read ON accounting.writeoff_proxy_checks;
CREATE POLICY proxy_read ON accounting.writeoff_proxy_checks FOR SELECT TO accounting_app
 USING(firm_id=accounting.actor_firm() AND accounting.book_allowed(book_id));
DROP POLICY IF EXISTS proxy_insert ON accounting.writeoff_proxy_checks;
CREATE POLICY proxy_insert ON accounting.writeoff_proxy_checks FOR INSERT TO accounting_app
 WITH CHECK(firm_id=accounting.actor_firm() AND accounting.book_allowed(book_id)
 AND confirmed_by=accounting.actor_user()
 AND EXISTS(SELECT 1 FROM accounting.book_duty_roles d WHERE d.book_id=writeoff_proxy_checks.book_id
    AND d.company_id=writeoff_proxy_checks.company_id AND d.firm_id=writeoff_proxy_checks.firm_id
    AND d.user_id=accounting.actor_user() AND d.role='funds_operator' AND d.state='active'
    AND d.granted_at=writeoff_proxy_checks.granted_at)
 AND EXISTS(SELECT 1 FROM accounting.writeoff_receipts r WHERE r.id=receipt_id AND r.book_id=writeoff_proxy_checks.book_id AND r.direction='in' AND r.amount_cents=writeoff_proxy_checks.amount_cents)
 AND EXISTS(SELECT 1 FROM accounting.subledger_items i WHERE i.id=item_id AND i.book_id=writeoff_proxy_checks.book_id AND i.kind='receivable')
 AND EXISTS(SELECT 1 FROM accounting.accounting_documents d JOIN accounting.accounting_document_attachments a ON a.document_id=d.id
 WHERE d.id=writeoff_proxy_checks.document_id AND d.book_id=writeoff_proxy_checks.book_id AND d.version=writeoff_proxy_checks.version
 AND d.status='approved' AND a.id=writeoff_proxy_checks.attachment_id AND a.sha256=writeoff_proxy_checks.sha256));
DROP TRIGGER IF EXISTS wo_proxy_scope ON accounting.writeoff_proxy_checks;
CREATE TRIGGER wo_proxy_scope BEFORE INSERT OR UPDATE OR DELETE ON accounting.writeoff_proxy_checks
 FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
