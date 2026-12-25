"""Sample PostgreSQL every 10 seconds into metrics_history and keep 30 days of it."""
import time

import psycopg2
from psycopg2.extras import RealDictCursor

import slo

SAMPLE_SECONDS = 10
RETENTION_DAYS = 30

# Every stored metric, and how to combine samples when charting a longer range.
# Worst-case metrics use max so a short spike still shows on a 30-day chart.
# ponytail: avg_latency_ms is a plain mean of samples; weight it by throughput
# if quiet periods start to skew the long ranges.
METRICS = {
    "throughput_qps": "avg",
    "avg_latency_ms": "avg",
    "slowest_statement_ms": "max",
    "lock_waiting_sessions": "max",
    "longest_lock_wait_ms": "max",
    "locks_held": "avg",
    "deadlocks": "sum",
    "active_sessions": "avg",
    "idle_in_transaction": "avg",
    "longest_running_ms": "max",
    "commits_per_sec": "avg",
    "rollbacks_per_sec": "avg",
    "cache_hit_pct": "avg",
    "disk_blocks_per_sec": "avg",
    "rows_read_per_sec": "avg",
    "rows_written_per_sec": "avg",
    "temp_bytes_per_sec": "avg",
    "database_size_bytes": "max",
}

SERVER_SQL = """
WITH sessions AS (
    SELECT * FROM pg_stat_activity
    WHERE datname = current_database()
      AND backend_type = 'client backend'
      AND pid <> pg_backend_pid()
), activity AS (
    SELECT count(*) FILTER (WHERE state = 'active') AS active_sessions,
           count(*) FILTER (WHERE state LIKE 'idle in transaction%') AS idle_in_transaction,
           count(*) FILTER (WHERE wait_event_type = 'Lock') AS lock_waiting_sessions,
           coalesce(max(extract(epoch FROM clock_timestamp() - query_start))
                    FILTER (WHERE state = 'active'), 0)::float8 * 1000 AS longest_running_ms
    FROM sessions
), locks AS (
    SELECT count(*) FILTER (WHERE granted) AS locks_held,
           coalesce(max(extract(epoch FROM clock_timestamp() - waitstart)), 0)::float8 * 1000
               AS longest_lock_wait_ms
    FROM pg_locks WHERE pid IN (SELECT pid FROM sessions)
)
SELECT extract(epoch FROM clock_timestamp())::float8 AS at,
       d.xact_commit, d.xact_rollback, d.blks_hit, d.blks_read, d.tup_returned,
       d.tup_inserted + d.tup_updated + d.tup_deleted AS tup_written,
       d.temp_bytes, d.deadlocks,
       pg_database_size(d.datid) AS database_size_bytes,
       activity.*, locks.*
FROM pg_stat_database d, activity, locks
WHERE d.datname = current_database()
"""

STATEMENTS_SQL = """
SELECT queryid, sum(calls)::float8 AS calls, sum(total_exec_time) AS total_ms
FROM pg_stat_statements
WHERE dbid = (SELECT oid FROM pg_database WHERE datname = current_database())
GROUP BY queryid
"""

GAUGES = ["active_sessions", "idle_in_transaction", "lock_waiting_sessions",
          "longest_running_ms", "locks_held", "longest_lock_wait_ms", "database_size_bytes"]


def connect():
    """Connect using the standard PGHOST, PGPORT, PGUSER, PGPASSWORD and PGDATABASE variables."""
    conn = psycopg2.connect("", cursor_factory=RealDictCursor, connect_timeout=5)
    conn.autocommit = True  # also stops PostgreSQL caching statistics for a whole transaction
    return conn


def snapshot(cur):
    """Read the raw counters and gauges as they are right now."""
    cur.execute(SERVER_SQL)
    raw = dict(cur.fetchone())
    cur.execute(STATEMENTS_SQL)
    raw["statements"] = {r["queryid"]: (r["calls"], r["total_ms"]) for r in cur.fetchall()}
    return raw


def increase(before, after):
    """Growth of a cumulative counter. A smaller value means it was reset to zero in between."""
    return after - before if after >= before else after


def derive(prev, cur):
    """Turn two raw snapshots into one row of metrics."""
    seconds = cur["at"] - prev["at"]

    calls = total_ms = 0
    slowest = None
    for queryid, (after_calls, after_ms) in cur["statements"].items():
        before_calls, before_ms = prev["statements"].get(queryid, (0, 0))
        if after_calls < before_calls:  # evicted or reset, so both counters restarted
            before_calls = before_ms = 0
        new_calls = after_calls - before_calls
        if new_calls:
            new_ms = after_ms - before_ms
            calls += new_calls
            total_ms += new_ms
            slowest = max(slowest or 0, new_ms / new_calls)

    def grew(name):
        return increase(prev[name], cur[name])

    blocks = grew("blks_hit") + grew("blks_read")
    return {
        **{name: cur[name] for name in GAUGES},
        "throughput_qps": calls / seconds,
        "avg_latency_ms": total_ms / calls if calls else None,
        "slowest_statement_ms": slowest,
        "deadlocks": grew("deadlocks"),
        "commits_per_sec": grew("xact_commit") / seconds,
        "rollbacks_per_sec": grew("xact_rollback") / seconds,
        "cache_hit_pct": 100 * grew("blks_hit") / blocks if blocks else None,
        "disk_blocks_per_sec": grew("blks_read") / seconds,
        "rows_read_per_sec": grew("tup_returned") / seconds,
        "rows_written_per_sec": grew("tup_written") / seconds,
        "temp_bytes_per_sec": grew("temp_bytes") / seconds,
    }


def save(cur, row):
    """Store one sample and drop everything past the retention window."""
    names = list(METRICS)
    cur.execute(
        f"INSERT INTO metrics_history ({', '.join(names)}) VALUES ({', '.join(['%s'] * len(names))})",
        [row[name] for name in names],
    )
    cur.execute("DELETE FROM metrics_history WHERE ts < now() - make_interval(days => %s)",
                [RETENTION_DAYS])


def history(cur, hours, points=240):
    """Samples from the last `hours`, grouped into about `points` time buckets."""
    columns = ", ".join(f"{how}({name}) AS {name}" for name, how in METRICS.items())
    cur.execute(
        f"""
        SELECT extract(epoch FROM date_bin(make_interval(secs => %s), ts, 'epoch'))::float8 AS ts,
               {columns}
        FROM metrics_history
        WHERE ts > now() - make_interval(hours => %s)
        GROUP BY 1 ORDER BY 1
        """,
        [max(SAMPLE_SECONDS, hours * 3600 / points), hours],
    )
    return cur.fetchall()


def run():
    prev = None
    while True:
        try:
            with connect().cursor() as cur:
                while True:
                    now = snapshot(cur)
                    if prev:
                        row = derive(prev, now)
                        save(cur, row)
                        print(f"{row['throughput_qps']:.0f} qps, "
                              f"{row['lock_waiting_sessions']} waiting on locks", flush=True)
                        for alert in slo.check_latency(row):
                            print("ALERT", alert, flush=True)
                    prev = now
                    time.sleep(SAMPLE_SECONDS)
        except psycopg2.Error as e:  # database restarting or not up yet
            print(f"database error, retrying: {e}", flush=True)
            time.sleep(SAMPLE_SECONDS)


if __name__ == "__main__":
    run()
