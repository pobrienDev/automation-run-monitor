"""FastAPI app factory and routes."""

import json
import logging
import os
import secrets
from collections.abc import Callable, Iterator
from typing import Annotated
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    FastAPI,
    HTTPException,
    Query,
    Request,
    Response,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from monitor.db import create_db_engine, database_path, is_busy
from monitor.models import Job, Run
from monitor.schemas import (
    Health,
    JobList,
    JobRead,
    JobSummary,
    RunDetail,
    RunPage,
    RunReport,
    RunSummary,
)
from monitor.status import evaluate, slot_at_or_before
from monitor.timestamps import MICROS_PER_SECOND, now_us

logger = logging.getLogger("monitor.api")

CLOCK_SKEW_US = 60 * MICROS_PER_SECOND
SQLITE_MAX_INTEGER = 2**63 - 1


def _configure_logging() -> None:
    # Uvicorn configures only its own loggers, so INFO here needs a handler.
    package_logger = logging.getLogger("monitor")
    package_logger.setLevel(logging.INFO)
    if not package_logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s: %(name)s %(message)s"))
        package_logger.addHandler(handler)


def _summarize_job(session: Session, job: Job, as_of_us: int) -> JobSummary:
    # Reports received after as_of are invisible, so one clock reading decides
    # the whole response.
    visible = select(Run).where(
        Run.job_key == job.job_key, Run.received_at_us <= as_of_us
    )

    def find_report(slot_us: int) -> Run | None:
        return session.scalar(visible.where(Run.scheduled_for_us == slot_us))

    last_success_us = session.scalar(
        visible.with_only_columns(Run.finished_at_us)
        .where(Run.status == "success")
        .order_by(Run.scheduled_for_us.desc())
        .limit(1)
    )
    return JobSummary.from_row(
        job, evaluate(job.schedule, as_of_us, find_report), last_success_us
    )


def _check_times(report: RunReport, job: Job, now: int) -> None:
    """Reject times that do not fit the job's schedule or the server clock."""
    schedule = job.schedule
    if report.scheduled_for < schedule.first_us:
        raise HTTPException(422, "scheduled_for is before the job's first slot")
    if report.scheduled_for != slot_at_or_before(
        schedule.first_us, schedule.interval_us, report.scheduled_for
    ):
        raise HTTPException(422, "scheduled_for is not on the job's schedule")
    if report.scheduled_for > now:
        raise HTTPException(422, "scheduled_for is in the future")
    if report.finished_at > now + CLOCK_SKEW_US:
        raise HTTPException(
            422, "finished_at is more than 60 seconds ahead of the server clock"
        )


