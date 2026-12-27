"""Alerts against a scripted Slack: no network."""

import json
import sqlite3
import threading
import urllib.request

import httpx
import pytest
from alembic import command

from monitor import alerts
from monitor.jobs import main as jobs_cli
from monitor.timestamps import parse_timestamp

SLACK = httpx.URL("https://hooks.slack.com/services/T000/B000/secret-part")
RUNS = "/api/v1/runs"
JOB = {
    "--description": "x",
    "--anchor-at": "2026-01-15T09:00:00Z",
    "--interval-seconds": "3600",
    "--grace-seconds": "300",
}


class Slack:
    """Replies 200 unless told otherwise, and keeps each message."""

    def __init__(self) -> None:
        self.reply: int | Exception = 200
        self.messages: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if isinstance(self.reply, Exception):
            raise self.reply
        if self.reply == 200:
            self.messages.append(json.loads(request.content)["text"])
        return httpx.Response(self.reply, text="ok")


@pytest.fixture
def slack(monkeypatch) -> Slack:
    slack = Slack()
    client = httpx.Client

    def scripted_client(**options) -> httpx.Client:
        return client(transport=httpx.MockTransport(slack), **options)

    monkeypatch.setattr(alerts.httpx, "Client", scripted_client)
    monkeypatch.setenv("MONITOR_SLACK_WEBHOOK_URL", str(SLACK))
    return slack


@pytest.fixture
def at(monkeypatch):
    """Run a check at a time on 2026-01-15, and return its exit code."""

    def check(time: str) -> int:
        monkeypatch.setattr(
            alerts, "now_us", lambda: parse_timestamp(f"2026-01-15T{time}Z")
        )
        return alerts.main(["check"])

    return check


@pytest.fixture
def submit(client, clock, report):
    def post(
        slot: str, status: str, received: str, summary: str = "Accepted 12 rows"
    ) -> None:
        clock.set(f"2026-01-15T{received}Z")
        body = report | {
            "scheduled_for": f"2026-01-15T{slot}Z",
            "started_at": f"2026-01-15T{slot}Z",
            "finished_at": f"2026-01-15T{slot}Z",
            "status": status,
            "summary": summary,
            "error_message": "Failed" if status == "failure" else None,
        }
        assert client.post(RUNS, json=body).status_code == 201

    return post


def test_an_overdue_job_is_announced_once(registered_job, slack, at):
    assert at("09:04:59") == 0
    assert slack.messages == []
    assert at("09:05:00") == 0
    assert slack.messages == [
        (
            ":warning: *Overdue:* Synthetic import (`synthetic-import`) sent no report "
            "for the 2026-01-15 09:00:00 UTC slot by its deadline, 2026-01-15 09:05:00 UTC."
        )
    ]
    assert at("09:30:00") == 0
    assert at("10:02:00") == 0  # the 09:00 slot still represents the job
    assert len(slack.messages) == 1
    assert at("10:05:00") == 0  # a new missed slot is a new alert
    assert len(slack.messages) == 2
    assert "10:00:00 UTC slot" in slack.messages[1]


def test_a_failure_is_announced_once_with_its_summary(
    registered_job, slack, at, submit
):
    submit("09:00:00", "failure", "09:00:30", summary="Duplicate learner_id <b>&</b>")
    assert at("09:01:00") == 0
    assert at("09:02:00") == 0
    assert slack.messages == [
        (
            ":x: *Failed:* Synthetic import (`synthetic-import`), 2026-01-15 09:00:00 UTC "
            "slot: Duplicate learner_id &lt;b&gt;&amp;&lt;/b&gt;"
        )
    ]


def test_healthy_and_pending_jobs_send_nothing(registered_job, slack, at, submit):
    assert at("08:00:00") == 0  # before the first slot
    submit("09:00:00", "success", "09:00:30")
    assert at("09:30:00") == 0
    assert slack.messages == []


def test_a_late_failure_after_overdue_is_a_second_alert(
    registered_job, slack, at, submit
):
    assert at("09:06:00") == 0
    submit("09:00:00", "failure", "09:07:00")
    assert at("09:08:00") == 0
    assert [text.split("*")[1] for text in slack.messages] == ["Overdue:", "Failed:"]


