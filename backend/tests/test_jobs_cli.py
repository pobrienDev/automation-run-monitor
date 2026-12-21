import sqlite3

import pytest

from monitor.jobs import main

OPTIONS = {
    "--job-key": "hourly-import",
    "--name": "Hourly import",
    "--description": "Validate a synthetic CSV",
    "--anchor-at": "2026-01-15T00:00:00Z",
    "--interval-seconds": "3600",
    "--grace-seconds": "300",
}


def run_register(**overrides) -> int:
    options = OPTIONS | {
        "--" + name.replace("_", "-"): value for name, value in overrides.items()
    }
    return main(["register", *(f"{name}={value}" for name, value in options.items())])


def stored_jobs(db_path) -> list[tuple]:
    connection = sqlite3.connect(db_path)
    try:
        return connection.execute("SELECT * FROM jobs").fetchall()
    finally:
        connection.close()


def test_registers_a_normalized_definition(db_path, capsys):
    assert run_register(name="  Hourly import ", anchor_at="2026-01-14T19:00:00-05:00") == 0
    assert capsys.readouterr().out == (
        "Registered hourly-import: anchor 2026-01-15T00:00:00Z, every 3600s, grace 300s\n"
    )
    assert stored_jobs(db_path) == [
        (
            "hourly-import",
            "Hourly import",
            "Validate a synthetic CSV",
            1_768_435_200_000_000,
            3600,
            300,
        )
    ]


def test_accepts_a_future_anchor(db_path):
    assert run_register(anchor_at="2999-01-01T00:00:00Z") == 0


def test_duplicate_key_leaves_the_original_untouched(db_path, capsys):
    assert run_register() == 0
    before = stored_jobs(db_path)
    assert run_register(name="Replacement", interval_seconds="60", grace_seconds="0") == 2
    assert "already registered" in capsys.readouterr().err
    assert stored_jobs(db_path) == before


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"job_key": "Hourly"}, "job_key"),
        ({"job_key": "a" * 65}, "job_key"),
        ({"name": "   "}, "name"),
        ({"description": "x" * 301}, "description"),
        ({"anchor_at": "2026-01-15T00:00:00"}, "explicit offset"),
        ({"anchor_at": "2026-01-15T00:00:00.5Z"}, "whole second"),
        ({"anchor_at": "9999-12-31T23:59:59Z"}, "too far"),
        ({"interval_seconds": "59", "grace_seconds": "0"}, "interval_seconds"),
        ({"interval_seconds": "604801"}, "interval_seconds"),
        ({"grace_seconds": "3600"}, "less than interval_seconds"),
        ({"grace_seconds": "-1"}, "grace_seconds"),
    ],
)
def test_invalid_definitions_exit_2(db_path, capsys, overrides, message):
    assert run_register(**overrides) == 2
    assert message in capsys.readouterr().err
    assert stored_jobs(db_path) == []


def test_missing_option_exits_2(db_path):
    with pytest.raises(SystemExit) as exit_info:
        main(["register", "--job-key=hourly-import"])
    assert exit_info.value.code == 2


def test_missing_database_is_not_created(tmp_path, monkeypatch, capsys):
    path = tmp_path / "absent.db"
    monkeypatch.setenv("MONITOR_DB_PATH", str(path))
    assert run_register() == 2
    assert "alembic upgrade head" in capsys.readouterr().err
    assert not path.exists()


@pytest.mark.parametrize(
    "change",
    ["DELETE FROM alembic_version", "INSERT INTO alembic_version VALUES ('other')"],
)
def test_incomplete_or_unrecognized_migration(db_path, capsys, change):
    connection = sqlite3.connect(db_path)
    try:
        connection.execute(change)
        connection.commit()
    finally:
        connection.close()
    assert run_register() == 2
    assert "incomplete or unrecognized migration" in capsys.readouterr().err
    assert stored_jobs(db_path) == []


def test_unmigrated_database(tmp_path, monkeypatch, capsys):
    path = tmp_path / "empty.db"
    path.touch()
    monkeypatch.setenv("MONITOR_DB_PATH", str(path))
    assert run_register() == 2
    assert "alembic upgrade head" in capsys.readouterr().err
