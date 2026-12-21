import sqlite3

import pytest
from sqlalchemy import Engine, event

from monitor.jobs import main as jobs_cli

JOBS = "/api/v1/jobs"
JOB = f"{JOBS}/synthetic-import"
RUNS = "/api/v1/runs"

pytestmark = pytest.mark.usefixtures("registered_job")


def register(key: str, name: str, anchor_at: str = "2026-01-15T09:00:00Z") -> None:
    code = jobs_cli(
        [
            "register",
            f"--job-key={key}",
            f"--name={name}",
            "--description=Demo",
            f"--anchor-at={anchor_at}",
            "--interval-seconds=3600",
            "--grace-seconds=300",
        ]
    )
    assert code == 0


@pytest.fixture
def submit(client, clock, report):
    """Post a report for an hour's slot, received five seconds in by default."""

    def post(hour: int, status: str = "success", received: str | None = None) -> str:
        slot = f"2026-01-15T{hour:02}:00"
        clock.set(received or f"{slot}:05Z")
        body = report | {
            "run_id": f"00000000-0000-4000-8000-{hour:012}",
            "scheduled_for": f"{slot}:00Z",
            "started_at": f"{slot}:01Z",
            "finished_at": f"{slot}:04Z",
            "status": status,
            "error_message": "Failed" if status == "failure" else None,
        }
        assert client.post(RUNS, json=body).status_code == 201
        return body["run_id"]

    return post


def test_job_matches_the_documented_example(client, clock, submit):
    submit(9)
    clock.set("2026-01-15T10:06:00Z")
    assert client.get(JOB).json() == {
        "as_of": "2026-01-15T10:06:00Z",
        "job": {
            "job_key": "synthetic-import",
            "name": "Synthetic import",
            "description": "Demo CSV import",
            "anchor_at": "2026-01-15T09:00:00Z",
            "interval_seconds": 3600,
            "grace_seconds": 300,
            "state": "overdue",
            "evaluated_slot": "2026-01-15T10:00:00Z",
            "deadline_at": "2026-01-15T10:05:00Z",
            "next_scheduled_for": "2026-01-15T11:00:00Z",
            "evaluated_run_id": None,
            "last_success_at": "2026-01-15T09:00:04Z",
        },
    }


def test_job_before_its_first_slot(client, clock):
    clock.set("2026-01-15T08:00:00Z")
    job = client.get(JOB).json()["job"]
    assert job["state"] == "pending"
    assert job["evaluated_slot"] == job["next_scheduled_for"] == "2026-01-15T09:00:00Z"
    assert job["deadline_at"] == "2026-01-15T09:05:00Z"
    assert job["evaluated_run_id"] is None
    assert job["last_success_at"] is None


def test_overdue_starts_at_the_deadline_and_a_late_success_clears_it(client, clock, submit):
    clock.set("2026-01-15T09:04:59.999999Z")
    assert client.get(JOB).json()["job"]["state"] == "pending"
    clock.set("2026-01-15T09:05:00Z")
    assert client.get(JOB).json()["job"]["state"] == "overdue"

    run_id = submit(9, received="2026-01-15T09:06:00Z")
    job = client.get(JOB).json()["job"]
    assert (job["state"], job["evaluated_run_id"]) == ("healthy", run_id)
    assert client.get(f"{RUNS}/{run_id}").json()["reported_late"] is True


def test_last_success_survives_a_failure(client, submit):
    submit(9)
    failed = submit(10, "failure")
    job = client.get(JOB).json()["job"]
    assert (job["state"], job["evaluated_run_id"]) == ("failed", failed)
    assert job["last_success_at"] == "2026-01-15T09:00:04Z"


def test_historical_success_updates_only_last_success(client, submit):
    failed = submit(11, "failure")
    submit(10, received="2026-01-15T11:01:00Z")
    submit(9, received="2026-01-15T11:02:00Z")
    job = client.get(JOB).json()["job"]
    assert (job["state"], job["evaluated_run_id"]) == ("failed", failed)
    # The greatest slot wins, whatever order the reports arrived in.
    assert job["last_success_at"] == "2026-01-15T10:00:04Z"


def test_reports_received_after_as_of_are_not_counted(client, clock, submit):
    submit(9, received="2026-01-15T09:06:00Z")
    clock.set("2026-01-15T09:05:59.999999Z")
    job = client.get(JOB).json()["job"]
    assert (job["state"], job["last_success_at"]) == ("overdue", None)
    clock.set("2026-01-15T09:06:00Z")
    assert client.get(JOB).json()["job"]["state"] == "healthy"


