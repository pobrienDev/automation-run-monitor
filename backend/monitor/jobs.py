"""Job registration CLI: python -m monitor.jobs register ..."""

import argparse
import os
import sys

from alembic.runtime.migration import MigrationContext
from pydantic import ValidationError
from sqlalchemy import Engine, inspect
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from monitor.db import create_db_engine, database_path
from monitor.models import Job
from monitor.schemas import JobDefinition
from monitor.timestamps import format_timestamp


class RegistrationError(Exception):
    """A problem the person running the command can fix."""


def _require_migration(engine: Engine, db_path: str) -> None:
    with engine.connect() as connection:
        has_jobs = inspect(connection).has_table(Job.__tablename__)
        revisions = MigrationContext.configure(connection).get_current_heads()
    if not has_jobs:
        raise RegistrationError(
            f"{db_path} has not been migrated; run: alembic upgrade head"
        )
    # Alembic records one revision, and only once an upgrade has finished.
    # Upgrading again cannot repair a database without it.
    if len(revisions) != 1:
        raise RegistrationError(
            f"{db_path} has an incomplete or unrecognized migration; restore it or "
            "set MONITOR_DB_PATH to a new file, then run: alembic upgrade head"
        )


def register(definition: JobDefinition, db_path: str) -> None:
    # Connecting would create a missing file, so check for it first.
    if not os.path.exists(db_path):
        raise RegistrationError(
            f"no database at {db_path}; run: alembic upgrade head"
        )
    engine = create_db_engine(db_path)
    try:
        _require_migration(engine, db_path)
        with Session(engine) as session:
            session.add(definition.to_row())
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                if session.get(Job, definition.job_key) is None:
                    raise
                raise RegistrationError(
                    f"job key {definition.job_key!r} is already registered; "
                    "use a new key for a different schedule"
                ) from None
    except SQLAlchemyError as error:
        reason = getattr(error, "orig", None) or type(error).__name__
        raise RegistrationError(f"could not use {db_path}: {reason}") from None
    finally:
        engine.dispose()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m monitor.jobs")
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("register", help="add one job definition")
    command.add_argument("--job-key", required=True)
    command.add_argument("--name", required=True)
    command.add_argument("--description", required=True)
    command.add_argument(
        "--anchor-at",
        required=True,
        help="first slot, ISO 8601 with an offset, such as 2026-01-15T00:00:00Z",
    )
    command.add_argument("--interval-seconds", required=True, type=int)
    command.add_argument("--grace-seconds", required=True, type=int)
    return parser


def main(argv: list[str] | None = None) -> int:
    options = vars(_parser().parse_args(argv))
    del options["command"]
    try:
        definition = JobDefinition(**options)
        register(definition, database_path())
    except ValidationError as error:
        for problem in error.errors():
            field = ".".join(str(part) for part in problem["loc"])
            message = problem["msg"].removeprefix("Value error, ")
            print(f"error: {field + ': ' if field else ''}{message}", file=sys.stderr)
        return 2
    except RegistrationError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    print(
        f"Registered {definition.job_key}: "
        f"anchor {format_timestamp(definition.anchor_at)}, "
        f"every {definition.interval_seconds}s, "
        f"grace {definition.grace_seconds}s"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
