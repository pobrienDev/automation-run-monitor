"""Demo data CLI: python -m monitor.demo seed [--now TIMESTAMP]"""

import argparse
import sys
from dataclasses import dataclass

from sqlalchemy import select

from monitor.db import DatabaseError, command_session, database_path
from monitor.models import Job
from monitor.schemas import JobDefinition, RunReport
from monitor.status import State
from monitor.timestamps import (
    MAX_US,
    MICROS_PER_SECOND,
    format_timestamp,
    now_us,
    parse_timestamp,
)

INTERVAL_SECONDS = 86_400
GRACE_SECONDS = 300
DAY_US = INTERVAL_SECONDS * MICROS_PER_SECOND
# The evaluated slot began long enough ago that its deadline has passed.
SLOT_AGE_US = 15 * 60 * MICROS_PER_SECOND


@dataclass(frozen=True)
class DemoRun:
    run_id: str
    slot_us: int
    summary: str
    log_excerpt: str
    records_processed: int | None = None
    error_message: str | None = None


@dataclass(frozen=True)
class DemoJob:
    job_key: str
    name: str
    description: str
    anchor_us: int
    expected_state: State
    run: DemoRun | None = None


def demo_jobs(now: int) -> list[DemoJob]:
    """Four jobs that show one state each at now, which must be a whole second."""
    slot = now - SLOT_AGE_US
    return [
        DemoJob(
            job_key="synthetic-import",
            name="Synthetic import",
            description="Imports a synthetic enrollment CSV",
            anchor_us=slot,
            expected_state="healthy",
            run=DemoRun(
                run_id="5eed0000-0000-4000-8000-000000000001",
                slot_us=slot,
                summary="Accepted 2 synthetic enrollment rows",
                log_excerpt="Loaded CSV source\nAccepted 2 rows",
                records_processed=2,
            ),
        ),
        DemoJob(
            job_key="synthetic-validation",
            name="Synthetic validation",
            description="Validates a synthetic enrollment CSV",
            anchor_us=slot,
            expected_state="failed",
            run=DemoRun(
                run_id="5eed0000-0000-4000-8000-000000000002",
                slot_us=slot,
                summary="Validation failed: Duplicate learner_id on CSV line 3",
                log_excerpt=(
                    "Loaded CSV source\n"
                    "Validation failed: Duplicate learner_id on CSV line 3"
                ),
                error_message="Duplicate learner_id on CSV line 3",
            ),
        ),
        DemoJob(
            job_key="synthetic-reconcile",
            name="Synthetic reconcile",
            description="Reconciles synthetic enrollment records",
            anchor_us=slot - DAY_US,
            expected_state="overdue",
            run=DemoRun(
                run_id="5eed0000-0000-4000-8000-000000000003",
                slot_us=slot - DAY_US,
                summary="Reconciled 2 synthetic enrollment rows",
                log_excerpt="Loaded CSV source\nReconciled 2 rows",
                records_processed=2,
            ),
        ),
        DemoJob(
            job_key="synthetic-upcoming",
            name="Synthetic upcoming",
            description="Starts tomorrow",
            anchor_us=now + DAY_US,
            expected_state="pending",
        ),
    ]


def _after(slot_us: int, seconds: int) -> int:
    return slot_us + seconds * MICROS_PER_SECOND


def seed(jobs: list[DemoJob], db_path: str) -> None:
    """Store every job and run, or nothing. Requires a database with no jobs."""
    with command_session(db_path) as session:
        # Take the write lock before looking, so two seeds cannot both proceed.
        session.connection().exec_driver_sql("BEGIN IMMEDIATE")
        if session.scalar(select(Job.job_key).limit(1)) is not None:
            raise DatabaseError(
                f"{db_path} already contains jobs; set MONITOR_DB_PATH to a new file "
                "and run: alembic upgrade head"
            )
        for job in jobs:
            # The same validation as registration and the API.
            definition = JobDefinition(
                job_key=job.job_key,
                name=job.name,
                description=job.description,
                anchor_at=format_timestamp(job.anchor_us),
                interval_seconds=INTERVAL_SECONDS,
                grace_seconds=GRACE_SECONDS,
            )
            session.add(definition.to_row())
            # Insert the job before the run that refers to it.
            session.flush()
            if run := job.run:
                report = RunReport(
                    run_id=run.run_id,
                    job_key=job.job_key,
                    scheduled_for=format_timestamp(run.slot_us),
                    started_at=format_timestamp(_after(run.slot_us, 1)),
                    finished_at=format_timestamp(_after(run.slot_us, 4)),
                    status="failure" if run.error_message else "success",
                    summary=run.summary,
                    records_processed=run.records_processed,
                    error_message=run.error_message,
                    log_excerpt=run.log_excerpt,
                )
                session.add(report.to_row(received_at_us=_after(run.slot_us, 5)))
        session.commit()


def _seed_time(value: str) -> int:
    try:
        now = parse_timestamp(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from None
    # Leave room for yesterday's slot and for tomorrow's job to have a next one.
    if not DAY_US + SLOT_AGE_US <= now <= MAX_US - 2 * DAY_US:
        raise argparse.ArgumentTypeError("is too close to the supported date limits")
    return now


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m monitor.demo")
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser(
        "seed", help="fill an empty, migrated database with four example jobs"
    )
    command.add_argument(
        "--now",
        type=_seed_time,
        help="ISO 8601 time to seed for, instead of the clock",
    )
    options = parser.parse_args(argv)

    now = options.now if options.now is not None else now_us()
    now -= now % MICROS_PER_SECOND
    jobs = demo_jobs(now)
    try:
        seed(jobs, database_path())
    except DatabaseError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    print(f"Seeded {len(jobs)} jobs at {format_timestamp(now)}")
    for job in jobs:
        anchor = format_timestamp(job.anchor_us)
        print(f"  {job.job_key:<22}{job.expected_state:<10}anchor {anchor}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
