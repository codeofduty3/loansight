"""FastAPI application. Run locally with ``make api`` (uvicorn on port 8000)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    status,
)
from fastapi.responses import JSONResponse

from loansight_ai.api.routes import router as agent_router
from loansight_ai.llm.gateway import LLMClient
from loansight_api import __version__
from loansight_api.agents import build_agents
from loansight_api.backup import Backups, seconds_to_nightly
from loansight_api.config import Settings, get_settings
from loansight_api.design_check import read_design_check
from loansight_api.gold import GoldTables
from loansight_api.guidance import GuidanceState
from loansight_api.health import health as run_health
from loansight_api.lists import ListFilters, read_movement, read_summary, read_watchlist, watchlist_csv
from loansight_api.loans import read_loan
from loansight_api.models import (
    Change,
    DesignCheck,
    Error,
    FairnessReport,
    FromStatus,
    Health,
    LoanDetail,
    MetroDenialsReport,
    ModelVersion,
    Movement,
    PortfolioSummary,
    QueueResults,
    Release,
    Review,
    ReviewedLoansPage,
    ReviewQueue,
    ReviewRequest,
    ServingReload,
    WatchlistPage,
    WatchlistSummary,
)
from loansight_api.queue_results import read_queue_results
from loansight_api.releases import read_registry
from loansight_api.reports import read_fairness, read_metro_denials, read_portfolio
from loansight_api.reviews import ReviewStore, queued, read_queue, read_reviews, reviewable, reviews_csv
from loansight_api.security import require_api_key
from loansight_api.serving import ServingRelease, ServingState
from loansight_api.silver import SilverHistory
from loansight_common.releases import RELEASE_PATTERN

SERVING_UNAVAILABLE = {503: {"model": Error, "description": "No serving file is loaded"}}
EMAIL = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
RELEASE_NOT_FOUND = {
    404: {
        "model": Error,
        "description": "The release is not served (before 2022-03, or later than the live release)",
    }
}


def get_state(request: Request) -> ServingState:
    return request.app.state.serving


def get_live(state: Annotated[ServingState, Depends(get_state)]) -> ServingRelease:
    """The release a request reads from, taken once so a switch mid-request can't mix two files."""
    live = state.current
    if live is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "no serving file is loaded")
    return live


def get_release(
    live: Annotated[ServingRelease, Depends(get_live)],
    release: Annotated[
        str | None,
        Query(
            pattern=RELEASE_PATTERN.pattern,
            description="Quarter-end release, `YYYY-MM`. Defaults to the live release.",
        ),
    ] = None,
) -> str:
    """The ``release`` query parameter: the live release when left out, 404 when it isn't served."""
    if release is None:
        return live.pointer.live_release
    if release not in live.pointer.served_releases:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"release {release} is not served")
    return release


async def _backup_nightly(backups: Backups) -> None:
    while True:
        await asyncio.sleep(seconds_to_nightly(datetime.now(UTC)))
        await asyncio.to_thread(backups.backup)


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
    # Before anything opens the SQLite file: a new instance gets the newest copy from S3.
    backups = Backups(settings.backup_root, settings.sqlite_path, state.s3)
    await asyncio.to_thread(backups.restore)
    app.state.backups = backups
    lake = (settings.lake_duckdb_memory_limit, settings.duckdb_threads)
    app.state.gold = GoldTables(settings.gold_root, *lake)
    app.state.silver = SilverHistory(settings.silver_root, *lake)
    app.state.reviews = ReviewStore(settings.sqlite_path)
    guidance = GuidanceState(settings, state.s3)
    app.state.guidance = guidance
    # The agents behind /ask and /explain; loansight_ai's routes find them in app.state.ai.
    app.state.ai = build_agents(settings, state.agents_pointer, guidance.agents_dir, llm=app.state.agents_llm)
    await asyncio.to_thread(state.refresh)
    await asyncio.to_thread(guidance.refresh)
    tasks = [
        asyncio.create_task(_refresh_forever(state, guidance, settings.serving_refresh_seconds)),
        asyncio.create_task(_backup_nightly(backups)),
    ]
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await app.state.ai.close()
        state.close()


