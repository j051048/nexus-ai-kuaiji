-- compatibility: incremental
-- Work observations supplement explicit sessions. Never confer a business grant.
CREATE TABLE human_work_observations (
    firm_id TEXT NOT NULL,
    company_id TEXT NOT NULL,
    book_id TEXT NOT NULL,
    user_id TEXT NOT NULL REFERENCES users(id),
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
    FOREIGN KEY(book_id,firm_id,company_id) REFERENCES books(id,firm_id,company_id),
    CHECK(active_ms+wait_ms <= 30000),
    CHECK(seq > 0 OR active_ms+wait_ms=0),
    CHECK((offline_minutes=0 AND basis='') OR
          (offline_minutes>0 AND seq=0 AND touches=0 AND length(trim(basis)) BETWEEN 2 AND 200))
);
CREATE INDEX work_observation_book ON human_work_observations(firm_id,book_id,source,activity);
CREATE INDEX work_observation_clock ON human_work_observations(firm_id,user_id,observed_at);

CREATE TRIGGER work_observation_immutable BEFORE UPDATE ON human_work_observations BEGIN
 SELECT RAISE(ABORT,'Work observations cannot be changed');
END;
CREATE TRIGGER work_observation_retain BEFORE DELETE ON human_work_observations BEGIN
 SELECT RAISE(ABORT,'Work observations cannot be deleted');
END;
