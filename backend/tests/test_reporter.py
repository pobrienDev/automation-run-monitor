"""The reporter against a scripted monitor: no network and no real waiting."""

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from monitor import reporter
from monitor.api import create_app
from monitor.reporter import JobFailure, JobLog, JobResult, run_job
from monitor.synthetic_import import main
from monitor.timestamps import parse_timestamp

SLOT = parse_timestamp("2026-01-15T10:00:00Z")
TOKEN = "reporter-test-token"
LOOKUP = {
    "as_of": "2026-01-15T10:02:00Z",
    "job": {"anchor_at": "2026-01-15T09:00:00Z", "interval_seconds": 3600},
}


class Monitor:
    """Replies to requests in order. The last reply repeats."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.waits: list[int] = []
        self.client_options: dict[str, object] = {}
        self.replies: list[int | Exception | httpx.Response] = [201]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        reply = self.replies[0] if len(self.replies) == 1 else self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return httpx.Response(reply) if isinstance(reply, int) else reply

    @property
    def report(self) -> dict:
        return json.loads(self.requests[-1].content)


@pytest.fixture
def monitor(monkeypatch) -> Monitor:
    monitor = Monitor()
    monkeypatch.setenv("MONITOR_WRITE_TOKEN", TOKEN)
    monkeypatch.delenv("MONITOR_API_URL", raising=False)
    monkeypatch.setattr(reporter.time, "sleep", monitor.waits.append)
    monkeypatch.setattr(
        reporter, "now_us", lambda: parse_timestamp("2026-01-15T10:02:00Z")
    )
    client = httpx.Client

    def scripted_client(**options) -> httpx.Client:
        monitor.client_options = options
        return client(transport=httpx.MockTransport(monitor), **options)

    monkeypatch.setattr(reporter.httpx, "Client", scripted_client)
    return monitor


def succeed(log: JobLog) -> JobResult:
    log.write("Working")
    return JobResult("Done", 3)


def fail(log: JobLog) -> JobResult:
    raise JobFailure("Known problem")


def crash(log: JobLog) -> JobResult:
    raise KeyError("secret row value")


def cancel(log: JobLog) -> JobResult:
    async def cancelled() -> None:
        asyncio.current_task().cancel()
        await asyncio.sleep(0)

    asyncio.run(cancelled())


def run(work=succeed, scheduled_for=SLOT) -> int:
    return run_job(job_key="a-job", scheduled_for=scheduled_for, label="Work", work=work)


def test_success_report(monitor):
    assert run() == 0
    request = monitor.requests[0]
    assert str(request.url) == "http://127.0.0.1:8000/api/v1/runs"
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert request.headers["Content-Type"] == "application/json"
    report = monitor.report
    assert report.pop("run_id")
    assert report == {
        "job_key": "a-job",
        "scheduled_for": "2026-01-15T10:00:00Z",
        "started_at": "2026-01-15T10:02:00Z",
        "finished_at": "2026-01-15T10:02:00Z",
        "status": "success",
        "summary": "Done",
        "records_processed": 3,
        "error_message": None,
        "log_excerpt": "Working",
    }


def test_client_waits_ten_seconds_and_ignores_proxies(monitor):
    assert run() == 0
    assert set(monitor.requests[0].extensions["timeout"].values()) == {10}
    # A proxy from the environment would see the write token.
    assert monitor.client_options["trust_env"] is False


def test_expected_failure_report(monitor):
    assert run(fail) == 1
    report = monitor.report
    assert report["status"] == "failure"
    assert report["summary"] == "Work failed: Known problem"
    assert report["error_message"] == "Known problem"
    assert report["records_processed"] is None


def test_unexpected_failure_keeps_details_local(monitor, capsys):
    assert run(crash) == 1
    report = monitor.report
    assert report["summary"] == "Work failed unexpectedly"
    assert report["error_message"] == "Unexpected KeyError"
    assert "secret row value" not in json.dumps(report)
    assert "Traceback" not in json.dumps(report)
    assert "secret row value" in capsys.readouterr().err


def test_finish_time_never_precedes_the_start(monitor, monkeypatch):
    clock = ["2026-01-15T10:02:00Z"]
    monkeypatch.setattr(reporter, "now_us", lambda: parse_timestamp(clock[0]))

    def set_clock_back(log: JobLog) -> JobResult:
        clock[0] = "2026-01-15T10:01:00Z"
        return JobResult("Done")

    assert run(set_clock_back) == 0
    assert monitor.report["finished_at"] == "2026-01-15T10:02:00Z"


def test_replayed_report_counts_as_delivered(monitor):
    monitor.replies = [200]
    assert run() == 0


@pytest.mark.parametrize(
    "problem",
    [
        httpx.ConnectError("refused"),
        httpx.ReadTimeout("slow"),
        httpx.RemoteProtocolError("dropped"),
        502,
        503,
        504,
    ],
)
def test_uncertain_delivery_is_retried_with_the_same_bytes(monitor, problem):
    monitor.replies = [problem, problem, 200]
    assert run() == 0
    assert monitor.waits == [1, 2]
    assert len(monitor.requests) == 3
    assert len({request.content for request in monitor.requests}) == 1


@pytest.mark.parametrize("work", [succeed, fail])
@pytest.mark.parametrize("problem", [503, httpx.ConnectTimeout("slow")])
def test_exhausted_retries(monitor, capsys, problem, work):
    monitor.replies = [problem]
    assert run(work) == 2
    assert len(monitor.requests) == 3
    assert monitor.waits == [1, 2]
    output = capsys.readouterr()
    assert "after 3 attempts" in output.err
    assert "Not confirmed by the monitor: run" in output.out
    assert monitor.report["summary"] in output.out


@pytest.mark.parametrize("status", [202, 204, 302, 400, 401, 404, 409, 422, 500])
def test_refusals_are_not_retried(monitor, capsys, status):
    monitor.replies = [status]
    assert run() == 2
    assert len(monitor.requests) == 1
    assert monitor.waits == []
    output = capsys.readouterr()
    assert f"HTTP {status}" in output.err
    assert "Not confirmed by the monitor: run" in output.out
    assert TOKEN not in output.err + output.out


def test_long_text_is_cut_to_the_api_limits(monitor):
    def work(log: JobLog) -> JobResult:
        for number in range(1000):
            log.write(f"Step {number}")
        raise JobFailure("x" * 1000)

    assert run(work) == 1
    report = monitor.report
    assert len(report["summary"]) == 240
    assert len(report["error_message"]) == 500
    # The tail is kept, starting at a whole line.
    assert 3900 < len(report["log_excerpt"]) <= 4000
    assert report["log_excerpt"].startswith("Step ")
    assert report["log_excerpt"].endswith("x")


@pytest.mark.parametrize("ending", ["\n", "\n \n"])
def test_oversized_text_ending_in_a_newline_is_kept(ending):
    log = JobLog()
    log.write("x" * 5000 + ending)
    assert "x" * 3000 in log.excerpt
    log.write("last")
    assert log.excerpt.endswith("last")


def test_one_oversized_log_line_keeps_its_end():
    log = JobLog()
    log.write("start" + "x" * 5000 + "end")
    assert len(log.excerpt) <= 4000
    assert log.excerpt.endswith("xend")
    assert JobLog().excerpt is None


def lookup(**changes) -> httpx.Response:
    return httpx.Response(200, json=LOOKUP | changes)


@pytest.mark.parametrize(
    ("as_of", "slot"),
    [
        # Inside the grace period, the slot that has begun is still the one to run.
        ("2026-01-15T10:00:00Z", "2026-01-15T10:00:00Z"),
        ("2026-01-15T09:59:59.999999Z", "2026-01-15T09:00:00Z"),
        # A slot beginning at this very moment is not ahead of this machine.
        ("2026-01-15T10:02:00Z", "2026-01-15T10:02:00Z"),
    ],
)
def test_current_slot_uses_the_server_clock(monitor, as_of, slot):
    job = LOOKUP["job"]
    if slot == as_of == "2026-01-15T10:02:00Z":
        job = job | {"anchor_at": slot}
    monitor.replies = [lookup(as_of=as_of, job=job), 503, 201]
    assert run(scheduled_for="current") == 0
    methods = [(request.method, request.url.path) for request in monitor.requests]
    assert methods == [
        ("GET", "/api/v1/jobs/a-job"),
        ("POST", "/api/v1/runs"),
        ("POST", "/api/v1/runs"),
    ]
    assert [json.loads(r.content)["scheduled_for"] for r in monitor.requests[1:]] == [
        slot,
        slot,
    ]


def test_slot_stays_fixed_when_the_next_interval_begins(monitor, monkeypatch):
    clock = ["2026-01-15T10:59:59Z"]
    monkeypatch.setattr(reporter, "now_us", lambda: parse_timestamp(clock[0]))

    def slow(log: JobLog) -> JobResult:
        clock[0] = "2026-01-15T11:00:30Z"
        return JobResult("Done")

    monitor.replies = [lookup(as_of="2026-01-15T10:59:59Z"), 201]
    assert run(slow, "current") == 0
    assert monitor.report["scheduled_for"] == "2026-01-15T10:00:00Z"
    assert monitor.report["finished_at"] == "2026-01-15T11:00:30Z"


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        (httpx.ConnectError("refused"), "is the API running"),
        (httpx.ReadTimeout("slow"), "is the API running"),
        (404, "not registered"),
        (503, "HTTP 503"),
        (httpx.Response(200, text="<html>"), "unexpected response"),
        (httpx.Response(200, json={"as_of": "2026-01-15T10:02:00Z"}), "unexpected response"),
        (lookup(as_of="2026-01-15T10:02:00"), "unexpected response"),
        (lookup(job=LOOKUP["job"] | {"interval_seconds": 0}), "unexpected response"),
        (lookup(as_of="2026-01-15T08:59:59Z"), "has not reached its first slot"),
        (lookup(as_of="2026-01-15T11:00:00Z"), "clock is behind"),
    ],
)
def test_failed_lookup_stops_before_the_work(monitor, capsys, reply, message):
    monitor.replies = [reply]
    assert run(lambda log: pytest.fail("the job ran"), "current") == 2
    assert len(monitor.requests) == 1
    assert monitor.waits == []
    assert message in capsys.readouterr().err


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("MONITOR_WRITE_TOKEN", ""),
        ("MONITOR_WRITE_TOKEN", "hidden-t\xf6ken"),
        ("MONITOR_API_URL", "hidden.example"),
        ("MONITOR_API_URL", "ftp://hidden.example"),
        ("MONITOR_API_URL", "http://"),
        ("MONITOR_API_URL", "http://hidden:notaport"),
        ("MONITOR_API_URL", "http://hidden:0"),
        ("MONITOR_API_URL", "http://hidden:65536"),
        ("MONITOR_API_URL", "http://hidden..example"),
        ("MONITOR_API_URL", f"http://{'hidden' * 11}.example"),
        # These would replace the token, or change every path.
        ("MONITOR_API_URL", "http://hidden:hidden@127.0.0.1"),
        ("MONITOR_API_URL", "http://127.0.0.1/?hidden=1"),
        ("MONITOR_API_URL", "http://127.0.0.1/#hidden"),
        ("MONITOR_API_URL", "http://127.0.0.1/hidden\udcff"),
    ],
)
def test_bad_configuration_stops_before_the_work(monitor, monkeypatch, capsys, name, value):
    monkeypatch.setenv(name, value)
    assert run(lambda log: pytest.fail("the job ran")) == 2
    error = capsys.readouterr().err
    assert name in error
    assert "hidden" not in error
    assert monitor.requests == []


def test_custom_api_url(monitor, monkeypatch):
    monkeypatch.setenv("MONITOR_API_URL", "http://localhost:9000/monitor/")
    assert run() == 0
    assert str(monitor.requests[0].url) == "http://localhost:9000/monitor/api/v1/runs"


CLI = {"--job-key": "a-job", "--scheduled-for": "current", "--csv": "unused.csv"}


@pytest.mark.parametrize(
    "changes",
    [
        {"--job-key": "../runs"},
        {"--job-key": None},
        {"--scheduled-for": "2026-01-15T10:00:00"},
        {"--scheduled-for": "now"},
        {"--scheduled-for": None},
        {"--csv": None},
    ],
)
def test_invalid_options_exit_2(monitor, changes):
    options = {k: v for k, v in (CLI | changes).items() if v is not None}
    with pytest.raises(SystemExit) as exit_info:
        main([part for option in options.items() for part in option])
    assert exit_info.value.code == 2
    assert monitor.requests == []


def test_explicit_slot_is_normalized_and_skips_the_lookup(monitor, tmp_path):
    options = CLI | {
        "--scheduled-for": "2026-01-15T04:00:00-05:00",
        "--csv": str(tmp_path / "absent.csv"),
    }
    # A missing input is a failed job, not an invalid command.
    assert main([part for option in options.items() for part in option]) == 1
    assert [request.method for request in monitor.requests] == ["POST"]
    assert monitor.report["scheduled_for"] == "2026-01-15T09:00:00Z"
    assert str(tmp_path) not in json.dumps(monitor.report)


def test_a_slot_that_has_not_begun_stops_before_the_work(monitor, capsys):
    now = reporter.now_us()
    assert run(lambda log: pytest.fail("the job ran"), now + 1) == 2
    assert "has not begun" in capsys.readouterr().err
    assert monitor.requests == []
    assert run(scheduled_for=now) == 0


@pytest.fixture
def accepts(db_path, registered_job):
    """Whether the real API would accept a report's contents."""
    now = parse_timestamp("2026-01-15T10:02:00Z")
    app = create_app(db_path=db_path, write_token=TOKEN, clock=lambda: now)
    client = TestClient(app)

    def check(report: dict) -> bool:
        response = client.post(
            "/api/v1/runs",
            json=report | {"job_key": registered_job},
            headers={"Authorization": f"Bearer {TOKEN}"},
        )
        return response.status_code == 201

    return check


