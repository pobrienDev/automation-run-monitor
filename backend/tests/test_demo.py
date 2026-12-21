"""The demo seed, and the importer reporting to the real API."""

import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from alembic import command
from fastapi.testclient import TestClient

from monitor import db, demo, reporter
from monitor.api import create_app
from monitor.db import DatabaseError
from monitor.demo import main as demo_cli
from monitor.jobs import main as jobs_cli
from monitor.synthetic_import import main as import_cli
from monitor.timestamps import parse_timestamp

JOBS = "/api/v1/jobs"
NOW = "2026-01-15T10:15:00Z"
SLOT = "2026-01-15T10:00:00Z"
FIXTURES = Path(__file__).parents[2] / "fixtures"


def stored(db_path) -> list[tuple]:
    connection = sqlite3.connect(db_path)
    try:
        return [
            *connection.execute("SELECT * FROM jobs ORDER BY job_key"),
            *connection.execute("SELECT * FROM runs ORDER BY run_id"),
        ]
    finally:
        connection.close()


@pytest.fixture
def seeded(client, clock, monkeypatch):
    """The API and reporter sharing one clock, at the moment of seeding."""
    assert demo_cli(["seed", "--now", NOW]) == 0
    clock.set(NOW)
    monkeypatch.setattr(reporter, "now_us", clock)
    monkeypatch.setattr(
        reporter, "open_client", lambda: TestClient(client.app, headers=client.headers)
    )
    return client


def states(client) -> dict[str, str]:
    return {job["job_key"]: job["state"] for job in client.get(JOBS).json()["items"]}


def run_import(job_key: str, fixture: str, scheduled_for: str = "current") -> int:
    return import_cli(
        [
            f"--job-key={job_key}",
            f"--scheduled-for={scheduled_for}",
            f"--csv={FIXTURES / fixture}",
        ]
    )


def test_seed_shows_all_four_states(seeded):
    assert states(seeded) == {
        "synthetic-import": "healthy",
        "synthetic-validation": "failed",
        "synthetic-reconcile": "overdue",
        "synthetic-upcoming": "pending",
    }
    reconcile = seeded.get(f"{JOBS}/synthetic-reconcile").json()["job"]
    assert reconcile["evaluated_slot"] == SLOT
    assert reconcile["last_success_at"] == "2026-01-14T10:00:04Z"
    for job in seeded.get(JOBS).json()["items"]:
        assert (job["interval_seconds"], job["grace_seconds"]) == (86_400, 300)
    upcoming = seeded.get(f"{JOBS}/synthetic-upcoming").json()["job"]
    assert upcoming["anchor_at"] == "2026-01-16T10:15:00Z"


def test_states_last_for_the_length_of_a_demo(seeded, clock):
    before = states(seeded)
    clock.set("2026-01-16T09:15:00Z")
    assert states(seeded) == before


def test_seeded_runs(seeded):
    healthy = seeded.get(f"{JOBS}/synthetic-import/runs").json()["items"]
    assert [(run["records_processed"], run["reported_late"]) for run in healthy] == [
        (2, False)
    ]
    assert healthy[0]["started_at"] == "2026-01-15T10:00:01Z"
    assert healthy[0]["finished_at"] == "2026-01-15T10:00:04Z"
    assert healthy[0]["received_at"] == "2026-01-15T10:00:05Z"

    job = seeded.get(f"{JOBS}/synthetic-validation").json()["job"]
    failed = seeded.get(f"/api/v1/runs/{job['evaluated_run_id']}").json()
    assert failed["error_message"] == "Duplicate learner_id on CSV line 3"
    assert "Duplicate learner_id" in failed["log_excerpt"]


def test_late_import_clears_the_overdue_job(seeded):
    assert run_import("synthetic-reconcile", "enrollment-good.csv") == 0
    job = seeded.get(f"{JOBS}/synthetic-reconcile").json()["job"]
    assert (job["state"], job["evaluated_slot"]) == ("healthy", SLOT)
    run = seeded.get(f"/api/v1/runs/{job['evaluated_run_id']}").json()
    assert run["reported_late"] is True
    assert run["summary"] == "Accepted 2 synthetic enrollment rows"
    assert run["log_excerpt"] == "Loaded CSV source\nAccepted 2 rows"


def test_failed_import_is_recorded(seeded):
    assert run_import("synthetic-reconcile", "enrollment-bad.csv") == 1
    job = seeded.get(f"{JOBS}/synthetic-reconcile").json()["job"]
    run = seeded.get(f"/api/v1/runs/{job['evaluated_run_id']}").json()
    assert (job["state"], run["records_processed"]) == ("failed", None)
    assert run["error_message"] == "Duplicate learner_id on CSV line 3"


def test_rerunning_a_reported_slot_is_refused(seeded, capsys):
    assert run_import("synthetic-validation", "enrollment-good.csv") == 2
    assert "already has a report" in capsys.readouterr().err
    assert states(seeded)["synthetic-validation"] == "failed"


def test_off_schedule_slot_is_refused(seeded, capsys):
    code = run_import("synthetic-reconcile", "enrollment-good.csv", "2026-01-15T10:01:00Z")
    assert code == 2
    assert "HTTP 422" in capsys.readouterr().err


