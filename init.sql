CREATE EXTENSION IF NOT EXISTS pg_stat_statements;

-- One row per collector sample. backend/collector.py deletes rows older than 30 days.
CREATE TABLE IF NOT EXISTS metrics_history (
    ts                      timestamptz PRIMARY KEY DEFAULT now(),
    -- throughput and latency (pg_stat_statements)
    throughput_qps          float8,
    avg_latency_ms          float8,  -- NULL when nothing ran
    slowest_statement_ms    float8,  -- NULL when nothing ran
    -- lock contention (pg_stat_activity, pg_locks, pg_stat_database)
    lock_waiting_sessions   float8,
    longest_lock_wait_ms    float8,
    locks_held              float8,
    deadlocks               float8,
    -- sessions (pg_stat_activity)
    active_sessions         float8,
    idle_in_transaction     float8,
    longest_running_ms      float8,
    -- database work (pg_stat_database)
    commits_per_sec         float8,
    rollbacks_per_sec       float8,
    cache_hit_pct           float8,  -- NULL when no blocks were touched
    disk_blocks_per_sec     float8,
    rows_read_per_sec       float8,
    rows_written_per_sec    float8,
    temp_bytes_per_sec      float8,
    database_size_bytes     float8
);
