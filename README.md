# CloudMetrics

A PostgreSQL monitoring dashboard. It samples 18 metrics every 10 seconds, keeps 30 days
of history, and raises an alert when a query takes longer than 1 second.

![Dashboard with the load simulator running, just after a deliberate 3 second query](./dashboard.png)

*The dashboard with the load simulator running, just after a deliberate 3 second query.*

## How it works

```
[Simulator] --> [PostgreSQL] <-- [Collector]  every 10 s: sample, store, delete rows older than 30 days
                     ^
                     |---------- [Flask API] --> [React dashboard]
                     |---------- [slo.py]    --> alert (AWS Lambda handler, not deployed)
```

- **Collector** (`backend/collector.py`): reads `pg_stat_statements`, `pg_stat_database`,
  `pg_stat_activity` and `pg_locks`. It compares each reading with the previous one to get
  rates, and writes one row to `metrics_history`.
- **API** (`backend/app.py`): `/metrics/current` returns the newest sample and any alerts.
  `/metrics/history?hours=N` returns up to 720 hours in about 240 points.
- **Alert** (`backend/slo.py`): `check_latency()` is the rule. `handler()` wraps it for AWS
  Lambda: it checks the last minute of samples and publishes to SNS if `SNS_TOPIC_ARN` is set.

### Metrics

| Group | Metrics |
|---|---|
| Throughput and latency | `throughput_qps`, `avg_latency_ms`, `slowest_statement_ms` |
| Lock contention | `lock_waiting_sessions`, `longest_lock_wait_ms`, `locks_held`, `deadlocks` |
| Sessions | `active_sessions`, `idle_in_transaction`, `longest_running_ms` |
| Database work | `commits_per_sec`, `rollbacks_per_sec`, `cache_hit_pct`, `disk_blocks_per_sec`, `rows_read_per_sec`, `rows_written_per_sec`, `temp_bytes_per_sec`, `database_size_bytes` |

### The latency rule

An alert is raised when, in the last minute, either of these was above 1000 ms:

- `slowest_statement_ms`: the statement with the highest average time in a 10 second sample.
- `longest_running_ms`: a query that was still running when the sample was taken.

The average over all queries is not used, because it hides slow ones. During the 3 second
test query it only moved from 46 ms to 53 ms.

Known limit: `pg_stat_statements` groups queries that differ only in their constants. One
slow call among many fast calls of the same query is averaged with them, and is missed
unless it is still running when a sample is taken.

## Run it

With Docker:

```bash
docker compose up --build
docker compose --profile tools up simulator   # in a second terminal, to generate load
```

Open http://localhost:3000. If you ran an older version, run `docker compose down -v` first,
because `init.sql` only runs on a new database.

Without Docker, you need PostgreSQL 14 or newer (tested on 15 and 18) with
`shared_preload_libraries = 'pg_stat_statements'`. Set `PGHOST`, `PGPORT`, `PGUSER`,
`PGPASSWORD` and `PGDATABASE`, then:

```bash
psql -f init.sql
pip install -r backend/requirements.txt
python backend/collector.py            # each of these in its own terminal
python backend/app.py
python simulator/load_simulator.py
cd frontend && npm install && npm run dev
```

To see an alert, run a slow query and wait up to 10 seconds:

```bash
psql -c "SELECT pg_sleep(3), 'deliberately slow'"
```

## Tests

The tests need a real PostgreSQL. Use a scratch database, because they empty `metrics_history`.

```bash
psql -f init.sql
pip install -r backend/requirements.txt pytest
cd backend && python -m pytest
```

They cover the metric maths, counter resets, a real lock wait, 30-day retention, the
1 second limit, and the Lambda handler with a fake SNS client.

## What has and has not been run

Run on 25 December 2026, on Windows with PostgreSQL 18:

- Collector, API, dashboard and simulator together for several minutes, at about 90 queries
  per second. A separate count from `pg_stat_statements` gave 93.4 queries per second, and
  the collector recorded 93.1.
- A deliberate 3 second query. The alert appeared in the collector log, the dashboard and
  the Lambda handler (called locally).
- The 30-day view, using 259,195 made-up rows (30 days at one every 10 seconds). The API
  answered in about 250 ms and the table took 51 MB.

The tests also pass on GitHub Actions, against PostgreSQL 15 from the Docker Compose file.

Not done:

- **The Lambda has not been deployed to AWS**, and no real SNS message has been sent.
  Deploying it needs `slo.py` packaged with `psycopg2`, network access to the database, the
  `PG*` variables, an SNS topic, and a schedule that runs it every minute.
- `aws-deployment/cloudformation.yaml` is an unfinished draft and has never been deployed.
  It has no ECS service and does not include the Lambda.
- The collector has not been left running for 30 real days.
- The full Docker Compose setup has not been run since the collector was added. Only its
  database service has, on GitHub Actions.
