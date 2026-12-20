-- compatibility: incremental
-- One immutable trail per accounting book and supported document class.
CREATE TABLE draft_controls (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    kind TEXT NOT NULL CHECK(kind IN ('income_confirmation','accrual_amortization')),
    seq INTEGER NOT NULL CHECK(seq>0),
    state TEXT NOT NULL CHECK(state IN ('linked','matched','enabled','stopped','disabled')),
    suggestion_id TEXT REFERENCES automation_suggestions(id),
    document_id TEXT REFERENCES accounting_documents(id),
    document_version INTEGER,
    rule_stamp TEXT NOT NULL,
    differences TEXT NOT NULL,
    actor_id TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    UNIQUE(book_id,kind,seq),
    CHECK(state IN ('stopped','disabled') OR
        (document_id IS NOT NULL AND document_version>0 AND suggestion_id IS NOT NULL))
);
CREATE UNIQUE INDEX draft_control_document ON draft_controls(document_id) WHERE state='linked';
CREATE TRIGGER draft_controls_no_update BEFORE UPDATE ON draft_controls
BEGIN SELECT RAISE(ABORT,'draft controls are append-only'); END;
CREATE TRIGGER draft_controls_no_delete BEFORE DELETE ON draft_controls
BEGIN SELECT RAISE(ABORT,'draft controls are append-only'); END;
