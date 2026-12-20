-- compatibility: incremental
-- Transactional follow-up to a local import or an approved automatic draft.
CREATE TABLE automation_followups (
    id TEXT PRIMARY KEY,
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    book_id TEXT NOT NULL REFERENCES books(id),
    period TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('invoice','bank_import','bank_intake','auto_draft')),
    source_id TEXT NOT NULL CHECK(length(source_id)>0),
    source_version TEXT NOT NULL CHECK(length(source_version) BETWEEN 1 AND 200),
    rule_version TEXT NOT NULL,
    created_by TEXT NOT NULL REFERENCES users(id),
    state TEXT NOT NULL DEFAULT 'queued' CHECK(state IN ('queued','done','attention')),
    summary_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(firm_id,company_id,book_id,kind,source_id,source_version,rule_version)
);
CREATE INDEX automation_followups_wait ON automation_followups(created_at,id) WHERE state='queued';
CREATE INDEX automation_followups_book ON automation_followups(book_id,created_at,id);
