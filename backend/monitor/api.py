"""FastAPI app factory and routes."""

import json
import logging
import os
import secrets
from collections.abc import Callable, Iterator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import and_, or_, select
from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from monitor.db import create_db_engine, database_path, is_busy
from monitor.models import Job, Run
from monitor.schemas import Health, RunDetail, RunReport
from monitor.timestamps import now_us

logger = logging.getLogger("monitor.api")


def _configure_logging() -> None:
    # Uvicorn configures only its own loggers, so INFO here needs a handler.
    package_logger = logging.getLogger("monitor")
    package_logger.setLevel(logging.INFO)
    if not package_logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s: %(name)s %(message)s"))
        package_logger.addHandler(handler)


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

    SessionDep = Annotated[Session, Depends(get_session)]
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

    @writes.post("/api/v1/runs", status_code=201)
    def create_run(
        report: RunReport, request: Request, response: Response, session: SessionDep
    ) -> RunDetail:
        received_at_us = clock()
        run = report.to_row(received_at_us)
        request.state.run_id = run.run_id

        job = session.get(Job, report.job_key)
        if job is None:
            raise HTTPException(404, "Job is not registered")

        session.add(run)
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            duplicate = session.scalar(
                select(Run.run_id)
                .where(
                    or_(
                        Run.run_id == str(report.run_id),
                        and_(
                            Run.job_key == report.job_key,
                            Run.scheduled_for_us == report.scheduled_for,
                        ),
                    )
                )
                .limit(1)
            )
            if duplicate is None:
                raise
            raise HTTPException(
                409, "This run ID or job slot already has a report"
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
