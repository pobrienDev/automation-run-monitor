"""Delivering a report more than once must store exactly one run."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.orm import Session

RUNS = "/api/v1/runs"
OTHER_RUN_ID = "00000000-0000-4000-8000-000000000001"

pytestmark = pytest.mark.usefixtures("registered_job")


def test_identical_replay_returns_the_original(client, clock, report, run_count):
    created = client.post(RUNS, json=report)
    clock.set("2026-01-15T12:34:56Z")
    replayed = client.post(RUNS, json=report)
    assert (created.status_code, replayed.status_code) == (201, 200)
    assert replayed.json() == created.json()
    assert replayed.json()["received_at"] == "2026-01-15T10:00:05Z"
    assert run_count() == 1


def test_replay_compares_normalized_values(client, report, run_count):
    created = client.post(RUNS, json=report)
    replayed = client.post(
        RUNS,
        json=report
        | {
            "run_id": report["run_id"].upper(),
            "scheduled_for": "2026-01-15T05:00:00-05:00",
            "started_at": "2026-01-15T15:30:01+05:30",
            "finished_at": "2026-01-15T10:00:04.000Z",
            "summary": f"  {report['summary']} ",
        },
    )
    assert replayed.status_code == 200
    assert replayed.json() == created.json()
    assert run_count() == 1


def test_replay_ignores_the_clock(client, clock, report):
    assert client.post(RUNS, json=report).status_code == 201
    # A corrected server clock would now place this slot in the future.
    clock.set("2026-01-15T09:30:00Z")
    assert client.post(RUNS, json=report).status_code == 200


@pytest.mark.parametrize(
    "changes",
    [
        {"job_key": "unknown-job"},
        {"scheduled_for": "2026-01-15T09:00:00Z"},
        {"started_at": "2026-01-15T10:00:01.000001Z"},
        {"finished_at": "2026-01-15T10:00:05Z"},
        {"status": "failure", "error_message": "Failed"},
        {"summary": "Changed"},
        {"records_processed": 13},
        {"records_processed": None},
        {"log_excerpt": None},
    ],
)
def test_changed_content_conflicts(client, report, run_count, changes):
    created = client.post(RUNS, json=report)
    response = client.post(RUNS, json=report | changes)
    assert response.status_code == 409
    assert response.json() == {"detail": "This run ID already has a different report"}
    assert client.get(f"{RUNS}/{report['run_id']}").json() == created.json()
    assert run_count() == 1


def test_changed_error_message_conflicts(client, report):
    report |= {"status": "failure", "error_message": "First"}
    assert client.post(RUNS, json=report).status_code == 201
    assert client.post(RUNS, json=report | {"error_message": "Second"}).status_code == 409


def test_second_run_for_a_slot_conflicts(client, report, run_count):
    assert client.post(RUNS, json=report).status_code == 201
    response = client.post(RUNS, json=report | {"run_id": OTHER_RUN_ID})
    assert response.status_code == 409
    assert response.json() == {
        "detail": "This job slot already has a report from another run"
    }
    assert client.get(f"{RUNS}/{OTHER_RUN_ID}").status_code == 404
    assert run_count() == 1


@pytest.fixture
def post_together(client):
    """Post two reports that both pass the lookup before either is inserted."""

    def post(*reports: dict) -> list:
        barrier = Barrier(len(reports), timeout=10)

        def wait_for_the_other(*_) -> None:
            barrier.wait()

        def send(report: dict):
            return TestClient(client.app, headers=client.headers).post(RUNS, json=report)

        event.listen(Session, "before_flush", wait_for_the_other)
        try:
            with ThreadPoolExecutor(len(reports)) as pool:
                return list(pool.map(send, reports))
        finally:
            event.remove(Session, "before_flush", wait_for_the_other)

    return post


def test_concurrent_identical_reports(post_together, report, run_count):
    responses = post_together(report, report)
    assert sorted(r.status_code for r in responses) == [200, 201]
    assert responses[0].json() == responses[1].json()
    assert run_count() == 1


def test_concurrent_changed_reports_with_one_run_id(post_together, report, run_count):
    responses = post_together(report, report | {"summary": "Changed"})
    assert sorted(r.status_code for r in responses) == [201, 409]
    assert run_count() == 1


def test_concurrent_runs_competing_for_a_slot(post_together, client, report, run_count):
    reports = [report, report | {"run_id": OTHER_RUN_ID}]
    responses = post_together(*reports)
    assert sorted(r.status_code for r in responses) == [201, 409]
    # The stored run is the one that was told it was created.
    winner = next(r.json() for r in responses if r.status_code == 201)
    assert client.get(f"{RUNS}/{winner['run_id']}").json() == winner
    assert run_count() == 1
