"""FastAPI application. Run locally with ``make api`` (uvicorn on port 8000)."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, FastAPI
from pydantic import BaseModel

from loansight_api import __version__
from loansight_api.security import require_api_key


class Health(BaseModel):
    """Matches ``components.schemas.Health`` in ``docs/api/openapi.yaml``."""

    status: Literal["ok", "degraded", "down"]
    live_release: str | None = None
    serving_file: Literal["ok", "missing"] | None = None
    s3: Literal["ok", "unreachable"] | None = None
    sqlite: Literal["ok", "restored", "error"] | None = None
    last_backup_at: str | None = None
    llm: Literal["ok", "fallback", "unavailable"] | None = None


def create_app() -> FastAPI:
    app = FastAPI(title="LoanSight API", version=__version__)

    @app.get(
        "/health",
        tags=["Service"],
        operation_id="health",
        response_model=Health,
        response_model_exclude_none=True,
    )
    def health() -> Health:
        # Issue P1 fills in the dependency checks (serving file, S3, SQLite, LLM).
        return Health(status="ok")

    # Every other endpoint goes on this router, so it requires X-API-Key (issues P2, P3).
    protected = APIRouter(dependencies=[Depends(require_api_key)])
    app.include_router(protected)
    return app


app = create_app()
