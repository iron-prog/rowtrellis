"""Phase 1 public health endpoints. No customer data endpoints yet."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, Response
from pydantic import BaseModel
from sqlalchemy import Engine

from dataguard import __version__
from dataguard.config import Settings
from dataguard.db import build_engine, database_ready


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

    @application.get("/health/live", response_model=Health)
    def live() -> Health:
        return Health(status="ok", version=__version__)

    @application.get("/health/ready", response_model=Health)
    def ready(response: Response) -> Health:
        if database_ready(db):
            return Health(status="ok", version=__version__)
        response.status_code = 503
        return Health(status="unavailable", version=__version__)

    return application


app = create_app()
