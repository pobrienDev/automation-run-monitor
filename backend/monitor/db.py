"""SQLite engine configuration shared by the API, migrations, and CLIs."""

import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

from alembic.runtime.migration import MigrationContext
from sqlalchemy import URL, Engine, create_engine, event, inspect
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

from monitor.models import Job

DEFAULT_DB_PATH = "./monitor.db"
BUSY_TIMEOUT_MS = 5000


def database_path() -> str:
    return os.environ.get("MONITOR_DB_PATH") or DEFAULT_DB_PATH


def create_db_engine(path: str) -> Engine:
    engine = create_engine(
        URL.create("sqlite", database=path),
        # Keep report contents out of exception text and logs.
        hide_parameters=True,
        # A capped pool can deadlock the API: requests holding a connection wait
        # for a worker thread while every thread waits for a connection. Without
        # a cap, each request in flight can hold one connection.
        max_overflow=-1,
    )

    @event.listens_for(engine, "connect")
    def configure_connection(connection, _record) -> None:
        cursor = connection.cursor()
        cursor.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
        cursor.execute("PRAGMA foreign_keys = ON")
        cursor.execute("PRAGMA journal_mode = WAL")
        cursor.close()

    return engine


class DatabaseError(Exception):
    """A database problem that the person running a command can fix."""


@contextmanager
def command_session(db_path: str) -> Iterator[Session]:
    """A session on a migrated database, for commands run by a person."""
    # Connecting would create a missing file, so check for it first.
    if not os.path.exists(db_path):
        raise DatabaseError(f"no database at {db_path}; run: alembic upgrade head")
    engine = create_db_engine(db_path)
    try:
        _require_migration(engine, db_path)
        with Session(engine) as session:
            yield session
    except SQLAlchemyError as error:
        reason = getattr(error, "orig", None) or type(error).__name__
        raise DatabaseError(f"could not use {db_path}: {reason}") from None
    finally:
        engine.dispose()


def _require_migration(engine: Engine, db_path: str) -> None:
    with engine.connect() as connection:
        has_jobs = inspect(connection).has_table(Job.__tablename__)
        revisions = MigrationContext.configure(connection).get_current_heads()
    if not has_jobs:
        raise DatabaseError(
            f"{db_path} has not been migrated; run: alembic upgrade head"
        )
    # Alembic records one revision, and only once an upgrade has finished.
    # Upgrading again cannot repair a database without it.
    if len(revisions) != 1:
        raise DatabaseError(
            f"{db_path} has an incomplete or unrecognized migration; restore it or "
            "set MONITOR_DB_PATH to a new file, then run: alembic upgrade head"
        )


def is_busy(error: OperationalError) -> bool:
    """True when SQLite gave up waiting for a lock."""
    code = getattr(error.orig, "sqlite_errorcode", 0)
    # The low byte is the primary code; higher bits add detail.
    return code & 0xFF in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
