"""Latency SLO: no statement should take longer than 1 second.

check_latency() is the rule. handler() is the AWS Lambda entry point around it,
meant to run once a minute on a schedule.
"""
import os

import psycopg2
from psycopg2.extras import RealDictCursor

LATENCY_LIMIT_MS = 1000

LATENCY_METRICS = {
    "slowest_statement_ms": "slowest statement averaged",
    "longest_running_ms": "a query still running has taken",
}


def check_latency(sample, limit_ms=LATENCY_LIMIT_MS):
    """Return one alert message for each latency metric above the limit."""
    return [
        f"{text} {sample[name]:.0f} ms (limit {limit_ms} ms)"
        for name, text in LATENCY_METRICS.items()
        if sample[name] is not None and sample[name] > limit_ms
    ]


def recent_alerts(cur):
    """Check the worst latency stored in the last minute."""
    cur.execute("""
        SELECT count(*) AS samples,
               max(slowest_statement_ms) AS slowest_statement_ms,
               max(longest_running_ms) AS longest_running_ms
        FROM metrics_history WHERE ts > now() - interval '1 minute'
    """)
    worst = cur.fetchone()
    if not worst["samples"]:  # a stopped collector must not look like good latency
        return ["no metrics collected in the last minute"]
    return check_latency(worst)


def handler(event, context):
    """Log any recent alerts and send them to the SNS topic, if one is set."""
    conn = psycopg2.connect("", cursor_factory=RealDictCursor, connect_timeout=5)
    try:
        with conn.cursor() as cur:
            alerts = recent_alerts(cur)
    finally:
        conn.close()

    for alert in alerts:
        print("ALERT", alert)

    topic = os.environ.get("SNS_TOPIC_ARN")
    if alerts and topic:
        import boto3  # included in the Lambda Python runtime

        boto3.client("sns").publish(
            TopicArn=topic, Subject="CloudMetrics latency alert", Message="\n".join(alerts)
        )
    return {"alerts": alerts}
