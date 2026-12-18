-- compatibility: incremental
CREATE TABLE IF NOT EXISTS accounting.periodic_evidence (
 id TEXT PRIMARY KEY,
 firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
 company_id TEXT NOT NULL REFERENCES accounting.companies(id),
 ledger_id TEXT NOT NULL,
 book_id TEXT NOT NULL REFERENCES accounting.books(id),
 period TEXT NOT NULL,
 stream TEXT NOT NULL,
 revision INTEGER NOT NULL CHECK(revision>0),
 step TEXT NOT NULL CHECK(step IN ('submit','approve','reject')),
 actor_id TEXT NOT NULL REFERENCES accounting.users(id),
 asset_id TEXT REFERENCES accounting.periodic_assets(id),
 digest TEXT NOT NULL CHECK(length(digest)=64),
 payload_json TEXT NOT NULL,
 created_at TEXT NOT NULL,
 UNIQUE(ledger_id,stream,revision)
);
CREATE INDEX IF NOT EXISTS periodic_evidence_scope ON accounting.periodic_evidence(book_id,step,asset_id);
CREATE UNIQUE INDEX IF NOT EXISTS periodic_asset_origin ON accounting.periodic_evidence(asset_id) WHERE step='approve' AND revision=2 AND asset_id IS NOT NULL;

ALTER TABLE accounting.periodic_evidence ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.periodic_evidence FORCE ROW LEVEL SECURITY;
REVOKE ALL ON accounting.periodic_evidence FROM PUBLIC,accounting_worker,accounting_system,accounting_projection,accounting_app;
GRANT SELECT,INSERT ON accounting.periodic_evidence TO accounting_app;
DROP POLICY IF EXISTS pe_read ON accounting.periodic_evidence;
CREATE POLICY pe_read ON accounting.periodic_evidence FOR SELECT TO accounting_app
 USING (firm_id=accounting.actor_firm() AND (accounting.book_allowed(book_id,true) OR accounting.book_review_allowed(book_id)));
DROP POLICY IF EXISTS pe_insert ON accounting.periodic_evidence;
CREATE POLICY pe_insert ON accounting.periodic_evidence FOR INSERT TO accounting_app
 WITH CHECK (firm_id=accounting.actor_firm() AND actor_id=accounting.actor_user()
 AND ((step='submit' AND accounting.book_allowed(book_id,true)) OR (step<>'submit' AND accounting.book_review_allowed(book_id)))
 AND EXISTS(SELECT 1 FROM accounting.books b JOIN accounting.ledger_periods p ON b.id=p.book_id
 WHERE b.id=periodic_evidence.book_id AND b.company_id=periodic_evidence.company_id AND b.firm_id=periodic_evidence.firm_id AND b.period=periodic_evidence.period AND p.ledger_id=periodic_evidence.ledger_id AND EXISTS(SELECT 1 FROM accounting.periods t WHERE t.book_id=b.id AND t.period=b.period AND t.status='open'))
 AND (asset_id IS NULL OR EXISTS(SELECT 1 FROM accounting.periodic_assets a JOIN accounting.ledger_periods origin ON origin.book_id=a.book_id
 WHERE a.id=periodic_evidence.asset_id AND origin.ledger_id=periodic_evidence.ledger_id)));
DROP TRIGGER IF EXISTS pe_scope ON accounting.periodic_evidence;
CREATE TRIGGER pe_scope BEFORE INSERT OR UPDATE OR DELETE ON accounting.periodic_evidence
 FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
DROP TRIGGER IF EXISTS p0_close_dependency_revision ON accounting.periodic_evidence;
CREATE TRIGGER p0_close_dependency_revision AFTER INSERT ON accounting.periodic_evidence
 FOR EACH ROW EXECUTE FUNCTION accounting.close_dependency_bump('book');