def create_app(
    *,
    db_path: str | None = None,
    write_token: str | None = None,
    clock: Callable[[], int] = now_us,
) -> FastAPI:
    """Build the app. Settings default to the environment; tests pass their own."""
    # HTTP drops whitespace around header values, so it can never match here.
    token = (write_token or os.environ.get("MONITOR_WRITE_TOKEN", "")).strip()
    if not token:
        raise RuntimeError(
            "MONITOR_WRITE_TOKEN is not set. Generate one with: "
            'python -c "import secrets; print(secrets.token_urlsafe(32))"'
        )
    if not (token.isascii() and token.isprintable()):
        raise RuntimeError("MONITOR_WRITE_TOKEN must contain only printable ASCII")
    expected_token = token.encode()
    _configure_logging()

    engine = create_db_engine(db_path or database_path())
    new_session = sessionmaker(engine, expire_on_commit=False)
    app = FastAPI(title="Automation Run Monitor", version="0.1.0")
    bearer = HTTPBearer(auto_error=False)

    def get_session() -> Iterator[Session]:
        with new_session() as session:
            yield session

    def require_write_token(credentials: HTTPAuthorizationCredentials | None) -> None:
        if credentials is None or not secrets.compare_digest(
            credentials.credentials.encode(), expected_token
        ):
            raise HTTPException(
                status_code=401,
                detail="Missing or invalid write token",
                headers={"WWW-Authenticate": "Bearer"},
            )

    class WriteRoute(APIRoute):
        """Checks the token before FastAPI reads and parses the body."""

        def get_route_handler(self) -> Callable:
            handle = super().get_route_handler()

            async def authenticate_then_handle(request: Request) -> Response:
                require_write_token(await bearer(request))
                return await handle(request)

            return authenticate_then_handle

    def get_snapshot() -> Iterator[Session]:
        # sqlite3 opens no transaction for a SELECT, so without BEGIN a report
        # stored between two queries could make one response contradict itself.
        with new_session() as session:
            session.connection().exec_driver_sql("BEGIN")
            yield session

    SessionDep = Annotated[Session, Depends(get_session)]
    SnapshotDep = Annotated[Session, Depends(get_snapshot)]
    # The bearer dependency documents the scheme in OpenAPI.
    writes = APIRouter(route_class=WriteRoute, dependencies=[Depends(bearer)])

    @app.middleware("http")
    async def log_request(request: Request, call_next) -> Response:
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            # repr() keeps a crafted path from injecting extra log lines.
            logger.info(
                "%s %r status=%s run_id=%s",
                request.method,
                request.url.path,
                status,
                getattr(request.state, "run_id", "-"),
            )

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError) -> Response:
        # FastAPI's default echoes the rejected input, which can repeat report
        # contents and cannot be encoded for values such as NaN.
        detail = [
            {"type": error["type"], "loc": error["loc"], "msg": error["msg"]}
            for error in exc.errors()
        ]
        return Response(
            json.dumps({"detail": detail}),
            status_code=422,
            media_type="application/json",
        )

    @app.exception_handler(OperationalError)
    async def database_error(_: Request, exc: OperationalError) -> Response:
        if not is_busy(exc):
            raise exc
        return JSONResponse({"detail": "Database is busy, try again"}, status_code=503)

    @app.get("/api/v1/health")
    def health(session: SessionDep) -> Health:
        try:
            session.execute(select(Job.job_key).limit(1))
        except SQLAlchemyError:
            raise HTTPException(503, "Database is unavailable") from None
        return Health()

    @app.get("/api/v1/jobs")
    def list_jobs(session: SnapshotDep) -> JobList:
        as_of_us = clock()
        jobs = session.scalars(select(Job).order_by(Job.name, Job.job_key)).all()
        return JobList(
            as_of=as_of_us,
            items=[_summarize_job(session, job, as_of_us) for job in jobs],
        )

    @app.get("/api/v1/jobs/{job_key}")
    def read_job(job_key: str, session: SnapshotDep) -> JobRead:
        as_of_us = clock()
        job = session.get(Job, job_key)
        if job is None:
            raise HTTPException(404, "Job not found")
        return JobRead(as_of=as_of_us, job=_summarize_job(session, job, as_of_us))

    @app.get("/api/v1/jobs/{job_key}/runs")
    def list_runs(
        job_key: str,
        session: SnapshotDep,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        offset: Annotated[int, Query(ge=0, le=SQLITE_MAX_INTEGER)] = 0,
    ) -> RunPage:
        job = session.get(Job, job_key)
        if job is None:
            raise HTTPException(404, "Job not found")
        history = select(Run).where(Run.job_key == job_key)
        runs = session.scalars(
            history.order_by(Run.scheduled_for_us.desc()).limit(limit).offset(offset)
        )
        return RunPage(
            items=[RunSummary.from_row(run, job.grace_seconds) for run in runs],
            limit=limit,
            offset=offset,
            total=session.scalar(history.with_only_columns(func.count())),
        )

    @writes.post(
        "/api/v1/runs",
        status_code=201,
        responses={200: {"model": RunDetail, "description": "Identical replay"}},
    )
    def create_run(
        report: RunReport, request: Request, response: Response, session: SessionDep
    ) -> RunDetail:
        received_at_us = clock()
        run = report.to_row(received_at_us)
        request.state.run_id = run.run_id

        def replay(stored: Run) -> RunDetail:
            if not stored.same_report(run):
                raise HTTPException(409, "This run ID already has a different report")
            response.status_code = 200
            return RunDetail.from_row(
                stored, session.get_one(Job, stored.job_key).grace_seconds
            )

        # A retry must succeed however much later it arrives, so look for the
        # original before checking anything against the clock.
        if stored := session.get(Run, run.run_id):
            return replay(stored)

        job = session.get(Job, report.job_key)
        if job is None:
            raise HTTPException(404, "Job is not registered")
        _check_times(report, job, received_at_us)

        session.add(run)
        try:
            session.commit()
        except IntegrityError:
            # The slot is taken, or an identical request won a race to insert.
            session.rollback()
            if stored := session.get(Run, str(report.run_id)):
                return replay(stored)
            slot_taken = session.scalar(
                select(Run.run_id).where(
                    Run.job_key == report.job_key,
                    Run.scheduled_for_us == report.scheduled_for,
                )
            )
            if slot_taken is None:
                raise
            raise HTTPException(
                409, "This job slot already has a report from another run"
            ) from None

        response.headers["Location"] = f"/api/v1/runs/{run.run_id}"
        return RunDetail.from_row(run, job.grace_seconds)

    @app.get("/api/v1/runs/{run_id}")
    def read_run(run_id: UUID, session: SessionDep) -> RunDetail:
        row = session.execute(
            select(Run, Job.grace_seconds).join(Job).where(Run.run_id == str(run_id))
        ).one_or_none()
        if row is None:
            raise HTTPException(404, "Run not found")
        return RunDetail.from_row(row.Run, row.grace_seconds)

    app.include_router(writes)
    return app
