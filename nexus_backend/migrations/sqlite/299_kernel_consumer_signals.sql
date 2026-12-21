-- compatibility: incremental
CREATE TABLE kernel_consumer_signals (
    scope_key TEXT PRIMARY KEY CHECK (length(scope_key)=64),
    at_ms INTEGER NOT NULL CHECK (at_ms >= 0)
);
