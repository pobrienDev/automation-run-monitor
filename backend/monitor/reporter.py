"""Runs one scheduled job and reports its outcome to the monitor.

A job is a function that writes to a JobLog and returns a JobResult, or raises
JobFailure with a message that is safe to show on the dashboard. Anything else
it does is reported as an unexpected failure.
"""

import contextlib
import json
import os
import sys
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Literal, TextIO
from uuid import uuid4

import httpx
from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from monitor.config import ConfigError, api_url, write_token
from monitor.schemas import RecordCount, TimestampIn
from monitor.status import slot_at_or_before
from monitor.timestamps import MICROS_PER_SECOND, format_timestamp, now_us

# The read timeout leaves room for the API's own five-second wait on SQLite.
TIMEOUT_SECONDS = 10
RETRY_WAITS_SECONDS = (1, 2)
RETRYABLE_STATUSES = (502, 503, 504)
REJECTION_HINTS = {
    401: "check that MONITOR_WRITE_TOKEN matches the API's",
    404: "the job is not registered",
    409: "this slot already has a report from another run",
    422: "its slot, times, or contents were not accepted",
}

# The API's limits.
MAX_SUMMARY = 240
MAX_ERROR = 500
MAX_LOG = 4000

EXIT_SUCCESS, EXIT_JOB_FAILED, EXIT_NOT_REPORTED = 0, 1, 2


class JobFailure(Exception):
    """An expected failure. The message is sent to the monitor."""


class ReporterError(Exception):
    """The run could not start, or the monitor did not confirm its report."""


@dataclass(frozen=True)
class JobResult:
    summary: str
    records_processed: int | None = None

    def __post_init__(self) -> None:
        # Fail inside the job, where a mistake can still be reported.
        if not isinstance(self.summary, str):
            raise TypeError("summary must be text")
        TypeAdapter(RecordCount | None).validate_python(self.records_processed)


def _say(text: str, stream: TextIO | None) -> None:
    """Print for whoever is watching. Losing output must not lose the report."""
    try:
        print(text, file=stream, flush=True)
    except UnicodeEncodeError:
        _say(text.encode("ascii", "backslashreplace").decode(), stream)
    except (OSError, ValueError):
        # Text left in the buffer would fail again at exit and change the exit
        # code, so send it nowhere.
        with contextlib.suppress(OSError, ValueError):
            nowhere = os.open(os.devnull, os.O_WRONLY)
            os.dup2(nowhere, stream.fileno())
            os.close(nowhere)


def _encodable(text: str) -> str:
    """Replace halves of characters, which undecodable file names contain."""
    return text.encode("utf-8", "replace").decode()


def _fit(text: str, limit: int, fallback: str) -> str:
    """Trim as the API does, so that no text is refused as blank or too long."""
    return _encodable(text).strip()[:limit] or fallback


class JobLog:
    """Prints each line and keeps the tail to send with the report.

    Lines must not contain row values, file paths, or credentials.
    """

    def __init__(self) -> None:
        self._text = ""

    def write(self, line: str) -> None:
        _say(line, sys.stdout)
        self._text += _encodable(line).rstrip() + "\n"
        if len(self._text) > MAX_LOG:
            tail = self._text[-MAX_LOG:]
            # Drop the line that was cut, unless it is the only one.
            whole_lines = tail.partition("\n")[2]
            self._text = whole_lines if whole_lines.strip() else tail

    @property
    def excerpt(self) -> str | None:
        return self._text.rstrip("\n") or None


class _Schedule(BaseModel):
    anchor_at: TimestampIn
    interval_seconds: Annotated[int, Field(strict=True, gt=0)]


class _JobLookup(BaseModel):
    as_of: TimestampIn
    job: _Schedule


def open_client() -> httpx.Client:
    return httpx.Client(
        base_url=api_url(),
        headers={"Authorization": f"Bearer {write_token()}"},
        timeout=TIMEOUT_SECONDS,
        # Never route the token for a local API through a proxy from the
        # environment.
        trust_env=False,
    )


