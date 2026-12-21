import logging
import sqlite3

import pytest
from fastapi.testclient import TestClient

from monitor import db
from monitor.api import create_app

RUNS = "/api/v1/runs"

pytestmark = pytest.mark.usefixtures("registered_job")


def run_count(db_path) -> int:
    connection = sqlite3.connect(db_path)
    try:
        return connection.execute("SELECT count(*) FROM runs").fetchone()[0]
    finally:
        connection.close()


def test_health(client):
    response = client.get("/api/v1/health")
    assert (response.status_code, response.json()) == (200, {"status": "ok"})


def test_health_without_a_migrated_database(tmp_path):
    app = create_app(db_path=str(tmp_path / "empty.db"), write_token="token")
    response = TestClient(app).get("/api/v1/health")
    assert response.status_code == 503
    assert response.json() == {"detail": "Database is unavailable"}


@pytest.mark.parametrize("value", [None, "", "  "])
def test_app_requires_a_write_token(monkeypatch, value):
    monkeypatch.delenv("MONITOR_WRITE_TOKEN", raising=False)
    if value is not None:
        monkeypatch.setenv("MONITOR_WRITE_TOKEN", value)
    with pytest.raises(RuntimeError, match="MONITOR_WRITE_TOKEN"):
        create_app()


@pytest.mark.parametrize("token", ["t\xf6ken", "to\x00ken", "to\tken"])
def test_app_rejects_a_token_that_cannot_be_sent(token):
    with pytest.raises(RuntimeError, match="printable ASCII"):
        create_app(write_token=token)


@pytest.mark.parametrize("token", ["tok ", " tok", "tok\r", "tok\n"])
def test_whitespace_around_the_token_is_ignored(db_path, clock, report, token):
    app = create_app(db_path=db_path, write_token=token, clock=clock)
    response = TestClient(app).post(
        RUNS, json=report, headers={"Authorization": "Bearer tok"}
    )
    assert response.status_code == 201


def test_accepted_report_can_be_read_back(client, report):
    created = client.post(RUNS, json=report)
    assert created.status_code == 201
    assert created.headers["Location"] == f"{RUNS}/{report['run_id']}"
    assert created.json() == report | {
        "received_at": "2026-01-15T10:00:05Z",
        "duration_ms": 3000,
        "reported_late": False,
    }

    read = client.get(created.headers["Location"])
    assert read.status_code == 200
    assert read.json() == created.json()


def test_optional_fields_default_to_null(client, report):
    for field in ("records_processed", "error_message", "log_excerpt"):
        del report[field]
    body = client.post(RUNS, json=report).json()
    assert body["records_processed"] is None
    assert body["error_message"] is None
    assert body["log_excerpt"] is None


def test_values_are_normalized(client, report):
    report |= {
        "run_id": report["run_id"].upper(),
        "scheduled_for": "2026-01-15T05:00:00-05:00",
        "finished_at": "2026-01-15T10:00:04.001999Z",
        "status": "failure",
        "summary": "  Import rejected ",
        "error_message": " Duplicate learner_id on CSV line 3 ",
    }
    body = client.post(RUNS, json=report).json()
    assert body["run_id"] == report["run_id"].lower()
    assert body["scheduled_for"] == "2026-01-15T10:00:00Z"
    assert body["finished_at"] == "2026-01-15T10:00:04.001999Z"
    assert body["duration_ms"] == 3001
    assert body["summary"] == "Import rejected"
    assert body["error_message"] == "Duplicate learner_id on CSV line 3"


@pytest.mark.parametrize(
    ("received_at", "late"),
    [("2026-01-15T10:05:00Z", False), ("2026-01-15T10:05:00.000001Z", True)],
)
def test_reported_late_starts_after_the_deadline(client, clock, report, received_at, late):
    clock.set(received_at)
    assert client.post(RUNS, json=report).json()["reported_late"] is late


@pytest.mark.parametrize(
    "authorization", [None, "Bearer wrong", "Bearer", "Basic dGVzdA==", "Bearer t\xf6ken"]
)
def test_write_requires_the_token(client, db_path, report, authorization):
    del client.headers["Authorization"]
    headers = {"Authorization": authorization.encode("latin-1")} if authorization else {}
    response = client.post(RUNS, json=report, headers=headers)
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert run_count(db_path) == 0


