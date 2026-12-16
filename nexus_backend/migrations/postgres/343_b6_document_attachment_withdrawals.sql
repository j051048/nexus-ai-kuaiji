-- compatibility: incremental
-- B6: document evidence attachments may be withdrawn from a draft document with
-- an auditable reason; append-only record, original bytes are never deleted.
-- Also admits the 'document_attachment' upload binding purpose.
SET LOCAL search_path=accounting,pg_catalog;

ALTER TABLE accounting.upload_intents DROP CONSTRAINT IF EXISTS upload_intents_purpose_check;
ALTER TABLE accounting.upload_intents ADD CONSTRAINT upload_intents_purpose_check
 CHECK(purpose IN('intake_attachment','event_attachment','case_attachment','material_attachment','bank_import','invoice_import','tax_filing_attachment','source_original','document_attachment'));

CREATE OR REPLACE FUNCTION accounting.upload_binding_expected(purpose TEXT, object_key TEXT, uploader TEXT, firm TEXT)
RETURNS JSONB LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,accounting,pg_temp AS $$
BEGIN
 CASE purpose
 WHEN 'intake_attachment' THEN RETURN (SELECT jsonb_build_object('version',1,'firm_id',a.firm_id,'company_id',a.company_id,'purpose','intake_attachment','target_kind','intake_draft','target_id',a.intake_id,'attachment_table','intake_attachments','attachment_id',a.id,'event_id',NULL,'source_id',NULL,'book_id',NULL,'response_id',NULL,'storage',jsonb_build_object('storage_key',a.storage_key,'sha256',a.sha256,'size_bytes',a.size_bytes)) FROM accounting.intake_attachments a JOIN accounting.intake_drafts t ON t.id=a.intake_id AND t.firm_id=a.firm_id AND t.company_id=a.company_id WHERE a.storage_key=object_key AND a.created_by=uploader AND a.firm_id=firm);
 WHEN 'event_attachment' THEN RETURN (SELECT jsonb_build_object('version',1,'firm_id',a.firm_id,'company_id',a.company_id,'purpose','event_attachment','target_kind','business_event','target_id',a.event_id,'attachment_table','business_attachments','attachment_id',a.id,'event_id',t.id,'source_id',NULL,'book_id',NULL,'response_id',NULL,'storage',jsonb_build_object('storage_key',a.storage_key,'sha256',a.sha256,'size_bytes',a.size_bytes)) FROM accounting.business_attachments a JOIN accounting.business_events t ON t.id=a.event_id AND t.firm_id=a.firm_id AND t.company_id=a.company_id WHERE a.storage_key=object_key AND a.created_by=uploader AND a.firm_id=firm);
 WHEN 'case_attachment' THEN RETURN (SELECT jsonb_build_object('version',1,'firm_id',a.firm_id,'company_id',a.company_id,'purpose','case_attachment','target_kind','case_task','target_id',a.case_id,'attachment_table','case_attachments','attachment_id',a.id,'event_id',t.event_id,'source_id',t.source_id,'book_id',t.book_id,'response_id',a.response_id,'storage',jsonb_build_object('storage_key',a.storage_key,'sha256',a.sha256,'size_bytes',a.size_bytes)) FROM accounting.case_attachments a JOIN accounting.case_tasks t ON t.id=a.case_id AND t.firm_id=a.firm_id AND t.company_id=a.company_id WHERE a.storage_key=object_key AND a.created_by=uploader AND a.firm_id=firm);
 WHEN 'material_attachment' THEN RETURN (SELECT jsonb_build_object('version',1,'firm_id',a.firm_id,'company_id',a.company_id,'purpose','material_attachment','target_kind','material_request','target_id',a.request_id,'attachment_table','material_attachments','attachment_id',a.id,'event_id',NULL,'source_id',NULL,'book_id',t.book_id,'response_id',NULL,'storage',jsonb_build_object('storage_key',a.storage_key,'sha256',a.sha256,'size_bytes',a.size_bytes)) FROM accounting.material_attachments a JOIN accounting.material_requests t ON t.id=a.request_id AND t.firm_id=a.firm_id AND t.company_id=a.company_id WHERE a.storage_key=object_key AND a.created_by=uploader AND a.firm_id=firm);
 WHEN 'bank_import' THEN RETURN (SELECT jsonb_build_object('version',1,'firm_id',a.firm_id,'company_id',a.company_id,'purpose','bank_import','target_kind','book','target_id',a.book_id,'attachment_table','bank_import_files','attachment_id',a.id,'event_id',NULL,'source_id',NULL,'book_id',t.id,'response_id',NULL,'storage',jsonb_build_object('storage_key',a.storage_key,'sha256',a.sha256,'size_bytes',a.size_bytes)) FROM accounting.bank_import_files a JOIN accounting.books t ON t.id=a.book_id AND t.firm_id=a.firm_id AND t.company_id=a.company_id WHERE a.storage_key=object_key AND a.created_by=uploader AND a.firm_id=firm);
 WHEN 'invoice_import' THEN RETURN (SELECT jsonb_build_object('version',1,'firm_id',a.firm_id,'company_id',a.company_id,'purpose','invoice_import','target_kind','book','target_id',a.book_id,'attachment_table','invoice_import_batches','attachment_id',a.id,'event_id',NULL,'source_id',NULL,'book_id',t.id,'response_id',NULL,'storage',jsonb_build_object('storage_key',a.storage_key,'sha256',a.sha256,'size_bytes',a.size_bytes)) FROM accounting.invoice_import_batches a JOIN accounting.books t ON t.id=a.book_id AND t.firm_id=a.firm_id AND t.company_id=a.company_id WHERE a.storage_key=object_key AND a.created_by=uploader AND a.firm_id=firm);
 WHEN 'tax_filing_attachment' THEN RETURN (
  SELECT jsonb_build_object('version',1,'firm_id',a.firm_id,'company_id',a.company_id,
   'purpose','tax_filing_attachment','target_kind','tax_filing','target_id',a.filing_id,
   'attachment_table','tax_filing_attachments','attachment_id',a.id,
   'event_id',NULL,'source_id',NULL,'book_id',NULL,'response_id',NULL,
   'storage',jsonb_build_object('storage_key',a.storage_key,'sha256',a.sha256,'size_bytes',a.size_bytes))
  FROM accounting.tax_filing_attachments a JOIN accounting.tax_filings t
   ON t.id=a.filing_id AND t.firm_id=a.firm_id AND t.company_id=a.company_id AND t.book_id=a.book_id
  WHERE a.storage_key=object_key AND a.created_by=uploader AND a.firm_id=firm);
 WHEN 'source_original' THEN RETURN (
  SELECT jsonb_build_object('version',1,'firm_id',a.firm_id,'company_id',a.company_id,
   'purpose','source_original','target_kind','source','target_id',a.source_id,
   'attachment_table','source_originals','attachment_id',a.id,
   'event_id',NULL,'source_id',a.source_id,'book_id',a.book_id,'response_id',NULL,
   'storage',jsonb_build_object('storage_key',a.storage_key,'sha256',a.sha256,'size_bytes',a.size_bytes))
  FROM accounting.source_originals a
  WHERE a.storage_key=object_key AND a.created_by=uploader AND a.firm_id=firm);
 WHEN 'document_attachment' THEN RETURN (
  SELECT jsonb_build_object('version',1,'firm_id',a.firm_id,'company_id',a.company_id,
   'purpose','document_attachment','target_kind','accounting_document','target_id',a.document_id,
   'attachment_table','accounting_document_attachments','attachment_id',a.id,
   'event_id',NULL,'source_id',NULL,'book_id',t.book_id,'response_id',NULL,
   'storage',jsonb_build_object('storage_key',a.storage_key,'sha256',a.sha256,'size_bytes',a.size_bytes))
  FROM accounting.accounting_document_attachments a JOIN accounting.accounting_documents t
   ON t.id=a.document_id AND t.firm_id=a.firm_id AND t.company_id=a.company_id AND t.book_id=a.book_id
  WHERE a.storage_key=object_key AND a.created_by=uploader AND a.firm_id=firm);
 ELSE RETURN NULL;
 END CASE;
