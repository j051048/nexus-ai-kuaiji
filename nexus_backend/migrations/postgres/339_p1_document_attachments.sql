-- compatibility: incremental
-- P1 document evidence attachments: immutable metadata linked to draft documents.
SET LOCAL search_path=accounting,pg_catalog;

CREATE TABLE IF NOT EXISTS accounting.accounting_document_attachments (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL,
    company_id TEXT NOT NULL,
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    document_id TEXT NOT NULL REFERENCES accounting.accounting_documents(id),
    storage_key TEXT NOT NULL UNIQUE,
    filename TEXT NOT NULL CHECK(length(trim(filename)) BETWEEN 1 AND 150),
    media_type TEXT NOT NULL,
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    size_bytes INTEGER NOT NULL CHECK(size_bytes>0),
    created_by TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    UNIQUE(id, document_id, book_id)
);

CREATE INDEX IF NOT EXISTS idx_accounting_document_attachments_document
    ON accounting.accounting_document_attachments (document_id, created_at, id);

ALTER TABLE accounting.accounting_document_attachments ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.accounting_document_attachments FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS accounting_document_attachments_read ON accounting.accounting_document_attachments;
CREATE POLICY accounting_document_attachments_read ON accounting.accounting_document_attachments
  FOR SELECT TO accounting_app
  USING (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id));

DROP POLICY IF EXISTS accounting_document_attachments_insert ON accounting.accounting_document_attachments;
CREATE POLICY accounting_document_attachments_insert ON accounting.accounting_document_attachments
  FOR INSERT TO accounting_app
  WITH CHECK (
    firm_id = accounting.actor_firm()
    AND accounting.book_allowed(book_id, true)
    AND created_by = accounting.actor_user()
  );

REVOKE ALL ON accounting.accounting_document_attachments
  FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.accounting_document_attachments TO accounting_app;

CREATE OR REPLACE FUNCTION accounting.accounting_document_attachments_no_update() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION 'document evidence attachments are immutable';
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS accounting_document_attachments_no_update ON accounting.accounting_document_attachments;
CREATE TRIGGER accounting_document_attachments_no_update
  BEFORE UPDATE ON accounting.accounting_document_attachments
  FOR EACH ROW EXECUTE FUNCTION accounting.accounting_document_attachments_no_update();

CREATE OR REPLACE FUNCTION accounting.accounting_document_attachments_no_delete() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION 'document evidence attachments cannot be deleted';
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS accounting_document_attachments_no_delete ON accounting.accounting_document_attachments;
CREATE TRIGGER accounting_document_attachments_no_delete
  BEFORE DELETE ON accounting.accounting_document_attachments
  FOR EACH ROW EXECUTE FUNCTION accounting.accounting_document_attachments_no_delete();

CREATE OR REPLACE FUNCTION accounting.accounting_document_attachments_insert_guard() RETURNS trigger AS $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM accounting.accounting_documents d
    WHERE d.id = NEW.document_id
      AND d.firm_id = NEW.firm_id
      AND d.company_id = NEW.company_id
      AND d.book_id = NEW.book_id
      AND d.status = 'draft'
  ) THEN
    RAISE EXCEPTION 'document evidence attachments may only be added to a draft document';
  END IF;
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS accounting_document_attachments_insert_guard ON accounting.accounting_document_attachments;
CREATE TRIGGER accounting_document_attachments_insert_guard
  BEFORE INSERT ON accounting.accounting_document_attachments
  FOR EACH ROW EXECUTE FUNCTION accounting.accounting_document_attachments_insert_guard();

DROP TRIGGER IF EXISTS batch2_company_write_gate ON accounting.accounting_document_attachments;
CREATE TRIGGER batch2_company_write_gate
 BEFORE INSERT OR UPDATE OR DELETE ON accounting.accounting_document_attachments
 FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
