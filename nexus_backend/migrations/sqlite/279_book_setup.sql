-- compatibility: incremental
CREATE TABLE book_setup_events (
 book_id TEXT NOT NULL, firm_id TEXT NOT NULL, company_id TEXT NOT NULL, ledger_id TEXT NOT NULL,
 version INTEGER NOT NULL CHECK(version>0), state TEXT NOT NULL CHECK(state IN ('pending','active')),
 config_json TEXT NOT NULL, basis_hash TEXT NOT NULL CHECK(length(basis_hash)=64),
 created_by TEXT NOT NULL REFERENCES users(id), approved_by TEXT REFERENCES users(id),
 reason TEXT NOT NULL CHECK(length(trim(reason))>=3), created_at TEXT NOT NULL,
 PRIMARY KEY(book_id,version,state),
 CHECK((state='pending' AND approved_by IS NULL) OR
       (state='active' AND approved_by IS NOT NULL AND approved_by<>created_by)),
 FOREIGN KEY(book_id,firm_id,company_id) REFERENCES books(id,firm_id,company_id),
 FOREIGN KEY(ledger_id,firm_id,company_id) REFERENCES ledgers(id,firm_id,company_id)
);
CREATE TRIGGER setup_insert BEFORE INSERT ON book_setup_events WHEN NOT coalesce((EXISTS(SELECT 1 FROM ledger_periods p JOIN periods t ON t.book_id=p.book_id
 WHERE p.book_id=NEW.book_id AND p.ledger_id=NEW.ledger_id AND p.company_id=NEW.company_id AND p.firm_id=NEW.firm_id
 AND t.status='open' AND NOT EXISTS(SELECT 1 FROM internal_period_locks l WHERE l.book_id=p.book_id))
 AND NEW.firm_id=accounting_actor_firm() AND coalesce(NEW.approved_by,NEW.created_by)=accounting_actor_user()
 AND ((NEW.state='pending' AND NEW.version=(SELECT coalesce(max(version),0)+1 FROM book_setup_events WHERE book_id=NEW.book_id))
 OR (NEW.state='active' AND EXISTS(SELECT 1 FROM book_setup_events s WHERE s.book_id=NEW.book_id
 AND s.ledger_id=NEW.ledger_id AND s.version=NEW.version AND s.state='pending'
 AND s.created_by=NEW.created_by AND s.config_json=NEW.config_json AND s.basis_hash=NEW.basis_hash)
 AND NEW.version=(SELECT max(version) FROM book_setup_events WHERE book_id=NEW.book_id)))),0)
BEGIN SELECT RAISE(ABORT,'invalid setup transition'); END;
CREATE TRIGGER setup_no_update BEFORE UPDATE ON book_setup_events BEGIN SELECT RAISE(ABORT,'immutable setup'); END;
CREATE TRIGGER setup_no_delete BEFORE DELETE ON book_setup_events BEGIN SELECT RAISE(ABORT,'immutable setup'); END;