def test_a_late_success_sends_nothing_more(registered_job, slack, at, submit):
    assert at("09:06:00") == 0
    submit("09:00:00", "success", "09:07:00")
    assert at("09:08:00") == 0
    assert len(slack.messages) == 1


@pytest.mark.parametrize(
    "reply", [500, 404, httpx.ConnectError("refused"), httpx.ReadTimeout("slow")]
)
def test_an_alert_slack_refuses_is_tried_again(
    registered_job, slack, at, capsys, reply
):
    slack.reply = reply
    assert at("09:05:00") == 1
    error = capsys.readouterr().err
    assert "could not send the alert for synthetic-import overdue" in error
    assert "secret-part" not in error
    slack.reply = 200
    assert at("09:06:00") == 0
    assert len(slack.messages) == 1
    assert at("09:07:00") == 0
    assert len(slack.messages) == 1


def test_one_failed_send_does_not_stop_the_others(db_path, slack, at, monkeypatch):
    for key in ("a-job", "b-job"):
        options = JOB | {"--job-key": key, "--name": key}
        assert jobs_cli(["register", *(f"{k}={v}" for k, v in options.items())]) == 0
    send = alerts.send

    def refuse_a(client, url, payload):
        if "a-job" in payload["text"]:
            raise alerts.SendError("HTTP 500")
        send(client, url, payload)

    monkeypatch.setattr(alerts, "send", refuse_a)
    assert at("09:05:00") == 1
    assert len(slack.messages) == 1
    assert "b-job" in slack.messages[0]


@pytest.mark.parametrize(
    "value",
    [
        "",
        "hooks.slack.com/services/secret-part",
        "http://hooks.slack.com/services/secret-part",
        "https://user:secret-part@hooks.slack.com/services/x",
        "ftp://hooks.slack.com/secret-part",
    ],
)
def test_a_bad_webhook_url_stops_before_checking(
    registered_job, slack, at, monkeypatch, capsys, value
):
    monkeypatch.setenv("MONITOR_SLACK_WEBHOOK_URL", value)
    assert at("09:05:00") == 2
    error = capsys.readouterr().err
    assert "MONITOR_SLACK_WEBHOOK_URL" in error
    assert "secret-part" not in error
    assert slack.messages == []


def test_plain_http_is_allowed_only_to_this_machine(
    registered_job, slack, at, monkeypatch
):
    monkeypatch.setenv("MONITOR_SLACK_WEBHOOK_URL", "http://127.0.0.1:8199/")
    assert at("09:05:00") == 0
    assert len(slack.messages) == 1


def test_a_database_without_the_alerts_table_is_explained(
    registered_job, slack, at, alembic_config, capsys
):
    command.downgrade(alembic_config, "0001")
    assert at("09:05:00") == 2
    assert "alembic upgrade head" in capsys.readouterr().err


def test_the_record_holds_the_slot_and_state(db_path, registered_job, slack, at):
    assert at("09:05:00") == 0
    rows = (
        sqlite3.connect(db_path)
        .execute("SELECT job_key, slot_us, state FROM alerts")
        .fetchall()
    )
    assert rows == [
        ("synthetic-import", parse_timestamp("2026-01-15T09:00:00Z"), "overdue")
    ]


def test_the_database_allows_only_alert_states(db_path, registered_job):
    connection = sqlite3.connect(db_path)
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "INSERT INTO alerts VALUES ('synthetic-import', 0, 'healthy', 0)"
        )


def test_the_local_receiver_prints_each_message(capsys):
    server = alerts.HTTPServer(("127.0.0.1", 0), alerts._Printer)
    thread = threading.Thread(target=server.handle_request)
    thread.start()
    request = urllib.request.Request(
        f"http://127.0.0.1:{server.server_port}/",
        data=json.dumps({"text": "hello"}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request) as response:
        assert response.status == 200
    thread.join()
    server.server_close()
    assert capsys.readouterr().out == "hello\n"
