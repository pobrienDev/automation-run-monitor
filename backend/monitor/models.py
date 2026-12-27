"""SQLAlchemy tables. Check constraints live in the Alembic migration."""

from sqlalchemy import ForeignKey, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from monitor.status import Schedule
from monitor.timestamps import MICROS_PER_SECOND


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

    @property
    def schedule(self) -> Schedule:
        return Schedule(
            first_us=self.anchor_at_us,
            interval_us=self.interval_seconds * MICROS_PER_SECOND,
            grace_us=self.grace_seconds * MICROS_PER_SECOND,
        )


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

    def same_report(self, other: "Run") -> bool:
        """Compare everything the client sent, ignoring when it was received."""
        return all(
            getattr(self, column.key) == getattr(other, column.key)
            for column in Run.__table__.columns
            if column.key != "received_at_us"
        )


class Alert(Base):
    """One message sent about one slot of a job, so it is never sent twice."""

    __tablename__ = "alerts"

    job_key: Mapped[str] = mapped_column(
        ForeignKey("jobs.job_key", name="fk_alerts_job_key"), primary_key=True
    )
    slot_us: Mapped[int] = mapped_column(primary_key=True)
    state: Mapped[str] = mapped_column(primary_key=True)
    sent_at_us: Mapped[int]
