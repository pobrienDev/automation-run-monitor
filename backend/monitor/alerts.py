"""Slack alerts for jobs that become overdue or fail.

    python -m monitor.alerts check    send any new alerts, then exit
    python -m monitor.alerts listen   print alerts sent to this machine

Run check every minute from a scheduler. It works out each job's state the way
the dashboard does, and announces each overdue or failed slot once. An alert is
recorded only after Slack accepts it, so a failed send is tried again on the
next check. That can repeat a message that Slack did receive, which is better
than dropping it. Only the slot that represents a job now is considered, so
slots missed while no check was running are not announced later.
"""

import argparse
import fcntl
import json
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx
from sqlalchemy import inspect, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from monitor.api import evaluate_job
from monitor.config import ConfigError, slack_webhook_url
from monitor.db import DatabaseError, command_session, database_path
from monitor.models import Alert, Job, Run
from monitor.timestamps import format_timestamp, now_us

TIMEOUT_SECONDS = 10
EXIT_OK, EXIT_NOT_DONE, EXIT_CANNOT_CHECK = 0, 1, 2
LISTEN_PORT = 8199
MAX_BODY = 64 * 1024


@dataclass(frozen=True)
class Problem:
    job_key: str
    name: str
    state: str
    slot_us: int
    deadline_us: int
    summary: str | None


class SendError(Exception):
    """Slack did not accept a message. Messages never repeat the URL."""


def new_problems(session: Session, as_of_us: int) -> Iterator[Problem]:
    """Overdue and failed slots that have not been announced yet."""
    for job in session.scalars(select(Job).order_by(Job.job_key)):
        evaluation = evaluate_job(session, job, as_of_us)
        if evaluation.state not in ("overdue", "failed"):
            continue
        key = (job.job_key, evaluation.slot_us, evaluation.state)
        if session.get(Alert, key) is not None:
            continue
        run = evaluation.run_id and session.get(Run, evaluation.run_id)
        yield Problem(
            job_key=job.job_key,
            name=job.name,
            state=evaluation.state,
            slot_us=evaluation.slot_us,
            deadline_us=evaluation.deadline_us,
            summary=run.summary if run else None,
        )


def _time(us: int) -> str:
    return (
        format_timestamp(us).replace("T", " ").split(".")[0].removesuffix("Z") + " UTC"
    )


def _escape(text: str) -> str:
    # Slack reads these three characters as markup.
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def message(problem: Problem) -> dict[str, str]:
    """A Slack message. Slack shows text, and its markup, as written here."""
    job = f"{_escape(problem.name)} (`{_escape(problem.job_key)}`)"
    slot = _time(problem.slot_us)
    if problem.state == "overdue":
        text = (
            f":warning: *Overdue:* {job} sent no report for the {slot} slot "
            f"by its deadline, {_time(problem.deadline_us)}."
        )
    else:
        text = f":x: *Failed:* {job}, {slot} slot: {_escape(problem.summary or '')}"
    return {"text": text}


def send(client: httpx.Client, url: httpx.URL, payload: dict[str, str]) -> None:
    try:
        response = client.post(url, json=payload)
    except httpx.HTTPError as error:
        # httpx puts the URL in its messages, so name only the kind of error.
        raise SendError(type(error).__name__) from None
    if response.status_code != 200:
        raise SendError(f"HTTP {response.status_code}")


@contextmanager
def _only_check(db_path: str) -> Iterator[bool]:
    """Whether this is the only check running. A slow one can outlast a minute."""
    with open(f"{db_path}-alerts-lock", "w") as lock:
        try:
            # Released when the file closes, even if the process is killed.
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True


def check(db_path: str, client: httpx.Client, url: httpx.URL) -> int:
    """Send every new alert, and return the exit code."""
    not_done = 0
    with command_session(db_path) as session, _only_check(db_path) as alone:
        if not alone:
            print("Another check is still running, so this one did nothing.")
            return EXIT_OK
        if not inspect(session.connection()).has_table(Alert.__tablename__):
            raise DatabaseError(
                f"{db_path} has no alerts table; run: alembic upgrade head"
            )
        as_of_us = now_us()
        for problem in list(new_problems(session, as_of_us)):
            label = f"{problem.job_key} {problem.state} for {_time(problem.slot_us)}"
            try:
                send(client, url, message(problem))
            except SendError as error:
                print(
                    f"error: could not send the alert for {label}: {error}",
                    file=sys.stderr,
                )
                not_done += 1
                continue
            session.add(
                Alert(
                    job_key=problem.job_key,
                    slot_us=problem.slot_us,
                    state=problem.state,
                    sent_at_us=now_us(),
                )
            )
            try:
                # One at a time, so an alert already sent stays recorded.
                session.commit()
            except SQLAlchemyError:
                session.rollback()
                print(
                    f"error: sent the alert for {label}, but it could not be recorded, "
                    "so it may be sent again",
                    file=sys.stderr,
                )
                not_done += 1
                continue
            print(f"Sent alert: {label}")
    return EXIT_NOT_DONE if not_done else EXIT_OK


class _Printer(BaseHTTPRequestHandler):
    # A sender that stops partway must not block the next one for long.
    timeout = 5

    def do_POST(self) -> None:
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 <= length <= MAX_BODY:
                raise ValueError("unusable length")
            text = json.loads(self.rfile.read(length))["text"]
            if not isinstance(text, str):
                raise TypeError("text must be a string")
        except (ValueError, KeyError, TypeError):
            self.send_response(400)
            self.end_headers()
            return
        # Job names and summaries could hold codes that control the terminal.
        shown = "".join(c if c.isprintable() or c == "\n" else "\ufffd" for c in text)
        print(shown, flush=True)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, format: str, *args: object) -> None:
        pass


def listen(port: int = LISTEN_PORT) -> None:
    """Stand in for Slack on this machine, printing each message received."""
    server = HTTPServer(("127.0.0.1", port), _Printer)
    print(f"Listening on http://127.0.0.1:{port}/ (Ctrl-C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m monitor.alerts")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="send any new alerts, then exit")
    listener = commands.add_parser("listen", help="print alerts sent to this machine")
    listener.add_argument("--port", type=int, default=LISTEN_PORT)
    options = parser.parse_args(argv)
    if options.command == "listen":
        listen(options.port)
        return EXIT_OK
    try:
        url = slack_webhook_url()
        # A proxy would take messages meant for this machine somewhere else.
        proxies = url.scheme == "https"
        with httpx.Client(timeout=TIMEOUT_SECONDS, trust_env=proxies) as client:
            return check(database_path(), client, url)
    except (ConfigError, DatabaseError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_CANNOT_CHECK


if __name__ == "__main__":
    sys.exit(main())
