"""LiteLLM gateway tests: config, fallback, structured output and the llm_calls log.

LiteLLM's ``mock_response`` stands in for the provider, so these run offline with no key, through the
real Router and the real success and failure callbacks.
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from types import SimpleNamespace

import litellm
import pytest

from loansight_ai.config import PACKAGE_ROOT, Settings
from loansight_ai.llm.gateway import LLMGateway, LLMUnavailable, build_router_spec, load_llm_config
from loansight_ai.schemas import RouteDecision

ROUTE_JSON = '{"route": "analyst", "confidence": 0.9, "reason": "data question"}'
SMALL, LARGE = "groq/openai/gpt-oss-20b", "groq/openai/gpt-oss-120b"
SMALL_FALLBACK = "openrouter/google/gemma-4-26b-a4b-it:free"


def config(small: str = ROUTE_JSON, small_fallback: str = ROUTE_JSON) -> dict:
    return {
        "model_list": [
            {"model_name": "llm-small", "litellm_params": {"model": SMALL, "mock_response": small}},
            {"model_name": "llm-large", "litellm_params": {"model": LARGE, "mock_response": ROUTE_JSON}},
            {
                "model_name": "llm-small-fallback",
                "litellm_params": {"model": SMALL_FALLBACK, "mock_response": small_fallback},
            },
        ],
        "router_settings": {
            "timeout": 30,
            "num_retries": 0,
            "fallbacks": [{"llm-small": ["llm-small-fallback"]}],
        },
    }


def gateway(tmp_path: Path, cfg: dict, cache: bool = False) -> LLMGateway:
    s = Settings(
        var_dir=tmp_path, llm_cache_enabled=cache, groq_api_key="test-key", openrouter_api_key="test-key"
    )
    return LLMGateway(s, config=cfg)


async def route(g: LLMGateway, trace_id: str, user: str = "default rate by state") -> RouteDecision:
    return await g.complete_json(
        "llm-small",
        "Route the question.",
        user,
        RouteDecision,
        agent="router",
        node="route",
        trace_id=trace_id,
    )


# ------------------------------------------------------------------------------ llm_config.yaml
def test_shipped_config_matches_the_design():
    cfg = load_llm_config(PACKAGE_ROOT / "llm" / "llm_config.yaml")
    models = {d["model_name"]: d["litellm_params"]["model"] for d in cfg["model_list"]}
    assert set(models) == {"llm-small", "llm-large", "llm-small-fallback", "llm-large-fallback", "llm-judge"}
    assert models["llm-small"].startswith("groq/")
    assert models["llm-large"].startswith("groq/")
    # The eval's judge: free, and another model family than the explainer's, so it doesn't grade itself.
    assert models["llm-judge"].startswith("groq/")
    assert "gpt-oss" not in models["llm-judge"]
    assert all(models[f"{a}-fallback"].startswith("openrouter/") for a in ("llm-small", "llm-large"))
    assert all(m.endswith(":free") for name, m in models.items() if name.endswith("-fallback"))
    assert all("api_key" not in d["litellm_params"] for d in cfg["model_list"])  # keys come from the env
    assert all(d["litellm_params"].get("rpm") for d in cfg["model_list"])  # a request limit on every key
    rs = cfg["router_settings"]
    assert (rs["timeout"], rs["num_retries"]) == (30, 2)
    assert rs["routing_strategy"] == "usage-based-routing-v2"  # the strategy that enforces rpm and tpm
    assert rs["retry_policy"] == {"RateLimitErrorRetries": 0}  # at a limit: fall back, don't wait a minute
    assert rs["fallbacks"] == [{"llm-small": ["llm-small-fallback"]}, {"llm-large": ["llm-large-fallback"]}]


def test_deployments_without_a_key_are_skipped():
    cfg = load_llm_config(PACKAGE_ROOT / "llm" / "llm_config.yaml")

    _, fallbacks, targets = build_router_spec(cfg, {"groq": "k", "openrouter": "k"}.get)
    assert targets["llm-large"] == "llm-large"
    assert {"llm-large": ["llm-large-fallback"]} in fallbacks

    model_list, fallbacks, targets = build_router_spec(cfg, {"groq": "k"}.get)
    assert {d["model_name"] for d in model_list} == {"llm-small", "llm-large", "llm-judge"}
    assert not fallbacks
    assert all(d["litellm_params"]["api_key"] == "k" for d in model_list)

    _, _, targets = build_router_spec(cfg, {"openrouter": "k"}.get)
    assert targets["llm-large"] == "llm-large-fallback"  # no Groq key: the alias goes to its fallback

    model_list, _, targets = build_router_spec(cfg, lambda _provider: None)
    assert not model_list
    assert targets["llm-small"] is None


async def test_no_key_means_unavailable(tmp_path):
    s = Settings(var_dir=tmp_path, groq_api_key=None, openrouter_api_key=None)
    cfg = {"model_list": [{"model_name": "llm-small", "litellm_params": {"model": "nokeyprovider/x"}}]}
    g = LLMGateway(s, config=cfg)
    assert not g.available
    with pytest.raises(LLMUnavailable):
        await route(g, "t-none")


# ------------------------------------------------------------------------------ llm_calls
async def test_every_call_is_logged_with_tokens_and_cost(tmp_path):
    g = gateway(tmp_path, config())
    out = await route(g, "t-ok")
    assert out.route == "analyst"
    [row] = g.store.calls("t-ok")
    assert row["agent"] == "router"
    assert row["node"] == "route"
    assert row["alias"] == "llm-small"
    assert row["provider"] == "groq"
    assert row["model"] == SMALL
    assert row["input_tokens"] > 0
    assert row["output_tokens"] > 0
    assert row["cost_usd"] > 0  # LiteLLM's price table (list price; Groq's free tier bills nothing)
    assert row["latency_ms"] >= 0
    assert row["request_id"]
    assert row["ts"]
    assert (row["status"], row["cache_hit"], row["error"]) == ("ok", 0, None)
    usage = g.store.usage_by_trace("t-ok")
    assert usage["llm_calls"] == 1
    assert usage["prompt_tokens"] == row["input_tokens"]
    assert usage["completion_tokens"] == row["output_tokens"]
    assert usage["cost_usd"] == pytest.approx(row["cost_usd"], abs=1e-6)
    assert usage["models"] == [SMALL]


async def test_every_call_is_also_one_json_line_on_stdout(tmp_path, caplog):
    import json

    g = gateway(tmp_path, config())
    with caplog.at_level("INFO", logger="loansight_ai.llm.gateway"):
        await route(g, "t-stdout")
    [row] = g.store.calls("t-stdout")
    [line] = [r.getMessage() for r in caplog.records if r.getMessage().startswith('{"llm_call"')]
    logged = json.loads(line)["llm_call"]
    assert "request_id" not in logged  # the row's id is not repeated on stdout
    assert logged["trace_id"] == "t-stdout"
    assert logged["agent"] == "router"
    assert logged["model"] == SMALL
    assert logged["input_tokens"] == row["input_tokens"]
    assert logged["latency_ms"] == row["latency_ms"]
    assert logged["status"] == "ok"


async def test_failure_and_fallback_are_both_logged(tmp_path):
    g = gateway(tmp_path, config(small="litellm.RateLimitError"))
    out = await route(g, "t-fb")
    assert out.route == "analyst"
    failed, served = g.store.calls("t-fb")
    assert (failed["alias"], failed["provider"], failed["status"]) == ("llm-small", "groq", "error")
    assert "RateLimitError" in failed["error"]
    assert (served["alias"], served["provider"], served["status"]) == (
        "llm-small-fallback",
        "openrouter",
        "ok",
    )
    assert served["model"] == SMALL_FALLBACK
    assert served["cost_usd"] == 0  # free model
    assert served["agent"] == failed["agent"] == "router"


async def test_all_deployments_failing_raises_and_is_logged(tmp_path):
    g = gateway(
        tmp_path, config(small="litellm.InternalServerError", small_fallback="litellm.RateLimitError")
    )
    with pytest.raises(LLMUnavailable):
        await route(g, "t-down")
    rows = g.store.calls("t-down")
    assert [r["status"] for r in rows] == ["error", "error"]
    assert [r["provider"] for r in rows] == ["groq", "openrouter"]


async def test_invalid_output_is_sent_back_once(tmp_path):
    g = gateway(tmp_path, config(small="this is not json"))
    with pytest.raises(LLMUnavailable, match="after repair"):
        await route(g, "t-bad")
    assert [r["node"] for r in g.store.calls("t-bad")] == ["route", "route:repair"]


async def test_cache_hit_is_logged_without_tokens(tmp_path):
    g = gateway(tmp_path, config(), cache=True)
    await route(g, "t-c1")
    await route(g, "t-c2")  # same alias, prompts and schema: served from the cache
    [hit] = g.store.calls("t-c2")
    assert (hit["cache_hit"], hit["alias"], hit["agent"], hit["input_tokens"]) == (
        1,
        "llm-small",
        "router",
        None,
    )
    assert g.store.usage_by_trace("t-c2")["cache_hits"] == 1
    await route(g, "t-c3", user="a different question")
    assert g.store.calls("t-c3")[0]["cache_hit"] == 0


async def test_cache_is_kept_apart_per_model(tmp_path):
    await route(gateway(tmp_path, config(), cache=True), "t-m1")
    cfg = config()
    cfg["model_list"][0]["litellm_params"]["model"] = "groq/another-model"
    g = gateway(tmp_path, cfg, cache=True)  # same cache file, new model behind llm-small
    await route(g, "t-m2")
    assert g.store.calls("t-m2")[0]["cache_hit"] == 0


async def test_a_deployment_at_its_rpm_limit_hands_over_to_the_fallback(tmp_path):
    cfg = config()
    cfg["model_list"][0]["litellm_params"]["rpm"] = 1
    cfg["router_settings"]["routing_strategy"] = "usage-based-routing-v2"
    g = gateway(tmp_path, cfg)
    await route(g, "t-r1")
    await route(g, "t-r2")  # same minute: llm-small is at its limit
    assert [c["model"] for c in g.store.calls("t-r1")] == [SMALL]
    assert [c["model"] for c in g.store.calls("t-r2")] == [SMALL_FALLBACK]


async def test_at_its_limit_with_no_fallback_a_call_fails_at_once(tmp_path):
    """Issue P3: without the retry policy the router waits about 60 seconds for the limit to reset."""
    cfg = config()
    cfg["model_list"] = [cfg["model_list"][0]]  # llm-small only, no fallback
    # Its own model: LiteLLM counts usage per deployment across routers, and other tests use SMALL.
    cfg["model_list"][0]["litellm_params"] |= {"model": "groq/limit-test", "rpm": 1}
    cfg["router_settings"] |= {
        "routing_strategy": "usage-based-routing-v2",
        "num_retries": 2,  # as shipped: other errors are still retried
        "retry_policy": {"RateLimitErrorRetries": 0},
        "fallbacks": [],
    }
    g = gateway(tmp_path, cfg)
    await route(g, "t-r1")
    started = time.perf_counter()
    with pytest.raises(LLMUnavailable):
        await route(g, "t-r2")
    assert time.perf_counter() - started < 5


async def test_schema_output_rejected_falls_back_to_json_mode(tmp_path, monkeypatch):
    g = gateway(tmp_path, config())
    seen = []

    async def acompletion(**kwargs):
        seen.append(kwargs["response_format"])
        if kwargs["response_format"] is RouteDecision:
            raise litellm.BadRequestError("response_format json_schema not supported", "m", "openrouter")
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=ROUTE_JSON))])

    monkeypatch.setattr(g.router, "acompletion", acompletion)
    assert (await route(g, "t-json")).route == "analyst"
    assert seen == [RouteDecision, {"type": "json_object"}]


def test_prototype_llm_calls_table_is_kept_aside(tmp_path):
    import sqlite3

    db = tmp_path / "logs" / "llm.sqlite"
    db.parent.mkdir()
    with sqlite3.connect(db) as con:
        con.execute("CREATE TABLE llm_calls (ts TEXT, node TEXT, role TEXT)")
    g = gateway(tmp_path, config())
    g.store.log(trace_id="t", agent="router", status="ok")
    with sqlite3.connect(db) as con:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"llm_calls", "llm_calls_prototype"} <= tables


# ------------------------------------------------------------------------------ one gateway
def test_no_code_calls_a_provider_sdk_directly():
    sdk = re.compile(r"^\s*(import|from)\s+(openai|anthropic|groq|cohere|mistralai|google\.genai)\b", re.M)
    offenders = [str(p) for p in PACKAGE_ROOT.rglob("*.py") if sdk.search(p.read_text())]
    assert offenders == []
