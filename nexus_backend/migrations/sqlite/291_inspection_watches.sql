-- compatibility: incremental
-- One recurring inspection per book. The dispatcher only sees routing metadata.
CREATE TABLE inspection_watches (
    book_id TEXT PRIMARY KEY REFERENCES books(id),
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    period TEXT NOT NULL,
    run_as TEXT NOT NULL REFERENCES users(id),
    state TEXT NOT NULL CHECK(state IN ('pending','scheduled','attention')),
    next_at TEXT NOT NULL,
    last_background_at TEXT,
    revision INTEGER NOT NULL CHECK(revision>=1)
);
CREATE INDEX inspection_due ON inspection_watches(next_at,book_id)
    WHERE state IN ('pending','scheduled');