@pytest.mark.parametrize("body", [b"{bad", b"\xff", b""])
def test_token_is_checked_before_the_body_is_parsed(client, body):
    del client.headers["Authorization"]
    response = client.post(
        RUNS, content=body, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_unregistered_job(client, report):
    response = client.post(RUNS, json=report | {"job_key": "unknown-job"})
    assert (response.status_code, response.json()) == (
        404,
        {"detail": "Job is not registered"},
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"summary": "Changed"},
        {"run_id": "00000000-0000-4000-8000-000000000001"},
    ],
)
def test_reused_run_id_or_slot_conflicts(client, db_path, report, changes):
    assert client.post(RUNS, json=report).status_code == 201
    assert client.post(RUNS, json=report | changes).status_code == 409
    assert run_count(db_path) == 1


@pytest.mark.parametrize(
    "changes",
    [
        {"run_id": "not-a-uuid"},
        {"job_key": "Bad Key"},
        {"scheduled_for": "2026-01-15T10:00:00"},
        {"scheduled_for": 1768471200},
        {"started_at": "2026-01-15T09:59:59Z"},
        {"finished_at": "2026-01-15T10:00:00.999999Z"},
        {"status": "running"},
        {"summary": "   "},
        {"summary": "x" * 241},
        {"records_processed": -1},
        {"records_processed": 2_147_483_648},
        {"records_processed": 1.0},
        {"records_processed": True},
        {"records_processed": "12"},
        {"error_message": "Not allowed on success"},
        {"status": "failure"},
        {"status": "failure", "error_message": "  "},
        {"status": "failure", "error_message": "x" * 501},
        {"log_excerpt": "x" * 4001},
        {"unexpected": 1},
    ],
)
def test_invalid_reports(client, db_path, report, changes):
    response = client.post(RUNS, json=report | changes)
    assert response.status_code == 422
    assert isinstance(response.json()["detail"], list)
    assert run_count(db_path) == 0


@pytest.mark.parametrize(
    "field", ["run_id", "job_key", "scheduled_for", "started_at", "finished_at", "status", "summary"]
)
def test_required_fields(client, report, field):
    del report[field]
    assert client.post(RUNS, json=report).status_code == 422


@pytest.mark.parametrize("body", [b'{"records_processed": NaN}', b'{"summary": "\\ud800"}'])
def test_unencodable_input_is_a_validation_error(client, body):
    response = client.post(RUNS, content=body, headers={"Content-Type": "application/json"})
    assert response.status_code == 422


def test_read_unknown_and_malformed_runs(client, report):
    assert client.get(f"{RUNS}/{report['run_id']}").status_code == 404
    assert client.get(f"{RUNS}/not-a-uuid").status_code == 422


def test_busy_database_returns_503(db_path, clock, report, monkeypatch):
    monkeypatch.setattr(db, "BUSY_TIMEOUT_MS", 50)
    app = create_app(db_path=db_path, write_token="token", clock=clock)
    blocker = sqlite3.connect(db_path, isolation_level=None)
    try:
        blocker.execute("BEGIN IMMEDIATE")
        response = TestClient(app).post(
            RUNS, json=report, headers={"Authorization": "Bearer token"}
        )
    finally:
        blocker.close()
    assert response.status_code == 503
    assert run_count(db_path) == 0


def test_logs_identify_the_run_without_its_contents(client, report, caplog):
    token = client.headers["Authorization"].removeprefix("Bearer ")
    with caplog.at_level(logging.INFO):
        client.post(RUNS, json=report)
        client.post(RUNS, json=report | {"summary": "x" * 241})
    messages = [r.getMessage() for r in caplog.records if r.name == "monitor.api"]
    assert messages == [
        f"POST '/api/v1/runs' status=201 run_id={report['run_id']}",
        "POST '/api/v1/runs' status=422 run_id=-",
    ]
    assert token not in caplog.text
    assert report["summary"] not in caplog.text
    assert "Loaded CSV source" not in caplog.text
