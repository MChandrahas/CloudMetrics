"""Run with PGHOST, PGUSER, PGPASSWORD and PGDATABASE pointing at a scratch database
that has init.sql loaded. The database tests empty metrics_history first."""
import sys
from types import SimpleNamespace

import pytest

import collector
import slo
from app import app


def raw(at, statements, **counters):
    zero = dict.fromkeys(collector.GAUGES + [
        "xact_commit", "xact_rollback", "blks_hit", "blks_read",
        "tup_returned", "tup_written", "temp_bytes", "deadlocks"], 0)
    return {**zero, **counters, "at": at, "statements": statements}


@pytest.fixture
def cur():
    conn = collector.connect()
    with conn.cursor() as cur:
        cur.execute("TRUNCATE metrics_history")
        yield cur
        cur.execute("TRUNCATE metrics_history")
    conn.close()


def add(cur, age, **values):
    values = {**dict.fromkeys(collector.METRICS, 0), **values}
    collector.save(cur, values)
    cur.execute("UPDATE metrics_history SET ts = now() - %s::interval "
                "WHERE ts = (SELECT max(ts) FROM metrics_history)", [age])


# --- metric maths ---

def test_rates_use_the_change_between_snapshots():
    before = raw(100, {1: (50, 500.0), 2: (10, 100.0)},
                 xact_commit=20, blks_hit=100, blks_read=100, deadlocks=3)
    after = raw(110, {1: (130, 900.0), 2: (30, 4100.0)},
                xact_commit=70, blks_hit=190, blks_read=110, deadlocks=4, locks_held=7)
    row = collector.derive(before, after)

    assert row["throughput_qps"] == 10            # 80 + 20 calls in 10 s
    assert row["avg_latency_ms"] == 44            # 400 + 4000 ms over 100 calls
    assert row["slowest_statement_ms"] == 200     # statement 2: 4000 ms over 20 calls
    assert row["commits_per_sec"] == 5
    assert row["cache_hit_pct"] == 90
    assert row["disk_blocks_per_sec"] == 1
    assert row["deadlocks"] == 1
    assert row["locks_held"] == 7
    assert row.keys() == collector.METRICS.keys()
    assert len(row) >= 15


def test_counter_reset_does_not_give_negative_rates():
    row = collector.derive(raw(0, {1: (1000, 9000.0)}, xact_commit=500),
                           raw(10, {1: (20, 100.0)}, xact_commit=30))
    assert row["throughput_qps"] == 2
    assert row["avg_latency_ms"] == 5
    assert row["commits_per_sec"] == 3


def test_idle_database_has_no_latency():
    row = collector.derive(raw(0, {1: (5, 50.0)}), raw(10, {1: (5, 50.0)}))
    assert row["throughput_qps"] == 0
    assert row["avg_latency_ms"] is None
    assert row["cache_hit_pct"] is None
    assert slo.check_latency(row) == []


# --- storage, against a real PostgreSQL ---

def test_real_snapshots_can_be_derived_and_saved(cur):
    first = collector.snapshot(cur)
    cur.execute("SELECT count(*) FROM generate_series(1, 1000)")
    row = collector.derive(first, collector.snapshot(cur))
    collector.save(cur, row)
    cur.execute("SELECT * FROM metrics_history")
    saved = cur.fetchone()
    assert saved["throughput_qps"] > 0
    assert set(collector.METRICS) == set(saved) - {"ts"}


def test_lock_wait_is_measured(cur):
    import threading
    cur.execute("CREATE TABLE IF NOT EXISTS lock_test (id int)")
    holder, waiter = collector.connect(), collector.connect()
    holder.autocommit = False
    holder.cursor().execute("LOCK TABLE lock_test")
    blocked = threading.Thread(target=lambda: waiter.cursor().execute("SELECT * FROM lock_test"))
    blocked.start()
    try:
        for _ in range(100):
            now = collector.snapshot(cur)
            if now["lock_waiting_sessions"] and now["longest_lock_wait_ms"]:
                break
        assert now["lock_waiting_sessions"] == 1
        assert now["longest_lock_wait_ms"] > 0
    finally:
        holder.rollback()
        blocked.join()
        cur.execute("DROP TABLE lock_test")
        holder.close()
        waiter.close()


def test_retention_keeps_30_days(cur):
    add(cur, "29 days 23 hours")
    add(cur, "30 days 1 hour")
    collector.save(cur, dict.fromkeys(collector.METRICS, 0))
    cur.execute("SELECT date_part('day', now() - ts) AS days FROM metrics_history ORDER BY ts")
    assert [r["days"] for r in cur.fetchall()] == [29, 0]


def test_history_api_covers_30_days_and_keeps_spikes(cur):
    add(cur, "20 days", throughput_qps=10, longest_lock_wait_ms=5)
    add(cur, "20 days 1 second", throughput_qps=30, longest_lock_wait_ms=900)
    add(cur, "10 minutes", throughput_qps=7)
    client = app.test_client()

    month = client.get("/metrics/history?hours=720").get_json()
    assert sum(p["throughput_qps"] for p in month) in (27, 47)  # 20 + 7, or 40 + 7 across a bucket edge
    assert max(p["longest_lock_wait_ms"] for p in month) == 900
    assert [p["throughput_qps"] for p in client.get("/metrics/history?hours=1").get_json()] == [7]


@pytest.mark.parametrize("hours", ["0", "-5", "721"])
def test_history_api_rejects_bad_ranges(hours):
    assert app.test_client().get(f"/metrics/history?hours={hours}").status_code == 400


# --- latency alert ---

@pytest.mark.parametrize("ms, alerts", [(999, 0), (1000, 0), (1001, 1)])
@pytest.mark.parametrize("metric", slo.LATENCY_METRICS)
def test_alert_only_above_one_second(metric, ms, alerts):
    sample = {"slowest_statement_ms": 5, "longest_running_ms": 5, metric: ms}
    assert len(slo.check_latency(sample)) == alerts


def test_lambda_handler_publishes_to_sns(cur, monkeypatch):
    sent = []
    fake = SimpleNamespace(client=lambda name: SimpleNamespace(publish=lambda **kw: sent.append(kw)))
    monkeypatch.setitem(sys.modules, "boto3", fake)
    monkeypatch.setenv("SNS_TOPIC_ARN", "arn:test")

    add(cur, "5 seconds", slowest_statement_ms=200)
    assert slo.handler({}, None) == {"alerts": []}
    assert sent == []

    add(cur, "10 seconds", slowest_statement_ms=2500)
    assert "2500 ms" in slo.handler({}, None)["alerts"][0]
    assert sent[0]["TopicArn"] == "arn:test"
    assert "2500 ms" in sent[0]["Message"]


def test_stopped_collector_raises_an_alert(cur):
    add(cur, "5 minutes")
    alerts = ["no metrics collected in the last minute"]
    assert slo.handler({}, None) == {"alerts": alerts}
    assert app.test_client().get("/metrics/current").get_json()["alerts"] == alerts