@pytest.mark.parametrize("message", ["", "  ", " " * 600 + "late", "bad name \udcff"])
def test_any_failure_message_can_be_reported(monitor, accepts, message):
    def work(log: JobLog) -> JobResult:
        raise JobFailure(message)

    assert run(work) == 1
    assert monitor.report["error_message"].strip()
    assert accepts(monitor.report)


@pytest.mark.parametrize("summary", ["", "  ", " " * 300 + "late", "bad name \udcff", "x" * 300])
def test_any_success_summary_can_be_reported(monitor, accepts, summary):
    def work(log: JobLog) -> JobResult:
        log.write(summary)
        return JobResult(summary)

    assert run(work) == 0
    assert monitor.report["status"] == "success"
    assert accepts(monitor.report)


@pytest.mark.parametrize(
    "work",
    [
        lambda log: None,
        lambda log: "Done",
        lambda log: JobResult(None),
        lambda log: JobResult("Done", -1),
        lambda log: JobResult("Done", 1.0),
        lambda log: JobResult("Done", 2**31),
        lambda log: JobResult("Done", {1}),
        lambda log: sys.exit(0),
        lambda log: sys.exit(1),
        cancel,
    ],
)
def test_a_job_that_breaks_the_contract_is_reported_as_failed(monitor, accepts, work):
    assert run(work) == 1
    assert monitor.report["summary"] == "Work failed unexpectedly"
    assert accepts(monitor.report)


