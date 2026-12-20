-- compatibility: incremental
-- One recurring inspection per book. The dispatcher only sees routing metadata.
CREATE TABLE accounting.inspection_watches (
    book_id TEXT PRIMARY KEY REFERENCES accounting.books(id),
    firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
    company_id TEXT NOT NULL REFERENCES accounting.companies(id),
    period TEXT NOT NULL,
    run_as TEXT NOT NULL REFERENCES accounting.users(id),
    state TEXT NOT NULL CHECK(state IN ('pending','scheduled','attention')),
    next_at TEXT NOT NULL,
    last_background_at TEXT,
    revision INTEGER NOT NULL CHECK(revision>=1)
);
CREATE INDEX inspection_due ON accounting.inspection_watches(next_at,book_id)
    WHERE state IN ('pending','scheduled');
ALTER TABLE accounting.inspection_watches ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.inspection_watches FORCE ROW LEVEL SECURITY;
REVOKE ALL ON accounting.inspection_watches FROM PUBLIC,accounting_app,accounting_worker,accounting_system,accounting_projection;
GRANT SELECT,INSERT ON accounting.inspection_watches TO accounting_app;
GRANT UPDATE(run_as,state,next_at,last_background_at,revision) ON accounting.inspection_watches TO accounting_app;
CREATE POLICY inspections_read ON accounting.inspection_watches FOR SELECT TO accounting_app
 USING (firm_id=accounting.actor_firm() AND accounting.book_allowed(book_id));
CREATE POLICY inspections_register ON accounting.inspection_watches FOR INSERT TO accounting_app
 WITH CHECK (firm_id=accounting.actor_firm() AND run_as=accounting.actor_user()
 AND state='pending' AND revision=1 AND last_background_at IS NULL
 AND accounting.book_allowed(book_id,true)
 AND EXISTS(SELECT 1 FROM accounting.books b WHERE b.id=inspection_watches.book_id
 AND b.firm_id=inspection_watches.firm_id AND b.company_id=inspection_watches.company_id
 AND b.period=inspection_watches.period));
CREATE POLICY inspections_refresh ON accounting.inspection_watches FOR UPDATE TO accounting_app
 USING (firm_id=accounting.actor_firm() AND accounting.book_allowed(book_id,true))
 WITH CHECK (firm_id=accounting.actor_firm() AND run_as=accounting.actor_user()
 AND accounting.book_allowed(book_id,true));
GRANT SELECT(book_id,firm_id,company_id,run_as,next_at,state,revision), UPDATE(state) ON accounting.inspection_watches TO accounting_worker;
CREATE POLICY inspections_due ON accounting.inspection_watches FOR SELECT TO accounting_worker USING (true);
CREATE POLICY inspections_stop ON accounting.inspection_watches FOR UPDATE TO accounting_worker
 USING (state IN ('pending','scheduled')) WITH CHECK (state='attention');
DROP TRIGGER IF EXISTS inspection_scope ON accounting.inspection_watches;
CREATE TRIGGER inspection_scope BEFORE INSERT OR UPDATE ON accounting.inspection_watches
 FOR EACH ROW WHEN (current_user='accounting_app')
 EXECUTE FUNCTION accounting.company_write_table_guard();
