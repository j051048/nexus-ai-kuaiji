-- compatibility: incremental
-- Work observations supplement explicit sessions. Never confer a business grant.
CREATE TABLE accounting.human_work_observations (
    firm_id TEXT NOT NULL,
    company_id TEXT NOT NULL,
    book_id TEXT NOT NULL,
    user_id TEXT NOT NULL REFERENCES accounting.users(id),
    stream TEXT NOT NULL CHECK(length(stream) = 32),
    seq INTEGER NOT NULL CHECK(seq >= 0),
    request_hash TEXT NOT NULL CHECK(length(request_hash) = 64),
    source TEXT NOT NULL CHECK(source IN ('bank','invoice','business','oa','workbook','assets','tax','tplus','voucher','exception','close')),
    activity TEXT NOT NULL CHECK(activity IN ('prepare','review','supplement','month_close')),
    complexity TEXT NOT NULL CHECK(complexity IN ('standard','exception')),
    touches INTEGER NOT NULL CHECK(touches BETWEEN 0 AND 1000),
    active_ms INTEGER NOT NULL CHECK(active_ms BETWEEN 0 AND 30000),
    wait_ms INTEGER NOT NULL CHECK(wait_ms BETWEEN 0 AND 30000),
    offline_minutes INTEGER NOT NULL CHECK(offline_minutes BETWEEN 0 AND 480),
    basis TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    PRIMARY KEY(firm_id,user_id,stream,seq),
    FOREIGN KEY(book_id,firm_id,company_id) REFERENCES accounting.books(id,firm_id,company_id),
    CHECK(active_ms+wait_ms <= 30000),
    CHECK(seq > 0 OR active_ms+wait_ms=0),
    CHECK((offline_minutes=0 AND basis='') OR
          (offline_minutes>0 AND seq=0 AND touches=0 AND length(trim(basis)) BETWEEN 2 AND 200))
);
CREATE INDEX work_observation_book ON accounting.human_work_observations(firm_id,book_id,source,activity);
CREATE INDEX work_observation_clock ON accounting.human_work_observations(firm_id,user_id,observed_at);

ALTER TABLE accounting.human_work_observations ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.human_work_observations FORCE ROW LEVEL SECURITY;
REVOKE ALL ON accounting.human_work_observations FROM PUBLIC,accounting_worker,accounting_system,accounting_projection,accounting_app;
GRANT SELECT,INSERT ON accounting.human_work_observations TO accounting_app;
CREATE POLICY work_observation_read ON accounting.human_work_observations FOR SELECT TO accounting_app
 USING (firm_id=accounting.actor_firm() AND accounting.actor_active()
 AND ((user_id=accounting.actor_user() AND accounting.book_allowed(book_id))
 OR accounting.ai_book_reviewer(book_id)));
CREATE POLICY work_observation_start ON accounting.human_work_observations FOR INSERT TO accounting_app
 WITH CHECK (firm_id=accounting.actor_firm() AND accounting.actor_active()
 AND user_id=accounting.actor_user() AND accounting.book_allowed(book_id));
DROP TRIGGER IF EXISTS work_observation_scope ON accounting.human_work_observations;
CREATE TRIGGER work_observation_scope BEFORE INSERT ON accounting.human_work_observations
 FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
