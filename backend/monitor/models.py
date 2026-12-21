"""SQLAlchemy tables. Check constraints live in the Alembic migration."""

from sqlalchemy import ForeignKey, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    type_annotation_map = {str: Text}


class Job(Base):
    __tablename__ = "jobs"

    job_key: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    description: Mapped[str]
    anchor_at_us: Mapped[int]
    interval_seconds: Mapped[int]
    grace_seconds: Mapped[int]


class Run(Base):
    __tablename__ = "runs"
    __table_args__ = (
        UniqueConstraint("job_key", "scheduled_for_us", name="uq_runs_job_slot"),
    )

    run_id: Mapped[str] = mapped_column(primary_key=True)
    job_key: Mapped[str] = mapped_column(
        ForeignKey("jobs.job_key", name="fk_runs_job_key")
    )
    scheduled_for_us: Mapped[int]
    started_at_us: Mapped[int]
    finished_at_us: Mapped[int]
    received_at_us: Mapped[int]
    status: Mapped[str]
    summary: Mapped[str]
    records_processed: Mapped[int | None]
    error_message: Mapped[str | None]
    log_excerpt: Mapped[str | None]
