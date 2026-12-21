import os
import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from monitor.api import create_app
from monitor.jobs import main as jobs_cli
from monitor.timestamps import parse_timestamp

BACKEND = Path(__file__).parent.parent
# CI supplies this from the job environment.
TOKEN = os.environ.setdefault("MONITOR_WRITE_TOKEN", "test-only-token")


@pytest.fixture
def alembic_config() -> Config:
    return Config(BACKEND / "alembic.ini")


@pytest.fixture
def db_path(tmp_path, monkeypatch, alembic_config) -> str:
    """A new file-backed database, migrated from empty."""
    path = str(tmp_path / "monitor.db")
    monkeypatch.setenv("MONITOR_DB_PATH", path)
    command.upgrade(alembic_config, "head")
    return path


@pytest.fixture
def registered_job(db_path) -> str:
    code = jobs_cli(
        [
            "register",
            "--job-key=synthetic-import",
            "--name=Synthetic import",
            "--description=Demo CSV import",
            "--anchor-at=2026-01-15T09:00:00Z",
            "--interval-seconds=3600",
            "--grace-seconds=300",
        ]
    )
    assert code == 0
    return "synthetic-import"


class Clock:
    def __init__(self, now: str) -> None:
        self.set(now)

    def set(self, now: str) -> None:
        self.now_us = parse_timestamp(now)

    def __call__(self) -> int:
        return self.now_us


@pytest.fixture
def clock() -> Clock:
    return Clock("2026-01-15T10:00:05Z")


@pytest.fixture
def client(db_path, clock):
    app = create_app(db_path=db_path, clock=clock)
    with TestClient(app) as client:
        client.headers["Authorization"] = f"Bearer {TOKEN}"
        yield client


@pytest.fixture
def run_count(db_path):
    def count() -> int:
        connection = sqlite3.connect(db_path)
        try:
            return connection.execute("SELECT count(*) FROM runs").fetchone()[0]
        finally:
            connection.close()

    return count


@pytest.fixture
def report() -> dict:
    return {
        "run_id": "85fa8156-af15-4517-b4f0-1a384453a24a",
        "job_key": "synthetic-import",
        "scheduled_for": "2026-01-15T10:00:00Z",
        "started_at": "2026-01-15T10:00:01Z",
        "finished_at": "2026-01-15T10:00:04Z",
        "status": "success",
        "summary": "Accepted 12 synthetic enrollment rows",
        "records_processed": 12,
        "error_message": None,
        "log_excerpt": "Loaded CSV source\nAccepted 12 rows",
    }
