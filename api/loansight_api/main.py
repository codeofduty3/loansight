"""FastAPI application. Run locally with ``make api`` (uvicorn on port 8000)."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import JSONResponse

from loansight_ai.api.routes import router as agent_router
from loansight_ai.llm.gateway import LLMClient
from loansight_api import __version__
from loansight_api.agents import build_agents
from loansight_api.config import Settings, get_settings
from loansight_api.guidance import GuidanceState
from loansight_api.health import health as run_health
from loansight_api.models import Error, Health, ModelVersion, Release
from loansight_api.releases import read_registry
from loansight_api.security import require_api_key
from loansight_api.serving import ServingRelease, ServingState

SERVING_UNAVAILABLE = {503: {"model": Error, "description": "No serving file is loaded"}}


def get_state(request: Request) -> ServingState:
    return request.app.state.serving


def get_live(state: Annotated[ServingState, Depends(get_state)]) -> ServingRelease:
    """The release a request reads from, taken once so a switch mid-request can't mix two files."""
    live = state.current
    if live is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "no serving file is loaded")
    return live


async def _refresh_forever(state: ServingState, guidance: GuidanceState, every: float) -> None:
    while True:
        await asyncio.sleep(every)
        await asyncio.to_thread(state.refresh)
        await asyncio.to_thread(guidance.refresh)


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    state = ServingState(settings, **app.state.serving_options)
    app.state.serving = state
    guidance = GuidanceState(settings, state.s3)
    app.state.guidance = guidance
    # The agents behind /ask and /explain; loansight_ai's routes find them in app.state.ai.
    app.state.ai = build_agents(settings, state.agents_pointer, guidance.agents_dir, llm=app.state.agents_llm)
    await asyncio.to_thread(state.refresh)
    await asyncio.to_thread(guidance.refresh)
    task = asyncio.create_task(_refresh_forever(state, guidance, settings.serving_refresh_seconds))
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        await app.state.ai.close()
        state.close()


def create_app(agents_llm: LLMClient | None = None, **serving_options) -> FastAPI:
    """``agents_llm`` replaces the agents' LLM gateway (tests replay recorded responses);
    ``serving_options`` go to :class:`ServingState` (tests pass a fake ``s3_client``)."""
    app = FastAPI(title="LoanSight API", version=__version__, lifespan=lifespan)
    app.state.serving_options = serving_options
    app.state.agents_llm = agents_llm

    @app.get(
        "/health",
        tags=["Service"],
        operation_id="health",
        response_model=Health,
        response_model_exclude_none=True,
        responses={503: {"model": Health, "description": "The serving file cannot be read"}},
    )
    def health(
        state: Annotated[ServingState, Depends(get_state)],
        settings: Annotated[Settings, Depends(get_settings)],
    ):
        result = run_health(state, settings)
        if result.status == "down":
            return JSONResponse(result.model_dump(exclude_none=True), status_code=503)
        return result

    # Every other endpoint goes on this router, so it requires X-API-Key (issues P2, P3).
    protected = APIRouter(dependencies=[Depends(require_api_key)])

    @protected.get(
        "/releases",
        tags=["Releases and model"],
        operation_id="listReleases",
        response_model=list[Release],
        response_model_exclude_unset=True,
        responses=SERVING_UNAVAILABLE,
    )
    def list_releases(live: Annotated[ServingRelease, Depends(get_live)]) -> list[Release]:
        return live.releases

    @protected.get(
        "/model/registry",
        tags=["Releases and model"],
        operation_id="modelRegistry",
        response_model=list[ModelVersion],
        responses=SERVING_UNAVAILABLE,
    )
    def model_registry(live: Annotated[ServingRelease, Depends(get_live)]) -> list[ModelVersion]:
        return read_registry(live.cursor())

    # POST /ask and POST /explain (issue P3), with the operationIds in docs/api/openapi.yaml.
    protected.include_router(agent_router)
    app.include_router(protected)
    return app


app = create_app()
