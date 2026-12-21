"""Job registration CLI: python -m monitor.jobs register ..."""

import argparse
import sys

from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from monitor.db import DatabaseError, command_session, database_path
from monitor.models import Job
from monitor.schemas import JobDefinition
from monitor.timestamps import format_timestamp


def register(definition: JobDefinition, db_path: str) -> None:
    with command_session(db_path) as session:
        session.add(definition.to_row())
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            if session.get(Job, definition.job_key) is None:
                raise
            raise DatabaseError(
                f"job key {definition.job_key!r} is already registered; "
                "use a new key for a different schedule"
            ) from None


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
    except DatabaseError as error:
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
