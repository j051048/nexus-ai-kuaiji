-- compatibility: incremental
-- Line allocation decisions never change the original voucher.
CREATE TABLE IF NOT EXISTS cash_flow_allocations (
 id TEXT PRIMARY KEY,
 firm_id TEXT NOT NULL,
 company_id TEXT NOT NULL,
 book_id TEXT NOT NULL REFERENCES books(id),
 voucher_id TEXT NOT NULL REFERENCES vouchers(id),
 revision INTEGER NOT NULL CHECK(revision>0),
 stage TEXT NOT NULL CHECK(stage IN ('pending','reviewed')),
 actor_id TEXT NOT NULL REFERENCES users(id),
 source_hash TEXT NOT NULL CHECK(length(source_hash)=64),
 parts_json TEXT NOT NULL,
 reason TEXT NOT NULL,
 created_at TEXT NOT NULL,
 UNIQUE(book_id,voucher_id,revision)
);

CREATE TRIGGER IF NOT EXISTS cash_parts_no_update BEFORE UPDATE ON cash_flow_allocations
 BEGIN SELECT RAISE(ABORT,'Cash allocation decisions are immutable'); END;
CREATE TRIGGER IF NOT EXISTS cash_parts_no_delete BEFORE DELETE ON cash_flow_allocations
 BEGIN SELECT RAISE(ABORT,'Cash allocation decisions are immutable'); END;
