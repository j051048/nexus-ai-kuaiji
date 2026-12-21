-- compatibility: incremental
ALTER TABLE kernel_runs ADD COLUMN template_pin TEXT;
ALTER TABLE kernel_runs ADD COLUMN notice_id TEXT;
ALTER TABLE kernel_runs ADD COLUMN notice_version TEXT;
CREATE TABLE kernel_templates(
 id TEXT PRIMARY KEY, firm_id TEXT NOT NULL,company_id TEXT NOT NULL,book_id TEXT NOT NULL,
 version INTEGER NOT NULL CHECK(version>0),prefer TEXT NOT NULL CHECK(prefer IN ('review.pending','voucher.status')),
 proposed_by TEXT NOT NULL REFERENCES users(id),origin TEXT NOT NULL REFERENCES kernel_runs(id),
 evaluation TEXT NOT NULL, created_ms BIGINT NOT NULL,expires_ms BIGINT NOT NULL CHECK(expires_ms>created_ms),
 previous_id TEXT REFERENCES kernel_templates(id),
 state TEXT NOT NULL CHECK(state IN ('pending','active','superseded','revoked')),
 approved_by TEXT REFERENCES users(id),revision INTEGER NOT NULL DEFAULT 1,
 UNIQUE(book_id,version),UNIQUE(origin,prefer),
 CHECK(state NOT IN ('active','superseded') OR (approved_by IS NOT NULL AND approved_by<>proposed_by)),
 FOREIGN KEY(book_id,firm_id,company_id) REFERENCES books(id,firm_id,company_id)
);
CREATE TABLE kernel_template_events(
 template_id TEXT NOT NULL REFERENCES kernel_templates(id),revision INTEGER NOT NULL,
 actor_id TEXT NOT NULL REFERENCES users(id),operation TEXT NOT NULL CHECK(operation IN ('propose','approve','revoke','replace','restore','rollback')),
 at_ms BIGINT NOT NULL,PRIMARY KEY(template_id,revision)
);
