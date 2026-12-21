import sqlite3

import pytest
from alembic import command, op
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from monitor.db import create_db_engine

JOB = "INSERT INTO jobs VALUES ('job', 'Job', 'A job', {anchor}, {interval}, {grace})"
RUN = (
    "INSERT INTO runs VALUES ('{run_id}', '{job}', {slot}, {slot}, {slot}, {slot},"
    " '{status}', 'Done', {records}, {error}, NULL)"
)


def job(anchor=0, interval=3600, grace=300):
    return text(JOB.format(anchor=anchor, interval=interval, grace=grace))


def run(run_id="a", job="job", slot=0, status="success", records=1, error="NULL"):
    values = locals()
    return text(RUN.format(**values))


@pytest.fixture
def connection(db_path):
    engine = create_db_engine(db_path)
    with engine.connect() as connection:
        yield connection
    engine.dispose()


def test_models_match_the_migration(db_path, alembic_config):
    command.check(alembic_config)


def test_downgrade_reverses_the_upgrade(db_path, alembic_config):
    command.downgrade(alembic_config, "base")
    command.upgrade(alembic_config, "head")


def test_interrupted_upgrade_can_be_rerun(tmp_path, monkeypatch, alembic_config):
    path = str(tmp_path / "monitor.db")
    monkeypatch.setenv("MONITOR_DB_PATH", path)
    create_table = op.create_table

    def interrupt_before_runs(name, *args, **kwargs):
        if name == "runs":
            raise KeyboardInterrupt
        return create_table(name, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(op, "create_table", interrupt_before_runs)
        with pytest.raises(KeyboardInterrupt):
            command.upgrade(alembic_config, "head")

    connection = sqlite3.connect(path)
    try:
        assert connection.execute("SELECT name FROM sqlite_master").fetchall() == []
    finally:
        connection.close()
    command.upgrade(alembic_config, "head")
    command.check(alembic_config)


def test_connection_settings(connection):
    assert connection.scalar(text("PRAGMA foreign_keys")) == 1
    assert connection.scalar(text("PRAGMA busy_timeout")) == 5000
    assert connection.scalar(text("PRAGMA journal_mode")) == "wal"


def test_connections_are_not_capped(db_path):
    # More than the API's 40 worker threads; a capped pool would time out.
    engine = create_db_engine(db_path)
    connections = [engine.connect() for _ in range(50)]
    for connection in connections:
        connection.close()
    engine.dispose()


@pytest.mark.parametrize(
    "values",
    [
        {"anchor": -1_000_000},
        {"anchor": 1},
        {"interval": 59, "grace": 0},
        {"interval": 604_801},
        {"grace": -1},
        {"grace": 3600},
    ],
)
def test_jobs_constraints(connection, values):
    with pytest.raises(IntegrityError):
        connection.execute(job(**values))


@pytest.mark.parametrize(
    "values",
    [
        {"run_id": "existing", "slot": 1},
        {"slot": 0},
        {"slot": 1, "job": "missing"},
        {"slot": 1, "status": "running"},
        {"slot": 1, "records": -1},
        {"slot": 1, "records": 2_147_483_648},
        {"slot": 1, "status": "failure"},
        {"slot": 1, "error": "'Unexpected'"},
    ],
)
def test_runs_constraints(connection, values):
    connection.execute(job())
    connection.execute(run(run_id="existing"))
    with pytest.raises(IntegrityError):
        connection.execute(run(**values))
