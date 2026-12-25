from contextlib import closing

import psycopg2
from flask import Flask, jsonify, request
from flask_cors import CORS

import collector
import slo

app = Flask(__name__)
CORS(app)  # Allow the frontend to talk to us


@app.errorhandler(psycopg2.Error)
def database_error(e):
    app.logger.error("database error: %s", e)
    return jsonify({"error": "Database unavailable"}), 503


@app.route('/health')
def health():
    return jsonify({"status": "healthy"}), 200


@app.route('/metrics/current')
def current():
    """The newest sample, its age, and any latency alerts it raises."""
    with closing(collector.connect()) as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT *, extract(epoch FROM now() - ts)::float8 AS age_seconds
            FROM metrics_history ORDER BY ts DESC LIMIT 1
        """)
        sample = cur.fetchone()
    if sample is None:
        return jsonify({"error": "No samples yet"}), 404
    del sample["ts"]
    return jsonify({
        "age_seconds": sample.pop("age_seconds"),
        "metrics": sample,
        "alerts": slo.check_latency(sample),
    })


@app.route('/metrics/history')
def history():
    """Every metric over the last ?hours=N, up to the 30 days that are kept."""
    hours = request.args.get("hours", default=1, type=int)
    if not 1 <= hours <= collector.RETENTION_DAYS * 24:
        return jsonify({"error": f"hours must be 1 to {collector.RETENTION_DAYS * 24}"}), 400
    with closing(collector.connect()) as conn, conn.cursor() as cur:
        return jsonify(collector.history(cur, hours))


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000)
