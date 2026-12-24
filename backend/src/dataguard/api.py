"""Public readiness endpoints and authenticated versioned REST API."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from dataguard import __version__
from dataguard.auth.service import AccessError
from dataguard.config import Settings
from dataguard.db import build_engine, database_ready
from dataguard.http.guard import RequestGuard
from dataguard.http.routes import router
from dataguard.ingestion.types import IngestionError
from dataguard.jobs.queue import node_counts


class Health(BaseModel):
    status: Literal["ok", "unavailable"]
    version: str


def create_app(settings: Settings | None = None, *, engine: Engine | None = None) -> FastAPI:
    cfg = settings or Settings()
    owns_engine = engine is None
    db = engine if engine is not None else build_engine(cfg)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            if owns_engine:
                db.dispose()

    application = FastAPI(title="DataGuard", version=__version__, lifespan=lifespan)

    application.add_middleware(RequestGuard)
    application.include_router(router(db, cfg))

    @application.exception_handler(IngestionError)
    async def domain_error(_: Request, exc: IngestionError) -> JSONResponse:
        if isinstance(exc, AccessError):
            status = exc.status
        elif exc.code.startswith("unknown_"):
            status = 404
        elif exc.code in {
            "storage_error",
            "storage_conflict",
            "checksum_mismatch",
            "invalid_report",
            "invalid_snapshot",
            "invalid_staging",
            "invalid_proposal",
        } or exc.code in {
            "decision_exists",
            "invalid_submission_state",
            "stale_validation",
            "stale_contract",
            "stale_baseline",
            "preview_not_approvable",
            "blocked_approval",
            "revalidation_required",
            "name_conflict",
            "legacy_head",
            "baseline_required",
        }:
            status = 409
        elif exc.code == "file_too_large":
            status = 413
        else:
            status = 422
        headers = (
            {"WWW-Authenticate": "Bearer"}
            if status == 401
            else ({"Retry-After": "60"} if status == 429 else None)
        )
        return JSONResponse(
            {"error": exc.code, "message": exc.message, "source_row": exc.row},
            status_code=status,
            headers=headers,
        )

    @application.exception_handler(RequestValidationError)
    @application.exception_handler(ValidationError)
    async def invalid_request(_: Request, exc: Exception) -> JSONResponse:
        # FastAPI's default errors contain 'input'; do not reflect passwords,
        # uploaded bytes, notes or private source values to clients.
        return JSONResponse(
            {"error": "invalid_request", "message": "Request does not match the API schema"},
            status_code=422,
        )

    @application.exception_handler(SQLAlchemyError)
    async def database_error(_: Request, exc: SQLAlchemyError) -> JSONResponse:
        if isinstance(exc, IntegrityError):
            return JSONResponse(
                {"error": "conflict", "message": "Data constraint conflict"}, status_code=409
            )
        return JSONResponse(
            {"error": "unavailable", "message": "Database operation unavailable"}, status_code=503
        )

    @application.get("/health/live", response_model=Health)
    def live() -> Health:
        return Health(status="ok", version=__version__)

    @application.get("/health/ready", response_model=Health)
    def ready(response: Response) -> Health:
        if database_ready(db):
            return Health(status="ok", version=__version__)
        response.status_code = 503
        return Health(status="unavailable", version=__version__)

    @application.get("/health/processing", response_model=Health)
    def processing(response: Response) -> Health:
        if database_ready(db):
            try:
                with db.connect() as conn:
                    conn.execute(text("SET LOCAL statement_timeout = '2s'"))
                    counts = node_counts(conn)
                if counts["worker"] > 0 and counts["scheduler"] > 0:
                    return Health(status="ok", version=__version__)
            except SQLAlchemyError:
                pass
        response.status_code = 503
        return Health(status="unavailable", version=__version__)

    return application


app = create_app()