def current_slot(client: httpx.Client, job_key: str) -> int:
    """The latest slot that has begun, by the server's clock."""
    try:
        response = client.get(f"/api/v1/jobs/{job_key}")
    except httpx.RequestError as error:
        raise ReporterError(
            f"could not reach the monitor to look up the current slot "
            f"({type(error).__name__}); is the API running?"
        ) from None
    if response.status_code == 404:
        raise ReporterError(f"job {job_key} is not registered")
    if response.status_code != 200:
        raise ReporterError(
            f"could not look up the current slot: HTTP {response.status_code}"
        )
    try:
        lookup = _JobLookup.model_validate_json(response.content)
    except ValidationError:
        raise ReporterError(
            "could not look up the current slot: unexpected response; "
            "check MONITOR_API_URL"
        ) from None
    slot = slot_at_or_before(
        lookup.job.anchor_at,
        lookup.job.interval_seconds * MICROS_PER_SECOND,
        lookup.as_of,
    )
    if slot is None:
        raise ReporterError(f"job {job_key} has not reached its first slot")
    if now_us() < slot:
        raise ReporterError(
            "this machine's clock is behind the start of the current slot; correct it"
        )
    return slot


def deliver(client: httpx.Client, body: bytes) -> None:
    """Post a report, sending the same bytes again if the outcome is unknown."""
    for wait in (*RETRY_WAITS_SECONDS, None):
        try:
            # The status says everything, so do not wait for the body.
            with client.stream(
                "POST",
                "/api/v1/runs",
                content=body,
                headers={"Content-Type": "application/json"},
            ) as response:
                status = response.status_code
        except httpx.RequestError as error:
            problem = type(error).__name__
        else:
            if status in (200, 201):
                return
            problem = f"HTTP {status}"
            if status not in RETRYABLE_STATUSES:
                hint = REJECTION_HINTS.get(status, "unexpected response")
                raise ReporterError(f"the monitor refused the report: {problem}, {hint}")
        if wait is not None:
            _say(f"Delivery failed ({problem}); retrying in {wait}s", sys.stderr)
            time.sleep(wait)
    attempts = len(RETRY_WAITS_SECONDS) + 1
    raise ReporterError(
        f"could not deliver the report after {attempts} attempts ({problem})"
    )


def run_job(
    *,
    job_key: str,
    scheduled_for: int | Literal["current"],
    label: str,
    work: Callable[[JobLog], JobResult],
) -> int:
    """Run work once for one slot, report it, and return the exit code."""
    try:
        with open_client() as client:
            # Fixed before work starts, so a slow job still reports its own slot.
            if scheduled_for == "current":
                slot = current_slot(client, job_key)
            elif now_us() < scheduled_for:
                # The API would refuse a run that started before its slot.
                raise ReporterError("that slot has not begun, by this machine's clock")
            else:
                slot = scheduled_for
            report = _execute(job_key, slot, label, work)
            outcome = (
                f"run {report['run_id']} for slot {report['scheduled_for']}: "
                f"{report['status']}, {report['summary']}"
            )
            try:
                deliver(client, json.dumps(report).encode())
            except BaseException:
                # This includes Ctrl-C. A lost reply can hide a stored report.
                _say(f"Not confirmed by the monitor: {outcome}", sys.stdout)
                raise
    except (ConfigError, ReporterError) as error:
        _say(f"error: {error}", sys.stderr)
        return EXIT_NOT_REPORTED
    _say(f"Reported {outcome}", sys.stdout)
    return EXIT_SUCCESS if report["status"] == "success" else EXIT_JOB_FAILED


def _execute(
    job_key: str, slot: int, label: str, work: Callable[[JobLog], JobResult]
) -> dict[str, object]:
    log = JobLog()
    run_id = str(uuid4())
    records_processed = error_message = None
    started_at = now_us()
    try:
        result = work(log)
        if not isinstance(result, JobResult):
            raise TypeError("a job must return a JobResult")
    except JobFailure as error:
        error_message = _fit(str(error), MAX_ERROR, "No reason given")
        summary = f"{label} failed: {error_message}"
        log.write(summary)
    except KeyboardInterrupt:
        raise
    except BaseException as error:
        # Not only Exception: sys.exit and a cancelled async job end up here too.
        # The traceback can hold row values and paths, so it stays local.
        _say(traceback.format_exc(), sys.stderr)
        error_message = f"Unexpected {type(error).__name__}"
        summary = f"{label} failed unexpectedly"
        log.write(summary)
    else:
        summary = result.summary
        records_processed = result.records_processed
    # The clock can be set back while a job runs.
    finished_at = max(started_at, now_us())
    return {
        "run_id": run_id,
        "job_key": job_key,
        "scheduled_for": format_timestamp(slot),
        "started_at": format_timestamp(started_at),
        "finished_at": format_timestamp(finished_at),
        "status": "success" if error_message is None else "failure",
        "summary": _fit(summary, MAX_SUMMARY, f"{label} succeeded"),
        "records_processed": records_processed,
        "error_message": error_message,
        "log_excerpt": log.excerpt,
    }
