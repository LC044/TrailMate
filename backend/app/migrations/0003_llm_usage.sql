CREATE TABLE llm_usage (
    id INTEGER PRIMARY KEY,
    started_at_ms INTEGER NOT NULL,
    task TEXT NOT NULL,
    route TEXT NOT NULL,
    host TEXT NOT NULL,
    model TEXT NOT NULL,
    streaming INTEGER NOT NULL,
    status TEXT NOT NULL,
    error_type TEXT,
    duration_ms INTEGER NOT NULL,
    first_token_ms INTEGER,
    input_tokens INTEGER,
    output_tokens INTEGER,
    total_tokens INTEGER,
    input_cached_tokens INTEGER,
    input_uncached_tokens INTEGER,
    output_cached_tokens INTEGER,
    cache_write_tokens INTEGER,
    reasoning_tokens INTEGER
);
CREATE INDEX llm_usage_started ON llm_usage(started_at_ms);