def configure_logging() -> None:
    """Send INFO and up to stderr. Uvicorn configures only its own loggers, so without this every
    ``loansight_api`` and agent INFO line (serving loads, backups, agent traces) is dropped before
    Docker sees it. Docker's awslogs driver sends stderr to CloudWatch (infra/logs.tf)."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger().setLevel(logging.INFO)
    for noisy in ("httpx", "huggingface_hub"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def create_app(agents_llm: LLMClient | None = None, **serving_options) -> FastAPI:
    """``agents_llm`` replaces the agents' LLM gateway (tests replay recorded responses);
    ``serving_options`` go to :class:`ServingState` (tests pass a fake ``s3_client``)."""
    configure_logging()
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
        request: Request,
        state: Annotated[ServingState, Depends(get_state)],
        settings: Annotated[Settings, Depends(get_settings)],
    ):
        result = run_health(state, settings, request.app.state.backups)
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

    @protected.get(
        "/model/design-check",
        tags=["Releases and model"],
        operation_id="designCheck",
        response_model=DesignCheck,
        responses=SERVING_UNAVAILABLE,
    )
    def design_check(live: Annotated[ServingRelease, Depends(get_live)]) -> DesignCheck:
        return read_design_check(live.cursor())

    @protected.get(
        "/model/queue-results",
        tags=["Releases and model"],
        operation_id="queueResults",
        response_model=QueueResults,
        responses=SERVING_UNAVAILABLE,
    )
    def queue_results(live: Annotated[ServingRelease, Depends(get_live)]) -> QueueResults:
        return read_queue_results(live.cursor(), {r.release: r.model_version for r in live.releases})

    @protected.get(
        "/loans/{loan_id}",
        tags=["Loans"],
        operation_id="getLoan",
        response_model=LoanDetail,
        response_model_exclude_unset=True,
        responses={
            404: {"model": Error, "description": "No loan with this ID was acquired from 2019 Q1 onward"},
            **SERVING_UNAVAILABLE,
        },
    )
    def get_loan(
        loan_id: str,
        request: Request,
        live: Annotated[ServingRelease, Depends(get_live)],
        release: Annotated[str, Depends(get_release)],
    ) -> LoanDetail:
        p = live.pointer
        models = {r.release: r.model_version for r in live.releases}
        state = request.app.state
        cur = live.cursor()
        detail = read_loan(
            cur,
            state.gold,
            state.silver,
            state.reviews,
            loan_id,
            release,
            p.live_release,
            p.served_releases,
            models,
        )
        if detail is None:
            raise HTTPException(
                status.HTTP_404_NOT_FOUND, f"no loan {loan_id} was acquired from 2019 Q1 onward"
            )
        return detail

    @protected.get(
        "/watchlist",
        tags=["Lists"],
        operation_id="listWatchlist",
        response_model=WatchlistPage,
        response_model_exclude_unset=True,
        responses={
            200: {"content": {"text/csv": {"schema": {"type": "string"}}}},
            **RELEASE_NOT_FOUND,
            **SERVING_UNAVAILABLE,
        },
    )
    def list_watchlist(
        request: Request,
        live: Annotated[ServingRelease, Depends(get_live)],
        release: Annotated[str, Depends(get_release)],
        tier: Annotated[int | None, Query(ge=1, le=4)] = None,
        state: Annotated[str | None, Query(pattern="^[A-Z]{2}$")] = None,
        acq_year: Annotated[int | None, Query(ge=2019)] = None,
        channel: str | None = None,
        purpose: str | None = None,
        msa: str | None = None,
        change: Change | None = None,
        from_status: FromStatus | None = None,
        loan_id: str | None = None,
        servicer: str | None = None,
        page: Annotated[int, Query(ge=1)] = 1,
        format: Literal["json", "csv"] = "json",
    ):
        filters = ListFilters(
            tier, state, acq_year, channel, purpose, msa, change, from_status, loan_id, servicer
        )
        is_live = release == live.pointer.live_release
        cur = live.cursor()
        in_queue = queued(cur, release, request.app.state.reviews.latest(release))
        out, rows = read_watchlist(
            cur, release, is_live, filters, None if format == "csv" else page, in_queue
        )
        if format == "csv":
            return Response(
                watchlist_csv(rows),
                media_type="text/csv",
                headers={"Content-Disposition": f'attachment; filename="watchlist-{release}.csv"'},
            )
        return out

    @protected.get(
        "/watchlist/summary",
        tags=["Lists"],
        operation_id="watchlistSummary",
        response_model=WatchlistSummary,
        responses={**RELEASE_NOT_FOUND, **SERVING_UNAVAILABLE},
    )
    def watchlist_summary(
        live: Annotated[ServingRelease, Depends(get_live)],
        release: Annotated[str, Depends(get_release)],
        group_by: Literal["state", "acq_year", "channel", "purpose", "msa"],
        servicer: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
    ) -> WatchlistSummary:
        p = live.pointer
        return read_summary(live.cursor(), release, p.live_release, p.served_releases, group_by, servicer)

    @protected.get(
        "/watchlist/movement",
        tags=["Lists"],
        operation_id="watchlistMovement",
        response_model=Movement,
        responses={**RELEASE_NOT_FOUND, **SERVING_UNAVAILABLE},
    )
    def watchlist_movement(
        live: Annotated[ServingRelease, Depends(get_live)],
        release: Annotated[str, Depends(get_release)],
        servicer: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
    ) -> Movement:
        return read_movement(live.cursor(), release, servicer)

    @protected.get(
        "/review-queue",
        tags=["Reviews"],
        operation_id="getReviewQueue",
        response_model=ReviewQueue,
        response_model_exclude_unset=True,
        responses={**RELEASE_NOT_FOUND, **SERVING_UNAVAILABLE},
    )
    def review_queue(
        request: Request,
        live: Annotated[ServingRelease, Depends(get_live)],
        release: Annotated[str, Depends(get_release)],
        tier: Annotated[int | None, Query(ge=1, le=4)] = None,
        servicer: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
    ) -> ReviewQueue:
        latest = request.app.state.reviews.latest(release)
        return read_queue(
            live.cursor(), release, release == live.pointer.live_release, latest, tier, servicer
        )

    @protected.post(
        "/watchlist/{loan_id}/review",
        tags=["Reviews"],
        operation_id="reviewLoan",
        status_code=status.HTTP_201_CREATED,
        response_model=Review,
        responses={
            404: {"model": Error, "description": "No such loan or release"},
            409: {
                "model": Error,
                "description": "The loan is not in that release's review queue "
                "and has no review for that release",
            },
            **SERVING_UNAVAILABLE,
        },
    )
    def review_loan(
        loan_id: str,
        body: ReviewRequest,
        request: Request,
        background: BackgroundTasks,
        live: Annotated[ServingRelease, Depends(get_live)],
        x_analyst: Annotated[
            str, Header(pattern=EMAIL, description="Email of the signed-in analyst, set by the Streamlit app")
        ],
    ) -> Review:
        if body.release not in live.pointer.served_releases:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"release {body.release} is not served")
        store = request.app.state.reviews
        ok = reviewable(live.cursor(), loan_id, body.release, store.latest(body.release))
        if ok is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"no loan {loan_id}")
        if not ok:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"loan {loan_id} is not in the {body.release} review queue "
                "and has no review for that release",
            )
        reason = (body.reason or "").strip() or None  # a blank note is no note
        saved = store.add(loan_id, body.release, body.decision, reason, x_analyst)
        background.add_task(request.app.state.backups.backup)  # to S3 right after the response
        return saved

    @protected.get(
        "/reviews",
        tags=["Reviews"],
        operation_id="listReviews",
        response_model=ReviewedLoansPage,
        response_model_exclude_unset=True,
        responses={200: {"content": {"text/csv": {"schema": {"type": "string"}}}}, **SERVING_UNAVAILABLE},
    )
    def list_reviews(
        request: Request,
        live: Annotated[ServingRelease, Depends(get_live)],
        decision: Literal["confirm", "dismiss", "all"] = "confirm",
        reviewed_release: Annotated[str | None, Query(pattern=RELEASE_PATTERN.pattern)] = None,
        reviewer: Annotated[str | None, Query(pattern=EMAIL)] = None,
        page: Annotated[int, Query(ge=1)] = 1,
        format: Literal["json", "csv"] = "json",
    ):
        found = request.app.state.reviews.current(
            None if decision == "all" else decision, reviewed_release, reviewer
        )
        out, items = read_reviews(
            live.cursor(), found, live.pointer.live_release, None if format == "csv" else page
        )
        if format == "csv":
            return Response(
                reviews_csv(items),
                media_type="text/csv",
                headers={"Content-Disposition": 'attachment; filename="reviews.csv"'},
            )
        return out

    @protected.get(
        "/portfolio/summary",
        tags=["Portfolio and fairness"],
        operation_id="portfolioSummary",
        response_model=PortfolioSummary,
        responses={**RELEASE_NOT_FOUND, **SERVING_UNAVAILABLE},
    )
    def portfolio_summary(
        live: Annotated[ServingRelease, Depends(get_live)],
        release: Annotated[str, Depends(get_release)],
        group_by: Literal["acq_year", "state", "msa", "servicer"] = "acq_year",
        acq_year: Annotated[int | None, Query(ge=2019)] = None,
        state: Annotated[str | None, Query(pattern="^[A-Z]{2}$")] = None,
        servicer: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
    ) -> PortfolioSummary:
        p = live.pointer
        return read_portfolio(live.cursor(), release, p.live_release, group_by, acq_year, state, servicer)

    @protected.get(
        "/fairness",
        tags=["Portfolio and fairness"],
        operation_id="fairnessReport",
        response_model=FairnessReport,
        response_model_exclude_unset=True,
        responses={**RELEASE_NOT_FOUND, **SERVING_UNAVAILABLE},
    )
    def fairness_report(
        live: Annotated[ServingRelease, Depends(get_live)],
        release: Annotated[str, Depends(get_release)],
        group_type: Literal["state", "hmda_minority", "hmda_age62"] = "hmda_minority",
    ) -> FairnessReport:
        return read_fairness(live.cursor(), release, live.pointer.live_release, group_type)

    @protected.get(
        "/fairness/metros",
        tags=["Portfolio and fairness"],
        operation_id="fairnessMetros",
        response_model=MetroDenialsReport,
        responses={**RELEASE_NOT_FOUND, **SERVING_UNAVAILABLE},
    )
    def fairness_metros(
        live: Annotated[ServingRelease, Depends(get_live)],
        release: Annotated[str, Depends(get_release)],
    ) -> MetroDenialsReport:
        return read_metro_denials(live.cursor(), release)

    @protected.post(
        "/serving/reload",
        tags=["Releases and model"],
        operation_id="reloadServing",
        response_model=ServingReload,
        responses={
            401: {"model": Error, "description": "Missing or wrong X-API-Key"},
            503: {
                "model": Error,
                "description": "The pointer or the file it names could not be loaded; "
                "the API keeps the release it had",
            },
        },
    )
    def reload_serving(request: Request) -> ServingReload:
        """Read serving/current.json now instead of at the next refresh. export_serving calls it after
        it writes the pointer, so the API serves a new file as soon as the pipeline has one."""
        state: ServingState = request.app.state.serving
        changed = state.refresh()
        if state.last_error is not None or state.current is None:
            detail = state.last_error or "no serving file is loaded"
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail)
        pointer = state.current.pointer
        return ServingReload(changed=changed, live_release=pointer.live_release, sha256=pointer.sha256)

    # POST /ask and POST /explain (issue P3), with the operationIds in docs/api/openapi.yaml.
    protected.include_router(agent_router)
    app.include_router(protected)
    return app


app = create_app()
