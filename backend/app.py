import os
import time
from contextlib import contextmanager

import psycopg
from flask import Flask, jsonify, request
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from psycopg.rows import dict_row

app = Flask(__name__)
DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "",
)

REQUEST_COUNT = Counter(
    "ticket_api_requests_total",
    "Total HTTP requests handled by the ticket API",
    ["method", "endpoint", "status"],
)
REQUEST_LATENCY = Histogram(
    "ticket_api_request_duration_seconds",
    "HTTP request duration in seconds",
    ["method", "endpoint"],
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS issues (
    id SERIAL PRIMARY KEY,
    title VARCHAR(160) NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    status VARCHAR(20) NOT NULL DEFAULT 'Open'
        CHECK (status IN ('Open', 'In Progress', 'Done')),
    priority VARCHAR(10) NOT NULL DEFAULT 'Medium'
        CHECK (priority IN ('Low', 'Medium', 'High')),
    assignee VARCHAR(80) NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
)
"""


@contextmanager
def get_connection():
    if DATABASE_URL:
        connection_context = psycopg.connect(DATABASE_URL, row_factory=dict_row)
    else:
        connection_context = psycopg.connect(
            host=os.environ.get("DB_HOST", "localhost"),
            dbname=os.environ.get("DB_NAME", "tickets"),
            user=os.environ.get("DB_USER", "tickets"),
            password=os.environ.get("DB_PASSWORD", "tickets"),
            row_factory=dict_row,
        )
    with connection_context as connection:
        yield connection


def initialize_database():
    last_error = None
    for attempt in range(10):
        try:
            with get_connection() as connection:
                connection.execute(SCHEMA)
            return
        except psycopg.OperationalError as error:
            last_error = error
            if attempt < 9:
                time.sleep(2)
    raise RuntimeError("Could not connect to PostgreSQL after 10 attempts") from last_error


@app.before_request
def start_request_timer():
    request.request_started_at = time.perf_counter()


@app.after_request
def record_request(response):
    endpoint = request.endpoint or "unknown"
    REQUEST_COUNT.labels(request.method, endpoint, str(response.status_code)).inc()
    REQUEST_LATENCY.labels(request.method, endpoint).observe(
        time.perf_counter() - request.request_started_at
    )
    return response


@app.get("/health/live")
def liveness():
    return jsonify(status="alive")


@app.get("/health/ready")
def readiness():
    try:
        with get_connection() as connection:
            connection.execute("SELECT 1")
    except psycopg.Error:
        return jsonify(status="not ready"), 503
    return jsonify(status="ready")


@app.get("/metrics")
def metrics():
    return generate_latest(), 200, {"Content-Type": CONTENT_TYPE_LATEST}


@app.get("/api/issues")
def list_issues():
    with get_connection() as connection:
        rows = connection.execute(
            """SELECT id, title, description, status, priority, assignee,
                      created_at, updated_at
               FROM issues ORDER BY updated_at DESC, id DESC"""
        ).fetchall()
    return jsonify([dict(row) for row in rows])


@app.post("/api/issues")
def create_issue():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify(error="Request body must be a JSON object"), 400
    allowed = {"title", "description", "status", "priority", "assignee"}
    if not set(data).issubset(allowed):
        return jsonify(error="Request contains unknown issue fields"), 400
    title = data.get("title", "")
    if not isinstance(title, str):
        return jsonify(error="Title must be a string"), 400
    title = title.strip()
    if not title:
        return jsonify(error="Title is required"), 400
    if len(title) > 160:
        return jsonify(error="Title must be 160 characters or fewer"), 400

    status = data.get("status", "Open")
    priority = data.get("priority", "Medium")
    if not isinstance(status, str) or not isinstance(priority, str):
        return jsonify(error="Status and priority must be strings"), 400
    if status not in ("Open", "In Progress", "Done"):
        return jsonify(error="Status must be Open, In Progress, or Done"), 400
    if priority not in ("Low", "Medium", "High"):
        return jsonify(error="Priority must be Low, Medium, or High"), 400
    description = data.get("description", "")
    assignee = data.get("assignee", "")
    if not isinstance(description, str) or not isinstance(assignee, str):
        return jsonify(error="Description and assignee must be strings"), 400
    if len(assignee) > 80:
        return jsonify(error="Assignee must be 80 characters or fewer"), 400

    with get_connection() as connection:
        row = connection.execute(
            """INSERT INTO issues (title, description, status, priority, assignee)
               VALUES (%s, %s, %s, %s, %s)
               RETURNING id, title, description, status, priority, assignee,
                         created_at, updated_at""",
            (
                title,
                description.strip(),
                status,
                priority,
                assignee.strip(),
            ),
        ).fetchone()
    return jsonify(dict(row)), 201


@app.patch("/api/issues/<int:issue_id>")
def update_issue(issue_id):
    data = request.get_json(silent=True) or {}
    allowed = {"title", "description", "status", "priority", "assignee"}
    if not isinstance(data, dict) or not data or not set(data).issubset(allowed):
        return jsonify(error="Provide one or more valid issue fields"), 400

    if "title" in data:
        if not isinstance(data["title"], str):
            return jsonify(error="Title must be a string"), 400
        data["title"] = data["title"].strip()
        if not data["title"] or len(data["title"]) > 160:
            return jsonify(error="Title must be between 1 and 160 characters"), 400
    if "status" in data and data["status"] not in ("Open", "In Progress", "Done"):
        return jsonify(error="Status must be Open, In Progress, or Done"), 400
    if "priority" in data and data["priority"] not in ("Low", "Medium", "High"):
        return jsonify(error="Priority must be Low, Medium, or High"), 400
    for field in ("description", "assignee"):
        if field in data and not isinstance(data[field], str):
            return jsonify(error=f"{field.capitalize()} must be a string"), 400
    for field in ("status", "priority"):
        if field in data and not isinstance(data[field], str):
            return jsonify(error=f"{field.capitalize()} must be a string"), 400
    for field in ("description", "assignee"):
        if field in data:
            data[field] = data[field].strip()
    if "assignee" in data and len(data["assignee"]) > 80:
        return jsonify(error="Assignee must be 80 characters or fewer"), 400

    fields = list(data)
    assignments = ", ".join(f"{field} = %s" for field in fields)
    values = [data[field] for field in fields]
    with get_connection() as connection:
        row = connection.execute(
            f"""UPDATE issues SET {assignments}, updated_at = NOW()
                WHERE id = %s
                RETURNING id, title, description, status, priority, assignee,
                          created_at, updated_at""",
            (*values, issue_id),
        ).fetchone()
    if row is None:
        return jsonify(error="Issue not found"), 404
    return jsonify(dict(row))


@app.delete("/api/issues/<int:issue_id>")
def delete_issue(issue_id):
    with get_connection() as connection:
        result = connection.execute("DELETE FROM issues WHERE id = %s", (issue_id,))
    if result.rowcount == 0:
        return jsonify(error="Issue not found"), 404
    return "", 204


if __name__ == "__main__":
    initialize_database()
    app.run(host="0.0.0.0", port=5000)
