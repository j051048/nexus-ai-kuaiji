-- compatibility: incremental
-- One immutable trail per accounting book and supported document class.
CREATE TABLE accounting.draft_controls (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    book_id TEXT NOT NULL REFERENCES accounting.books(id),
    kind TEXT NOT NULL CHECK(kind IN ('income_confirmation','accrual_amortization')),
    seq INTEGER NOT NULL CHECK(seq>0),
    state TEXT NOT NULL CHECK(state IN ('linked','matched','enabled','stopped','disabled')),
    suggestion_id TEXT REFERENCES accounting.automation_suggestions(id),
    document_id TEXT REFERENCES accounting.accounting_documents(id),
    document_version INTEGER,
    rule_stamp TEXT NOT NULL,
    differences TEXT NOT NULL,
    actor_id TEXT NOT NULL REFERENCES accounting.users(id),
    created_at TEXT NOT NULL,
    UNIQUE(book_id,kind,seq),
    CHECK(state IN ('stopped','disabled') OR
        (document_id IS NOT NULL AND document_version>0 AND suggestion_id IS NOT NULL))
);
CREATE UNIQUE INDEX draft_control_document ON accounting.draft_controls(document_id) WHERE state='linked';
ALTER TABLE accounting.draft_controls ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.draft_controls FORCE ROW LEVEL SECURITY;
REVOKE ALL ON accounting.draft_controls FROM PUBLIC,accounting_system,accounting_app,accounting_worker,accounting_projection;
GRANT SELECT,INSERT ON accounting.draft_controls TO accounting_app;
CREATE POLICY draft_control_read ON accounting.draft_controls FOR SELECT TO accounting_app
 USING (firm_id=accounting.actor_firm() AND accounting.book_allowed(book_id));
CREATE POLICY draft_control_add ON accounting.draft_controls FOR INSERT TO accounting_app
 WITH CHECK (firm_id=accounting.actor_firm() AND actor_id=accounting.actor_user()
 AND accounting.book_allowed(book_id)
 AND EXISTS(SELECT 1 FROM accounting.books b WHERE b.id=draft_controls.book_id
 AND b.firm_id=draft_controls.firm_id AND b.company_id=draft_controls.company_id)
 AND (suggestion_id IS NULL OR EXISTS(SELECT 1 FROM accounting.automation_suggestions s
 WHERE s.id=draft_controls.suggestion_id AND s.book_id=draft_controls.book_id))
 AND (document_id IS NULL OR EXISTS(SELECT 1 FROM accounting.accounting_documents d
 WHERE d.id=draft_controls.document_id AND d.book_id=draft_controls.book_id AND d.document_type=draft_controls.kind)));
DROP TRIGGER IF EXISTS draft_controls_scope ON accounting.draft_controls;
CREATE TRIGGER draft_controls_scope BEFORE INSERT ON accounting.draft_controls
 FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
