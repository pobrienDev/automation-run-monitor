"""SQLite engine configuration shared by the API, migrations, and CLIs."""

import os
import sqlite3

from sqlalchemy import URL, Engine, create_engine, event
from sqlalchemy.exc import OperationalError

DEFAULT_DB_PATH = "./monitor.db"
BUSY_TIMEOUT_MS = 5000


def database_path() -> str:
    return os.environ.get("MONITOR_DB_PATH") or DEFAULT_DB_PATH


def create_db_engine(path: str) -> Engine:
    # hide_parameters keeps report contents out of exception text and logs.
    engine = create_engine(
        URL.create("sqlite", database=path), hide_parameters=True
    )

    @event.listens_for(engine, "connect")
    def configure_connection(connection, _record) -> None:
        cursor = connection.cursor()
        cursor.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
        cursor.execute("PRAGMA foreign_keys = ON")
        cursor.execute("PRAGMA journal_mode = WAL")
        cursor.close()

    return engine


def is_busy(error: OperationalError) -> bool:
    """True when SQLite gave up waiting for a lock."""
    code = getattr(error.orig, "sqlite_errorcode", 0)
    # The low byte is the primary code; higher bits add detail.
    return code & 0xFF in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