END $$;
REVOKE ALL ON FUNCTION accounting.upload_binding_expected(TEXT,TEXT,TEXT,TEXT) FROM PUBLIC,accounting_app,accounting_worker,accounting_system;

CREATE TABLE IF NOT EXISTS accounting.document_attachment_withdrawals (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    document_id TEXT NOT NULL REFERENCES accounting.accounting_documents(id),
    attachment_id TEXT NOT NULL UNIQUE REFERENCES accounting.accounting_document_attachments(id),
    reason TEXT NOT NULL CHECK (length(trim(reason)) BETWEEN 2 AND 500),
    withdrawn_by TEXT NOT NULL REFERENCES accounting.users(id),
    withdrawn_at TEXT NOT NULL,
    UNIQUE (id, attachment_id)
);
CREATE INDEX IF NOT EXISTS idx_document_attachment_withdrawals_document
    ON accounting.document_attachment_withdrawals (document_id, withdrawn_at, id);
CREATE INDEX IF NOT EXISTS idx_document_attachment_withdrawals_attachment
    ON accounting.document_attachment_withdrawals (attachment_id);

ALTER TABLE accounting.document_attachment_withdrawals ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.document_attachment_withdrawals FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS document_attachment_withdrawals_tenant
    ON accounting.document_attachment_withdrawals;
CREATE POLICY document_attachment_withdrawals_tenant
    ON accounting.document_attachment_withdrawals
    FOR ALL TO accounting_app
    USING (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id))
    WITH CHECK (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id, true));

REVOKE ALL ON accounting.document_attachment_withdrawals
    FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT ON accounting.document_attachment_withdrawals TO accounting_app;

CREATE OR REPLACE FUNCTION accounting.document_attachment_withdrawals_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path=accounting,pg_catalog
AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'document attachment withdrawals are append-only'
            USING ERRCODE='55000';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'document attachment withdrawals are append-only'
            USING ERRCODE='55000';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting.accounting_document_attachments a
        JOIN accounting.accounting_documents d
          ON d.id = a.document_id
         AND d.firm_id = a.firm_id
         AND d.company_id = a.company_id
         AND d.book_id = a.book_id
        WHERE a.id = NEW.attachment_id
          AND a.document_id = NEW.document_id
          AND a.book_id = NEW.book_id
          AND a.firm_id = NEW.firm_id
          AND a.company_id = NEW.company_id
          AND d.status = 'draft'
    ) THEN
        RAISE EXCEPTION 'document attachment withdrawal must reference a draft document attachment'
            USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION accounting.document_attachment_withdrawals_guard() FROM PUBLIC;

DROP TRIGGER IF EXISTS document_attachment_withdrawals_guard_trg
    ON accounting.document_attachment_withdrawals;
CREATE TRIGGER document_attachment_withdrawals_guard_trg
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.document_attachment_withdrawals
    FOR EACH ROW EXECUTE FUNCTION accounting.document_attachment_withdrawals_guard();

DROP TRIGGER IF EXISTS document_attachment_withdrawals_company_write
    ON accounting.document_attachment_withdrawals;
CREATE TRIGGER document_attachment_withdrawals_company_write
    BEFORE INSERT OR UPDATE OR DELETE ON accounting.document_attachment_withdrawals
    FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
