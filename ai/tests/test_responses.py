"""The /ask and /explain bodies in loansight_ai.responses match docs/api/openapi.yaml (issue A3)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from pydantic import BaseModel, ValidationError

from loansight_ai import responses as r

SPEC_PATH = Path(__file__).resolve().parents[2] / "docs" / "api" / "openapi.yaml"
SCHEMAS = yaml.safe_load(SPEC_PATH.read_text())["components"]["schemas"]
# Spec schema name -> model. Every schema the two agent endpoints use.
MODELS: dict[str, type[BaseModel]] = {
    "Usage": r.Usage,
    "AgentEnvelope": r.AgentEnvelope,
    "Citation": r.Citation,
    "ExplainRequest": r.ExplainRequest,
    "Driver": r.Driver,
    "DriverExplanation": r.DriverExplanation,
    "FlagExplanation": r.FlagExplanation,
    "ExplainResponse": r.ExplainResponse,
    "AskTurn": r.AskTurn,
    "AskRequest": r.AskRequest,
    "AskResponse": r.AskResponse,
}
CONSTRAINTS = ("minLength", "maxLength", "minimum", "maximum", "maxItems", "pattern")


# ------------------------------------------------------------------------------ normalizing
def _resolve(node: dict, defs: dict) -> dict:
    """Follow a $ref (spec: '#/components/schemas/X'; pydantic: '#/$defs/X')."""
    while "$ref" in node:
        node = defs[node["$ref"].rsplit("/", 1)[-1]]
    return node


def _spec_object(node: dict) -> dict:
    """A spec schema with allOf merged into one object: its properties and required fields."""
    node = _resolve(node, SCHEMAS)
    props, required = dict(node.get("properties", {})), set(node.get("required", []))
    for part in node.get("allOf", []):
        sub = _spec_object(part)
        props |= sub["properties"]
        required |= sub["required"]
    return {"properties": props, "required": required}


def _field(node: dict, defs: dict) -> dict:
    """What a property allows: its types (null included), enum, constraints, and the schema its
    objects or array items refer to."""
    node = dict(node)
    alternatives = node.pop("anyOf", None) or node.pop("oneOf", None) or [node]
    out: dict = {"types": set(), "enum": None, "ref": None, "items_ref": None}
    for alt in alternatives:
        ref = alt.get("$ref")
        target = _resolve(alt, defs)
        if ref and ("properties" in target or "allOf" in target):  # an object schema: compare by name
            out["ref"] = ref.rsplit("/", 1)[-1]
            out["types"].add("object")
            continue
        types = target.get("type")
        if types is None and "enum" in target:
            types = ["string"]
        out["types"] |= set(types if isinstance(types, list) else [types])
        if "enum" in target:
            out["enum"] = sorted(v for v in target["enum"] if v is not None)
            if None in target["enum"]:
                out["types"].add("null")
        if "items" in target and "$ref" in target["items"]:
            out["items_ref"] = target["items"]["$ref"].rsplit("/", 1)[-1]
        for k in CONSTRAINTS:
            if k in target:
                out[k] = target[k]
    out["types"] -= {None}
    return out


def _model_object(model: type[BaseModel]) -> dict:
    schema = model.model_json_schema()
    defs = schema.get("$defs", {})
    props = {}
    omit = model.omitted_when_none()
    for name, node in schema["properties"].items():
        f = _field(node, defs)
        if name in omit:  # left out of the JSON when None, so never null in a response
            f["types"].discard("null")
        props[name] = f
    return {"properties": props, "required": set(schema.get("required", []))}


def _spec_fields(name: str) -> dict:
    spec = _spec_object(SCHEMAS[name])
    return {
        "properties": {k: _field(v, SCHEMAS) for k, v in spec["properties"].items()},
        "required": spec["required"],
    }


# ------------------------------------------------------------------------------ tests
@pytest.mark.parametrize("name", MODELS)
def test_model_has_the_spec_fields(name):
    spec, model = _spec_fields(name), _model_object(MODELS[name])
    assert set(model["properties"]) == set(spec["properties"]), name
    assert model["required"] == spec["required"], name


@pytest.mark.parametrize("name", MODELS)
def test_each_field_matches_the_spec(name):
    spec, model = _spec_fields(name), _model_object(MODELS[name])
    for field, want in spec["properties"].items():
        assert model["properties"][field] == want, f"{name}.{field}"


def test_every_agent_schema_in_the_spec_has_a_model():
    """A schema added to the spec for the agents fails here until it has a model."""
    agent_refs = set()
    for path in ("/ask", "/explain"):
        op = yaml.safe_load(SPEC_PATH.read_text())["paths"][path]["post"]
        body = op["requestBody"]["content"]["application/json"]["schema"]["$ref"]
        ok = op["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
        agent_refs |= {body.rsplit("/", 1)[-1], ok.rsplit("/", 1)[-1]}
    assert agent_refs <= set(MODELS)


# ------------------------------------------------------------------------------ behavior
FLAG = {
    "loan_id": "100000000001",
    "release": "2026-06",
    "data_as_of": "2026-06",
    "tier": 2,
    "reason": "30 days late now",
    "narrative": "Loan 100000000001 is 30 days late now, so it is in tier 2.",
    "template": True,
}


def _explain_response(**over) -> r.ExplainResponse:
    body = {
        "trace_id": "t-1",
        "status": "fallback",
        "release": "2026-06",
        "answer": FLAG["narrative"],
        "grounded": None,
        "fallback_used": True,
        "warnings": [],
        "tool_calls": [],
        "latency_ms": 12.5,
        "explanation": FLAG,
        "citations": [],
    } | over
    return r.ExplainResponse.model_validate(body)


def test_optional_fields_without_a_value_are_left_out_not_null():
    out = _explain_response().model_dump(mode="json")
    for name in ("data_version", "confidence", "needs_review", "usage"):
        assert name not in out
    assert "order_source" not in out["explanation"]
    assert out["grounded"] is None  # required and nullable: always present
    assert out["explanation"]["pd_calibrated"] is None  # nullable in the spec: kept as null


def test_optional_fields_with_a_value_are_kept():
    out = _explain_response(data_version="abc", confidence="low").model_dump(mode="json")
    assert (out["data_version"], out["confidence"]) == ("abc", "low")


def test_release_must_be_a_quarter_end_month():
    with pytest.raises(ValidationError):
        r.ExplainRequest(loan_id="100000000001", release="2026-05")
    assert r.ExplainRequest(loan_id="100000000001", release="2026-06").release == "2026-06"


def test_limits_from_the_spec_are_enforced():
    with pytest.raises(ValidationError):
        r.AskRequest(question="x" * 501)
    with pytest.raises(ValidationError):
        r.FlagExplanation.model_validate(FLAG | {"tier": 5})
    with pytest.raises(ValidationError):
        r.FlagExplanation.model_validate(
            FLAG | {"top_drivers": [{"feature": "dti", "contribution": 0.1}] * 4}
        )


def test_ask_history_is_a_bounded_list_of_strict_turns():
    turn = {"question": "tiers", "answer": "Tier 1 has 10 loans.", "release": "2026-06"}
    assert r.AskRequest(question="more", history=[turn] * r.MAX_HISTORY_TURNS).history[0].answer
    with pytest.raises(ValidationError):
        r.AskRequest(question="more", history=[turn] * (r.MAX_HISTORY_TURNS + 1))
    with pytest.raises(ValidationError):
        r.AskTurn.model_validate(turn | {"rows": [[1]]})
    assert r.AskRequest(question="a").model_dump(mode="json")["history"] == []


def test_requests_reject_unknown_fields():
    with pytest.raises(ValidationError):
        r.ExplainRequest.model_validate({"loan_id": "1", "profile": {"credit_score": 640}})
    with pytest.raises(ValidationError):
        r.AskRequest.model_validate({"question": "hi", "sql": "SELECT 1"})


def test_ask_response_without_sql_leaves_out_the_row_counts():
    out = r.AskResponse(
        trace_id="t-2",
        status="refused",
        release="2026-06",
        answer="I can't answer questions about borrowers' race.",
        grounded=None,
        fallback_used=False,
        warnings=[],
        tool_calls=[],
        latency_ms=3.0,
        route="guardrail",
    ).model_dump(mode="json")
    assert "row_count" not in out
    assert "truncated" not in out
    assert (out["route"], out["sql"], out["explanation"], out["rows"]) == ("guardrail", None, None, [])
