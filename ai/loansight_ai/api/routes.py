"""AI endpoints: ``router`` holds POST /ask and POST /explain, as ``docs/api/openapi.yaml`` specifies them;
the API (``api/``, issue P3) mounts it on its protected router. ``ops_router`` holds GET /health and
GET /ai/graph for this package's own service (``create_app``), which runs the agents without the API.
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

from loansight_ai.agents.graph import citations, flag_explanation
from loansight_ai.api.service import AIService
from loansight_ai.config import get_settings
from loansight_ai.responses import AskRequest, AskResponse, ExplainRequest, ExplainResponse, Usage

log = logging.getLogger("loansight.api")
router = APIRouter(tags=["Agents"])
ops_router = APIRouter(tags=["ops"])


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


def _needs_review(s: dict) -> bool | None:
    """``needs_review`` (openapi.yaml): the LLM that wrote the answer graded it low-confidence, in the same
    call. None when no LLM answer is shown (a template, the rows alone, a refusal)."""
    return None if s.get("confidence") is None else s["confidence"] == "low"


async def _run_agent(svc: AIService, coro):
    async with svc.agent_slots:
        return await asyncio.wait_for(coro, svc.s.agent_timeout_s)


# ------------------------------------------------------------------------------ /ask
@router.post("/ask", response_model=AskResponse, operation_id="ask")
async def ask(body: AskRequest, request: Request, response: Response) -> AskResponse:
    """The router sends the question to the Portfolio Analyst (question -> SQL -> grounded answer) or the
    Risk Explainer. ``history`` gives the earlier turns, so a follow-up can refer to them. Always one
    AskResponse; ``status`` says what happened."""
    svc, tid, t0 = _svc(request), _trace(), time.perf_counter()
    response.headers["X-Trace-Id"] = tid
    release = body.release or svc.snapshot_pointer().live_release
    confirmed = bool(body.confirm_token) and svc.confirmed(body.confirm_token, body.question, release)
    warnings = (
        ["confirm_token is invalid or expired, or was issued for another question"]
        if body.confirm_token and not confirmed
        else []
    )
    try:
        s = await _run_agent(
            svc,
            svc.agents.ask(
                body.question,
                tid,
                release=body.release,
                confirmed=confirmed,
                history=[t.model_dump() for t in body.history],
            ),
        )
    except TimeoutError:
        ms = _log("/ask", tid, t0, status="error", error="timeout")
        usage = svc.usage(tid)
        return AskResponse(
            trace_id=tid,
            status="error",
            release=release,
            answer="The request timed out. Please try again.",
            grounded=None,
            fallback_used=False,
            warnings=warnings,
            usage=Usage(**usage) if usage else None,
            tool_calls=svc.tool_calls(tid),
            latency_ms=ms,
        )

    r = s.get("sql_result") or {}
    needs_confirmation = s.get("status") == "needs_confirmation"
    answer = s.get("answer", "")
    explanation = flag_explanation(s) if s.get("explanation") else None
    if explanation:  # routed to the Risk Explainer: render its explanation as text
        answer = explanation.narrative + "".join(
            f"\n- {d.explanation}" for d in explanation.driver_explanations
        )
    ms = _log("/ask", tid, t0, status=s.get("status"), route=s.get("route"), grounded=s.get("grounded"))
    usage = svc.usage(tid)
    return AskResponse(
        trace_id=tid,
        status=s.get("status", "error"),
        release=s.get("release") or release,
        data_version=s.get("data_version"),
        answer=answer,
        grounded=s.get("grounded"),
        fallback_used=s.get("fallback_used", False),
        confidence=s.get("confidence"),
        needs_review=_needs_review(s),
        warnings=[*warnings, *s.get("warnings", [])],
        usage=Usage(**usage) if usage else None,
        tool_calls=svc.tool_calls(tid),
        latency_ms=ms,
        route=s.get("route"),
        sql=r.get("sql_executed"),
        columns=r.get("columns", []),
        rows=r.get("rows", []),
        row_count=r.get("row_count"),
        truncated=r.get("truncated"),
        explanation=explanation,
        citations=citations(s) if explanation else [],
        estimated_rows=s.get("estimated_rows"),
        confirm_token=svc.confirm_token(body.question, release) if needs_confirmation else None,
    )


# ------------------------------------------------------------------------------ /explain
# get_loan errors that mean the loan can't be explained at that release: 404 in openapi.yaml
NOT_EXPLAINABLE = ("not_found", "not_listed", "release_not_served")


@router.post("/explain", response_model=ExplainResponse, operation_id="explainLoan")
async def explain(body: ExplainRequest, request: Request, response: Response) -> ExplainResponse:
    """Risk Explainer: why a loan is on the payment-trouble list, explained with guide citations.
    An answered explanation is kept for the loan, release and serving file: asking again returns it
    without a model call."""
    svc, tid, t0 = _svc(request), _trace(), time.perf_counter()
    response.headers["X-Trace-Id"] = tid
    key = svc.explain_key(body.loan_id, body.release)
    if (hit := svc.explain_cached(key)) is not None:
        ms = _log("/explain", tid, t0, status=hit["status"], cache="hit")
        # No model call: the usage says the answer came from a cache, at no cost
        served = {"llm_calls": 0, "cache_hits": 1, "cost_usd": 0.0}
        no_tools: list[dict] = []  # the cached answer's calls were made for the first request, not this one
        return ExplainResponse.model_validate(
            hit | {"trace_id": tid, "latency_ms": ms, "usage": served, "tool_calls": no_tools}
        )
    try:
        s = await _run_agent(svc, svc.agents.explain(tid, loan_id=body.loan_id, release=body.release))
    except TimeoutError:
        # openapi.yaml: when the narrative can't be generated the answer is still 200, the template
        # explanation built from the loan's facts alone.
        timed_out = f"the explanation took longer than {svc.s.agent_timeout_s:g} seconds"
        s = await svc.agents.template_explanation(tid, body.loan_id, body.release, timed_out)
    if s.get("lookup_error") in NOT_EXPLAINABLE:
        _log("/explain", tid, t0, status="not_found", error=s["lookup_error"])
        raise HTTPException(404, s["answer"])
    if not s.get("explanation"):
        _log("/explain", tid, t0, status="error", error=s.get("answer"))
        raise HTTPException(500, s.get("answer") or "The loan could not be explained.")

    cited = citations(s)
    ms = _log("/explain", tid, t0, status=s["status"], grounded=s.get("grounded"), citations=len(cited))
    usage = svc.usage(tid)
    out = ExplainResponse(
        trace_id=tid,
        status=s["status"],
        release=s["release"],
        data_version=s.get("data_version"),
        answer=s["answer"],
        grounded=s.get("grounded"),
        fallback_used=s.get("fallback_used", False),
        confidence=s.get("confidence"),
        needs_review=_needs_review(s),
        warnings=s.get("warnings", []),
        usage=Usage(**usage) if usage else None,
        tool_calls=svc.tool_calls(tid),
        latency_ms=ms,
        explanation=flag_explanation(s),
        citations=cited,
    )
    if out.status == "answered":  # a fallback (the model was down, or its answer failed checks) is not kept
        svc.explain_store(
            key, out.model_dump(mode="json", exclude={"trace_id", "latency_ms", "usage", "tool_calls"})
        )
    return out


# ------------------------------------------------------------------------------ ops
@ops_router.get("/health")
async def health(request: Request) -> dict[str, Any]:
    svc = _svc(request)
    out: dict[str, Any] = {"status": "ok"}
    try:
        ptr = svc.snapshot_pointer()
        out |= {
            "data_version": ptr.sha256,
            "model_version": ptr.model_version,
            "live_release": ptr.live_release,
            "served_releases": ptr.served_releases,
        }
    except (OSError, ValueError) as e:  # pointer missing, unreadable or invalid
        out |= {"status": "degraded", "snapshot_error": str(e)}
    tables = await svc.data.call("list_tables")
    out["mcp"] = "ok" if tables.get("ok") else f"error: {tables.get('error_code')}"
    rag = svc.s.rag_dir / "current.json"
    out["guidance_corpus"] = json.loads(rag.read_text())["corpus_version"] if rag.exists() else None
    out["llm_providers"] = list(getattr(svc.gateway, "providers", []))
    if out["mcp"] != "ok" or not out["llm_providers"]:
        out["status"] = "degraded"
    return out


@ops_router.get("/ai/graph", response_class=PlainTextResponse)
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
        description="Portfolio Analyst and Risk Explainer agents.",
    )
    app.include_router(router)
    app.include_router(ops_router)
    return app
