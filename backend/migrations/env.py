"""Alembic environment. Uses the same database path as the API and CLIs."""

from logging.config import fileConfig

from alembic import context

from monitor.db import create_db_engine, database_path
from monitor.models import Base

if context.config.config_file_name is not None:
    fileConfig(context.config.config_file_name, disable_existing_loggers=False)

if context.is_offline_mode():
    raise SystemExit("Offline migrations are not supported. Run alembic without --sql.")

engine = create_db_engine(database_path())
with engine.connect() as connection:
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        transactional_ddl=True,
    )
    with context.begin_transaction():
        # sqlite3 opens no transaction for DDL, so an interrupted upgrade would
        # otherwise leave some tables behind and could not be rerun.
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        context.run_migrations()
engine.dispose()