def test_job_registered_after_the_seed_accepts_a_current_run(seeded):
    code = jobs_cli(
        [
            "register",
            "--job-key=hourly-import",
            "--name=Hourly import",
            "--description=Demo",
            "--anchor-at=2026-01-15T00:00:00Z",
            "--interval-seconds=3600",
            "--grace-seconds=300",
        ]
    )
    assert code == 0
    assert states(seeded)["hourly-import"] == "overdue"
    assert run_import("hourly-import", "enrollment-good.csv") == 0
    assert states(seeded)["hourly-import"] == "healthy"


def test_seed_is_deterministic(db_path, tmp_path, monkeypatch, alembic_config, capsys):
    assert demo_cli(["seed", "--now", "2026-01-15T10:15:00.999Z"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "Seeded 4 jobs at 2026-01-15T10:15:00Z",
        "  synthetic-import      healthy   anchor 2026-01-15T10:00:00Z",
        "  synthetic-validation  failed    anchor 2026-01-15T10:00:00Z",
        "  synthetic-reconcile   overdue   anchor 2026-01-14T10:00:00Z",
        "  synthetic-upcoming    pending   anchor 2026-01-16T10:15:00Z",
    ]
    first = stored(db_path)

    second_path = str(tmp_path / "second.db")
    monkeypatch.setenv("MONITOR_DB_PATH", second_path)
    command.upgrade(alembic_config, "head")
    assert demo_cli(["seed", "--now", "2026-01-15T05:15:00-05:00"]) == 0
    assert stored(second_path) == first


def test_seed_uses_the_clock_by_default(db_path):
    assert demo_cli(["seed"]) == 0
    live = TestClient(create_app(db_path=db_path))
    assert sorted(states(live).values()) == ["failed", "healthy", "overdue", "pending"]


OWN_JOB = "INSERT INTO jobs VALUES ('own-job', 'Own', 'Not from the seed', 0, 60, 0)"


def test_seed_refuses_a_database_with_jobs(db_path, capsys):
    connection = sqlite3.connect(db_path)
    connection.execute(OWN_JOB)
    connection.commit()
    connection.close()
    before = stored(db_path)
    assert demo_cli(["seed"]) == 2
    assert "already contains jobs" in capsys.readouterr().err
    assert stored(db_path) == before


def test_seed_sees_a_job_being_added_at_the_same_time(db_path):
    other = sqlite3.connect(db_path, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    other.execute(OWN_JOB)
    with ThreadPoolExecutor(1) as pool:
        seeding = pool.submit(demo.seed, demo.demo_jobs(parse_timestamp(NOW)), db_path)
        time.sleep(0.2)
        other.execute("COMMIT")
        with pytest.raises(DatabaseError, match="already contains jobs"):
            seeding.result()
    other.close()
    assert len(stored(db_path)) == 1


REGISTER = [
    "register",
    "--job-key=own-job",
    "--name=Own",
    "--description=Demo",
    "--anchor-at=2026-01-15T00:00:00Z",
    "--interval-seconds=60",
    "--grace-seconds=0",
]


@pytest.mark.parametrize(("cli", "arguments"), [(demo_cli, ["seed"]), (jobs_cli, REGISTER)])
def test_commands_explain_an_unusable_database(
    db_path, tmp_path, monkeypatch, capsys, cli, arguments
):
    monkeypatch.setattr(db, "BUSY_TIMEOUT_MS", 50)
    other = sqlite3.connect(db_path, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    assert cli(arguments) == 2
    assert "error: could not use" in (error := capsys.readouterr().err)
    assert "database is locked" in error
    other.close()

    not_a_database = tmp_path / "notes.db"
    not_a_database.write_text("These are notes, not a database. " * 100)
    monkeypatch.setenv("MONITOR_DB_PATH", str(not_a_database))
    assert cli(arguments) == 2
    assert "file is not a database" in capsys.readouterr().err


def test_seed_needs_a_migrated_database(tmp_path, monkeypatch, capsys):
    path = tmp_path / "absent.db"
    monkeypatch.setenv("MONITOR_DB_PATH", str(path))
    assert demo_cli(["seed"]) == 2
    assert "alembic upgrade head" in capsys.readouterr().err
    assert not path.exists()


def test_seed_stores_everything_or_nothing(db_path, monkeypatch):
    # The last job cannot be stored, so the first three must not be either.
    jobs = demo.demo_jobs(parse_timestamp(NOW))
    jobs[-1] = jobs[0]
    monkeypatch.setattr(demo, "demo_jobs", lambda now: jobs)
    assert demo_cli(["seed"]) == 2
    assert stored(db_path) == []


@pytest.mark.parametrize(
    "now", ["2026-01-15T10:15:00", "1970-01-01T00:00:00Z", "9999-12-31T00:00:00Z", "soon"]
)
def test_seed_rejects_unusable_times(db_path, now):
    with pytest.raises(SystemExit) as exit_info:
        demo_cli(["seed", "--now", now])
    assert exit_info.value.code == 2
    assert stored(db_path) == []


@pytest.mark.parametrize("now", ["1970-01-02T00:15:00Z", "9999-12-29T23:59:59Z"])
def test_seed_accepts_the_earliest_and_latest_times(db_path, now):
    assert demo_cli(["seed", "--now", now]) == 0