@pytest.mark.parametrize("path", [JOBS, JOB, f"{JOB}/runs"])
def test_response_describes_one_moment(client, clock, db_path, path):
    clock.set("2026-01-15T09:06:00Z")
    before = client.get(path).json()
    moved_on = []

    def move_on_after_the_first_query(_conn, _cursor, statement, *_) -> None:
        if "FROM jobs" in statement and not moved_on:
            moved_on.append(True)
            clock.set("2026-01-15T10:30:00Z")
            other = sqlite3.connect(db_path)
            other.execute(
                "INSERT INTO runs SELECT '00000000-0000-4000-8000-000000000009',"
                " job_key, anchor_at_us, anchor_at_us, anchor_at_us, anchor_at_us,"
                " 'success', 'Done', 1, NULL, NULL FROM jobs"
            )
            other.commit()
            other.close()

    event.listen(Engine, "after_cursor_execute", move_on_after_the_first_query)
    try:
        during = client.get(path).json()
    finally:
        event.remove(Engine, "after_cursor_execute", move_on_after_the_first_query)
    assert moved_on
    assert during == before
    assert client.get(path).json() != before


def test_job_list_is_sorted_and_agrees_with_job_reads(client, clock, submit):
    submit(9)
    register("z-second", "Alpha")
    register("a-first", "Alpha")
    register("future", "Zulu", anchor_at="2026-02-01T00:00:00Z")
    clock.set("2026-01-15T09:30:00Z")

    body = client.get(JOBS).json()
    assert body["as_of"] == "2026-01-15T09:30:00Z"
    assert [
        (item["job_key"], item["state"], item["last_success_at"])
        for item in body["items"]
    ] == [
        ("a-first", "overdue", None),
        ("z-second", "overdue", None),
        ("synthetic-import", "healthy", "2026-01-15T09:00:04Z"),
        ("future", "pending", None),
    ]
    for item in body["items"]:
        assert client.get(f"{JOBS}/{item['job_key']}").json()["job"] == item


def test_history_is_newest_slot_first_and_paged(client, submit):
    # Reports arrive out of order, so slot order and arrival order differ.
    submit(11)
    submit(9, received="2026-01-15T11:01:00Z")
    submit(10, "failure", received="2026-01-15T11:02:00Z")

    def page(**params) -> dict:
        body = client.get(f"{JOB}/runs", params=params).json()
        body["items"] = [item["scheduled_for"][11:13] for item in body["items"]]
        return body

    assert page() == {"items": ["11", "10", "09"], "limit": 20, "offset": 0, "total": 3}
    assert page(limit=2) == {"items": ["11", "10"], "limit": 2, "offset": 0, "total": 3}
    assert page(limit=2, offset=2) == {"items": ["09"], "limit": 2, "offset": 2, "total": 3}
    assert page(offset=3)["items"] == []


def test_history_items_leave_out_detail_fields(client, submit):
    run_id = submit(9, "failure")
    detail = client.get(f"{RUNS}/{run_id}").json()
    del detail["error_message"], detail["log_excerpt"]
    assert client.get(f"{JOB}/runs").json()["items"] == [detail]


def test_history_belongs_to_one_job(client, submit):
    submit(9)
    register("other", "Other")
    assert client.get(f"{JOBS}/other/runs").json() == {
        "items": [],
        "limit": 20,
        "offset": 0,
        "total": 0,
    }


@pytest.mark.parametrize(
    "params",
    [
        {"limit": 0},
        {"limit": 101},
        {"limit": "ten"},
        {"limit": 1.5},
        {"offset": -1},
        {"offset": 2**63},
    ],
)
def test_invalid_paging(client, params):
    assert client.get(f"{JOB}/runs", params=params).status_code == 422


@pytest.mark.parametrize("params", [{"limit": 100}, {"offset": 2**63 - 1}])
def test_paging_limits_are_accepted(client, params):
    assert client.get(f"{JOB}/runs", params=params).status_code == 200


@pytest.mark.parametrize("path", ["unknown-job", "unknown-job/runs", "Not%20a%20key"])
def test_unknown_job(client, path):
    response = client.get(f"{JOBS}/{path}")
    assert (response.status_code, response.json()) == (404, {"detail": "Job not found"})
