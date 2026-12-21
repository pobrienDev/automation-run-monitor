"""Pydantic contracts for job definitions and the HTTP API.

Timestamps are ISO 8601 text on the wire and integer UTC epoch microseconds in
Python, so no value passes through a float.
"""

from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    StringConstraints,
    WithJsonSchema,
    model_validator,
)

from monitor.models import Job, Run
from monitor.timestamps import (
    MAX_US,
    MICROS_PER_SECOND,
    format_timestamp,
    parse_timestamp,
)

_DATE_TIME_SCHEMA = WithJsonSchema({"type": "string", "format": "date-time"})
TimestampIn = Annotated[int, BeforeValidator(parse_timestamp), _DATE_TIME_SCHEMA]
TimestampOut = Annotated[
    int, PlainSerializer(format_timestamp, return_type=str), _DATE_TIME_SCHEMA
]

JobKey = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{0,63}$")]
RunStatus = Literal["success", "failure"]


def _trimmed(max_length: int) -> StringConstraints:
    return StringConstraints(
        strip_whitespace=True, min_length=1, max_length=max_length
    )


class JobDefinition(BaseModel):
    """Rules every job must meet, whether registered by CLI or seeded."""

    model_config = ConfigDict(extra="forbid")

    job_key: JobKey
    name: Annotated[str, _trimmed(100)]
    description: Annotated[str, _trimmed(300)]
    anchor_at: TimestampIn
    interval_seconds: Annotated[int, Field(strict=True, ge=60, le=604_800)]
    grace_seconds: Annotated[int, Field(strict=True, ge=0)]

    @model_validator(mode="after")
    def check_schedule(self) -> Self:
        if self.anchor_at % MICROS_PER_SECOND:
            raise ValueError("anchor_at must be a whole second")
        if self.grace_seconds >= self.interval_seconds:
            raise ValueError("grace_seconds must be less than interval_seconds")
        # Keep the first deadline and the next slot representable as dates.
        if self.anchor_at + self.interval_seconds * MICROS_PER_SECOND > MAX_US:
            raise ValueError("anchor_at is too far in the future")
        return self

    def to_row(self) -> Job:
        return Job(
            job_key=self.job_key,
            name=self.name,
            description=self.description,
            anchor_at_us=self.anchor_at,
            interval_seconds=self.interval_seconds,
            grace_seconds=self.grace_seconds,
        )


class RunReport(BaseModel):
    """A terminal outcome submitted to POST /api/v1/runs."""

    model_config = ConfigDict(extra="forbid")

    run_id: UUID
    job_key: JobKey
    scheduled_for: TimestampIn
    started_at: TimestampIn
    finished_at: TimestampIn
    status: RunStatus
    summary: Annotated[str, _trimmed(240)]
    records_processed: (
        Annotated[int, Field(strict=True, ge=0, le=2_147_483_647)] | None
    ) = None
    error_message: Annotated[str, _trimmed(500)] | None = None
    log_excerpt: Annotated[str, StringConstraints(max_length=4000)] | None = None

    @model_validator(mode="after")
    def check_outcome(self) -> Self:
        if not self.scheduled_for <= self.started_at <= self.finished_at:
            raise ValueError(
                "timestamps must satisfy scheduled_for <= started_at <= finished_at"
            )
        if self.status == "failure" and self.error_message is None:
            raise ValueError("error_message is required when status is failure")
        if self.status == "success" and self.error_message is not None:
            raise ValueError("error_message must be null when status is success")
        return self

    def to_row(self, received_at_us: int) -> Run:
        return Run(
            run_id=str(self.run_id),
            job_key=self.job_key,
            scheduled_for_us=self.scheduled_for,
            started_at_us=self.started_at,
            finished_at_us=self.finished_at,
            received_at_us=received_at_us,
            status=self.status,
            summary=self.summary,
            records_processed=self.records_processed,
            error_message=self.error_message,
            log_excerpt=self.log_excerpt,
        )


class RunSummary(BaseModel):
    run_id: UUID
    job_key: str
    scheduled_for: TimestampOut
    started_at: TimestampOut
    finished_at: TimestampOut
    received_at: TimestampOut
    status: RunStatus
    summary: str
    records_processed: int | None
    duration_ms: int
    reported_late: bool


class RunDetail(RunSummary):
    error_message: str | None
    log_excerpt: str | None

    @classmethod
    def from_row(cls, run: Run, grace_seconds: int) -> Self:
        deadline_us = run.scheduled_for_us + grace_seconds * MICROS_PER_SECOND
        return cls(
            run_id=UUID(run.run_id),
            job_key=run.job_key,
            scheduled_for=run.scheduled_for_us,
            started_at=run.started_at_us,
            finished_at=run.finished_at_us,
            received_at=run.received_at_us,
            status=run.status,
            summary=run.summary,
            records_processed=run.records_processed,
            duration_ms=(run.finished_at_us - run.started_at_us) // 1000,
            reported_late=run.received_at_us > deadline_us,
            error_message=run.error_message,
            log_excerpt=run.log_excerpt,
        )


class Health(BaseModel):
    status: Literal["ok"] = "ok"