def test_interrupting_the_job_stops_it_without_a_report(monitor):
    def interrupt(log: JobLog) -> JobResult:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run(interrupt)
    assert monitor.requests == []


def test_interrupted_delivery_leaves_the_outcome_in_the_local_log(monitor, monkeypatch, capsys):
    def interrupt(seconds: int) -> None:
        raise KeyboardInterrupt

    monitor.replies = [503]
    monkeypatch.setattr(reporter.time, "sleep", interrupt)
    with pytest.raises(KeyboardInterrupt):
        run()
    assert "Not confirmed by the monitor: run" in capsys.readouterr().out


def test_delivery_does_not_wait_for_the_response_body(monitor):
    class Endless(httpx.SyncByteStream):
        def __iter__(self):
            pytest.fail("the body was read")

    monitor.replies = [httpx.Response(201, stream=Endless())]
    assert run() == 0


# Run in a process of its own, because the failures happen at exit too.
SCRIPT = r"""
import sys
import httpx
from monitor import reporter

sent = []
replies = [503, 201]
transport = httpx.MockTransport(
    lambda request: (sent.append(request.content), httpx.Response(replies.pop(0)))[1]
)
reporter.open_client = lambda: httpx.Client(transport=transport, base_url="http://test")
reporter.time.sleep = lambda seconds: None

def work(log):
    log.write("Checked \u2713")
    return reporter.JobResult("Done")

code = reporter.run_job(job_key="a-job", scheduled_for=0, label="Work", work=work)
assert len(sent) == 2 and b'"success"' in sent[1] and rb"Checked \u2713" in sent[1]
sys.exit(code)
"""


@pytest.mark.parametrize("broken", ["stdout", "stderr"])
def test_a_broken_output_pipe_does_not_lose_the_report(broken):
    reader, writer = os.pipe()
    os.close(reader)
    streams = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE} | {broken: writer}
    try:
        result = subprocess.run(
            [sys.executable, "-c", SCRIPT],
            check=False,
            cwd=Path(__file__).parents[1],
            **streams,
        )
    finally:
        os.close(writer)
    assert result.returncode == 0, result.stderr


def test_output_encoding_does_not_change_the_outcome():
    result = subprocess.run(
        [sys.executable, "-c", SCRIPT],
        check=False,
        cwd=Path(__file__).parents[1],
        env=os.environ | {"PYTHONIOENCODING": "ascii"},
        capture_output=True,
    )
    assert result.returncode == 0, result.stderr
    assert rb"Checked \u2713" in result.stdout
