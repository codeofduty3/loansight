# LoanSight AI service (`code/ai`)

Default-risk model, MCP data server, Selling Guide RAG, LangGraph agents (Portfolio Analyst and
Risk Explainer), guardrails, and the FastAPI routes `/score`, `/explain`, `/ask`, `/health`.

**Full technical specification (PoC + final design, Airflow pipeline, MCP, agents, RAG, deployment):**
[`docs/ai_technical_specification.md`](../../docs/ai_technical_specification.md)

## Architecture

```
gold/loan_features (C1) ──► models.train ──► models/{version}/model.json (C2, JSON, no pickle)
                         └► models.score_batch ──► gold/loan_scores (C3)
                                   └► data.build_snapshot ──► serving/loansight_{data_version}.duckdb
Selling Guide (11 sections) ──► rag.ingest ──► rag/corpus_{version}/ (chunks + embeddings)

FastAPI (api.routes)
  /score    ─► model (in-process, no LLM)
  /ask      ─► LangGraph: guard_input → route → plan_sql ⇄ run_sql → narrate ⇄ check_narrative
  /explain  ─► LangGraph: score → retrieve → explain ⇄ check_explanation
                   │ every data read
                   ▼
  MCP server "loansight-data" (stdio subprocess): list_tables, describe_table, schema_overview,
  run_sql, get_loan, score_loan, search_guidance — read-only DuckDB snapshot + model + index,
  every call audited to logs/tool_calls.jsonl
```

The diagram generated from the code is served at `GET /ai/graph` (Mermaid).

### How agents obtain data

Agents never open files or database connections. Every read is an MCP tool call:

| Tool | Reads | Returns |
|---|---|---|
| `schema_overview` / `list_tables` / `describe_table` | `table_catalog`, `data_dictionary` in the snapshot | Tables, columns, types, descriptions, coded values |
| `run_sql(sql)` | `loan_features`, `loan_scores`, `vintage_summary` (+ `hmda_context` when present) | ≤ 1,000 rows or a structured error the agent can fix |
| `get_loan(loan_id)` | `loan_features` ⋈ `loan_scores` + model | Profile, outcome, PD, decile, top 5 drivers |
| `score_loan(profile)` | Model artifact matching the snapshot | PD, decile, drivers |
| `search_guidance(query, k, topics)` | Guidance index | Selling Guide chunks with ids and URLs |

### SQL safety (two layers)

1. `guardrails/sql_validator.py` (sqlglot AST): one SELECT only; no DDL/DML/PRAGMA/SET/ATTACH/COPY/INSTALL;
   no table functions or file paths; unqualified allowlisted tables only; denylisted functions; LIMIT enforced.
2. `mcp_server/engine.py`: DuckDB opened `read_only`, `enable_external_access=false`, extension autoload
   off, `lock_configuration=true`, memory/thread caps, per-query timeout via `interrupt()`.

28 attack cases in `tests/test_sql_validator.py`, all rejected.

### Guardrails

| Stage | Check |
|---|---|
| Input | Length, normalization, prompt-injection patterns, protected-characteristic requests (refused before any LLM call) |
| Router | Out-of-scope refusal; deterministic rules first (loan id, profile cues) to save tokens |
| SQL | Two-layer gate above; up to 3 attempts with the error fed back |
| Output | Every number must appear in the evidence (rows / score / drivers / passages); citations must be retrieved ids; no credit-decision language; no protected-characteristic language; 1 rewrite, then a deterministic fallback |

### Model (dependent and independent variables)

- **y** = `default_flag`: 90+ days delinquent outside forbearance, or a default zero-balance code (02, 03, 09, 15),
  within 36 months of first payment. Population: `in_conditional_pop` (primary).
- **X** = 8 numeric (`orig_interest_rate`, `orig_upb`, `orig_loan_term`, `credit_score`, `orig_ltv`, `dti`,
  `num_units`, `mi_pct`) + 8 categorical one-hot (`first_time_homebuyer`, `loan_purpose`, `property_type`,
  `occupancy_status`, `channel`, `amortization_type`, `prepayment_penalty`, `special_eligibility_program`).
- Median imputation → standardization → L2 logistic regression; out-of-time split; Platt calibration on a
  held-out vintage; risk deciles from the calibration set. Drivers = coefficient × standardized value
  (sums exactly to the logit; unit-tested).
- Promotion rule (fixed in advance): challenger AUC ≥ champion AUC − 0.001 and calibrated Brier ≤ champion's.

### Refresh

| Event | Tasks (Airflow) | Effect |
|---|---|---|
| New gold partition | `score_batch --quarters Q` → `build_snapshot` | New `data_version`; the MCP server and `/score` hot-swap on the next request |
| Vintage reaches 36 months | `train` (challenger) → promotion rule → `score_batch` (all) → `build_snapshot` | New champion only if the rule passes |
| Weekly | `rag.ingest` | Re-embeds only changed chunks; unchanged corpus is a no-op |

## Run it

```bash
cd code/ai
uv venv --python 3.11 .venv && uv pip install --python .venv/bin/python -e ".[dev]"
cp .env.example .env          # add GROQ_API_KEY and/or OPENROUTER_API_KEY

# Real data (needs FNMA_CLIENT_ID / FNMA_CLIENT_SECRET): 20% samples into ~/fannie_raw
bash ../../data-prototyping/scripts/sample_quarters.sh 2019:Q1 2020:Q1
#   ... or from manually downloaded quarter files (no API):
#   .venv/bin/python -m loansight_ai.data.sample_local ~/Downloads/2019Q1.zip ~/Downloads/2020Q1.zip
.venv/bin/python -m loansight_ai.data.build_gold --quarters 2019Q1 2020Q1
#   ... or synthetic data for development:
#   .venv/bin/python -m loansight_ai.data.synthetic --quarters 2019Q1 2020Q1 --out var/raw_synth
#   .venv/bin/python -m loansight_ai.data.build_gold --quarters 2019Q1 2020Q1 --raw-dir var/raw_synth

.venv/bin/python -m loansight_ai.models.train --train-quarters 2019Q1 --test-quarters 2020Q1
.venv/bin/python -m loansight_ai.models.score_batch
.venv/bin/python -m loansight_ai.data.build_snapshot
.venv/bin/python -m loansight_ai.rag.ingest

.venv/bin/uvicorn loansight_ai.api.app:app --port 8000
# Docker: docker build -t loansight-ai . && docker run -p 8000:8000 --env-file .env -v "$PWD/var:/app/var" loansight-ai
```

```bash
curl -s localhost:8000/score -H 'content-type: application/json' \
  -d '{"credit_score":640,"orig_ltv":95,"dti":45,"orig_interest_rate":6.5,"orig_upb":300000,"loan_purpose":"C"}'
curl -s localhost:8000/ask -H 'content-type: application/json' -d '{"question":"Default rate by quarter?"}'
```

## Demo UI

Streamlit app for the TA and professor: [`code/app`](../app/README.md).

## Tests

```bash
.venv/bin/python -m pytest -q      # label edge cases, model math, SQL red team, guardrails, agents, API, MCP stdio
```

## Integrating into the main FastAPI app

```python
from loansight_ai.api.routes import router, ai_lifespan
app = FastAPI(lifespan=ai_lifespan)
app.include_router(router)
```
