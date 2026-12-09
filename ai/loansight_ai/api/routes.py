"""AI endpoints (contract C4): POST /score, POST /explain, POST /ask, GET /health, GET /ai/graph.

Integration for the main app (Dany):
    from loansight_ai.api.routes import router, ai_lifespan
    app = FastAPI(lifespan=ai_lifespan)        # or call ai_lifespan inside your own lifespan
    app.include_router(router)
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from fastapi.responses import PlainTextResponse

from loansight_ai.api.service import AIService
from loansight_ai.config import get_settings
from loansight_ai.models.scoring import ProfileError, score_profile
from loansight_ai.schemas import (
    AskRequest,
    AskResponse,
    Citation,
    ExplainRequest,
    ExplainResponse,
    LoanProfile,
    RiskExplanation,
    ScoreResult,
)

log = logging.getLogger("loansight.api")
router = APIRouter()


@asynccontextmanager
async def ai_lifespan(app: FastAPI, service: AIService | None = None):
    svc = service or AIService(get_settings())
    await svc.start()
    app.state.ai = svc
    try:
        yield
    finally:
        await svc.close()


def _svc(request: Request) -> AIService:
    return request.app.state.ai


def _trace() -> str:
    return uuid.uuid4().hex[:16]


def _log(endpoint: str, trace_id: str, t0: float, **fields: Any) -> float:
    ms = round(1000 * (time.perf_counter() - t0), 1)
    log.info(
        json.dumps({"endpoint": endpoint, "trace_id": trace_id, "latency_ms": ms, **fields}, default=str)
    )
    return ms


async def _run_agent(svc: AIService, coro):
    async with svc.agent_slots:
        return await asyncio.wait_for(coro, svc.s.agent_timeout_s)


# ------------------------------------------------------------------------------ /score
@router.post("/score", response_model=ScoreResult, tags=["ai"])
async def score(profile: LoanProfile, request: Request, response: Response) -> ScoreResult:
    """Score an origination profile with the champion model. No LLM involved."""
    svc, tid, t0 = _svc(request), _trace(), time.perf_counter()
    response.headers["X-Trace-Id"] = tid
    try:
        result = score_profile(svc.models.get(), profile)
    except ProfileError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    _log("/score", tid, t0, pd=result.pd_calibrated, decile=result.risk_decile)
    return result


# ------------------------------------------------------------------------------ /ask
@router.post("/ask", response_model=AskResponse, tags=["ai"])
async def ask(body: AskRequest, request: Request, response: Response) -> AskResponse:
    """Portfolio Analyst (or Risk Explainer, if the router decides): question -> SQL -> grounded answer."""
    svc, tid, t0 = _svc(request), _trace(), time.perf_counter()
    response.headers["X-Trace-Id"] = tid
    try:
        s = await _run_agent(svc, svc.agents.ask(body.question, tid))
    except TimeoutError:
        ms = _log("/ask", tid, t0, status="error", error="timeout")
        return AskResponse(
            trace_id=tid,
            status="error",
            answer="The request timed out. Please try again.",
            latency_ms=ms,
            usage=svc.usage(tid),
        )

    r = s.get("sql_result") or {}
    answer = s.get("answer", "")
    if s.get("explanation"):  # routed to the Risk Explainer: render its explanation as text
        ex = RiskExplanation.model_validate(s["explanation"])
        answer = ex.summary + "".join(f"\n- {d.explanation}" for d in ex.drivers)
    ms = _log("/ask", tid, t0, status=s.get("status"), route=s.get("route"), grounded=s.get("grounded"))
    return AskResponse(
        trace_id=tid,
        status=s.get("status", "error"),
        route=s.get("route"),
        answer=answer,
        sql=r.get("sql_executed"),
        columns=r.get("columns", []),
        rows=r.get("rows", []),
        row_count=r.get("row_count", 0),
        truncated=r.get("truncated", False),
        grounded=s.get("grounded"),
        fallback_used=s.get("fallback_used", False),
        data_version=s.get("data_version"),
        warnings=s.get("warnings", []),
        usage=svc.usage(tid),
        latency_ms=ms,
    )


# ------------------------------------------------------------------------------ /explain
@router.post("/explain", response_model=ExplainResponse, tags=["ai"])
async def explain(body: ExplainRequest, request: Request, response: Response) -> ExplainResponse:
    """Risk Explainer: score + drivers + plain-English explanation with Selling Guide citations."""
    svc, tid, t0 = _svc(request), _trace(), time.perf_counter()
    response.headers["X-Trace-Id"] = tid
    profile = body.profile.model_dump(exclude_none=True) if body.profile else None
    try:
        s = await _run_agent(svc, svc.agents.explain(tid, profile=profile, loan_id=body.loan_id))
    except TimeoutError:
        ms = _log("/explain", tid, t0, status="error", error="timeout")
        return ExplainResponse(trace_id=tid, status="error", answer="The request timed out.", latency_ms=ms)

    sc = s.get("score")
    score_model = None
    if sc:
        score_model = ScoreResult(
            model_version=sc["model_version"],
            pd_calibrated=sc["pd_calibrated"],
            pd_raw=sc.get("pd_raw", sc["pd_calibrated"]),
            risk_decile=sc["risk_decile"],
            reference_base_rate=sc["reference_base_rate"],
            drivers=sc["drivers"],
            defaults_applied=sc.get("defaults_applied", {}),
        )
    ex = RiskExplanation.model_validate(s["explanation"]) if s.get("explanation") else None
    cited = {c for d in (ex.drivers if ex else []) for c in d.citation_ids}
    citations = [
        Citation(chunk_id=p["chunk_id"], section_id=p["section_id"], title=p["title"], url=p["url"])
        for p in s.get("passages", [])
        if p["chunk_id"] in cited
    ]
    ms = _log(
        "/explain", tid, t0, status=s.get("status"), grounded=s.get("grounded"), citations=len(citations)
    )
    return ExplainResponse(
        trace_id=tid,
        status=s.get("status", "error"),
        answer=s.get("answer", ""),
        score=score_model,
        loan=s.get("loan"),
        explanation=ex,
        citations=citations,
        grounded=s.get("grounded"),
        fallback_used=s.get("fallback_used", False),
        warnings=s.get("warnings", []),
        usage=svc.usage(tid),
        latency_ms=ms,
    )


# ------------------------------------------------------------------------------ ops
@router.get("/health", tags=["ops"])
async def health(request: Request) -> dict[str, Any]:
    svc = _svc(request)
    out: dict[str, Any] = {"status": "ok"}
    try:
        ptr = svc.models.pointer()
        out |= {
            "data_version": ptr["data_version"],
            "model_version": ptr["model_version"],
            "quarters": ptr.get("quarters"),
        }
    except (OSError, KeyError, ValueError) as e:  # pointer missing, unreadable or incomplete
        out |= {"status": "degraded", "snapshot_error": str(e)}
    tables = await svc.data.call("list_tables")
    out["mcp"] = "ok" if tables.get("ok") else f"error: {tables.get('error_code')}"
    rag = svc.s.rag_dir / "current.json"
    out["guidance_corpus"] = json.loads(rag.read_text())["corpus_version"] if rag.exists() else None
    out["llm_providers"] = [p.name for p in getattr(svc.gateway, "providers", [])]
    if out["mcp"] != "ok" or not out["llm_providers"]:
        out["status"] = "degraded"
    return out


@router.get("/ai/graph", response_class=PlainTextResponse, tags=["ops"])
async def graph(request: Request) -> str:
    """Mermaid diagram of the agent graph, generated from the code."""
    return _svc(request).agents.mermaid()


def create_app(service: AIService | None = None) -> FastAPI:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with ai_lifespan(app, service):
            yield

    app = FastAPI(
        title="LoanSight AI service",
        version="0.1.0",
        lifespan=lifespan,
        description="Default-risk scoring, Portfolio Analyst and Risk Explainer agents.",
    )
    app.include_router(router)
    return app
