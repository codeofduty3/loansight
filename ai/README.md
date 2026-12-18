# `ai/`: LLM gateway, MCP server, RAG, agents, guardrails, LLM evaluation

**Owner:** Kahan · **Package:** `loansight_ai`

The prototype from `kahan/ai-service`, moved here as-is in issue S4. The issues below turn it into the final
design: the LLM layer in proposal Section 5.5 and the guardrails in Section 5.6, at the
[`proposal-submission`](https://github.com/codeofduty3/loansight/tree/proposal-submission/docs/proposal) tag.
As-built docs go in [`docs/agents.md`](../docs/agents.md) and the LLM sections of
[`docs/evaluation.md`](../docs/evaluation.md). The prototype's full technical spec is [`SPEC.md`](SPEC.md).

| Issue | What changes |
|---|---|
| A1 ✅ | Every LLM call through a LiteLLM Router ([`llm_config.yaml`](loansight_ai/llm/llm_config.yaml)), logged to `llm_calls`; `score_loan`, `/score` and `models/` removed (scores come from the pipeline) |
| A2 ✅ | MCP tools read the serving file through `common/` (`ServingPointer`, `SERVING_TABLES`); `get_loan` returns the loan's tier, its place in the tier and what orders it (rule or model), the stored probability and drivers when a model scored it, and its 36-month history; prototype data builders removed |
| A3 ✅ | `/ask` and `/explain` return the models in `responses.py`, which match `docs/api/openapi.yaml`; both take a `release`; when every provider fails, `/explain` returns the template explanation built from the loan's facts (`grounded: null`); a question about one loan without its ID gets a reply asking for it |
| A4 ✅ | The guidance index adds the Servicing Guide and the loan performance glossary (one chunk per field), written to `rag/{corpus_version}/`; `rag_refresh()` re-downloads the guides and re-embeds only changed passages, for Airflow; the Risk Explainer searches by the loan's tier, then by its drivers |
| A5 ✅ | A test for every guardrail, and a tone check at no extra LLM call; the response cache keyed by the models behind each alias and the serving file's SHA-256; prompts with their static part first; request limits per provider key in `llm_config.yaml`; [`docs/agents.md`](../docs/agents.md) written |
| A6 ✅ | Golden set of 50 (28 with reference SQL, 22 vague), red-team set of 25 in four attack types, a live Risk Explainer check; `run_eval` records and replays the LLM replies, and `.github/workflows/llm-eval.yml` replays them on PRs that change anything the replay runs, and fails when it doesn't reproduce the recorded results ([`docs/evaluation.md`](../docs/evaluation.md#portfolio-analyst-golden-set)) |
| A7, A8 | Risk Explainer rubric with an LLM judge; provider comparison |
| P3 | The agents behind `/ask` and `/explain` in `api/` |

## Layout

| Module | What it does |
|---|---|
| `mcp_server/` | MCP server `loansight-data` (stdio): `list_tables`, `describe_table`, `schema_overview`, `run_sql`, `get_loan`, `search_guidance`, on the read-only serving file that `serving/current.json` names; tables and columns from `common/`; every call audited. Described in [`docs/agents.md` MCP tools](../docs/agents.md#mcp-tools) |
| `guardrails/` | `sql_validator.py` (sqlglot: one `SELECT`, allowlisted tables, `LIMIT`), input screen (injection, protected characteristics), grounding and output checks |
| `agents/` | LangGraph graph: router, Portfolio Analyst (question → SQL → grounded answer), Risk Explainer (a loan ID → its stored score and drivers + guidance → explanation); MCP data client |
| `rag/` | Guidance corpus (`corpus.yaml`: Selling Guide and Servicing Guide sections, and the loan performance glossary PDF, one chunk per field), chunking, fastembed `bge-small-en-v1.5` embeddings with a content-hash cache, exact cosine search |
| `llm/` | LiteLLM Router gateway: aliases `llm-small` and `llm-large` from `llm_config.yaml` (timeout, retries, fallback), Pydantic output with one repair, response cache, and the callback that writes every call to `llm_calls` |
| `responses.py` | Request and response bodies of `/ask` and `/explain`, one class per schema in [`docs/api/openapi.yaml`](../docs/api/openapi.yaml); `tests/test_responses.py` fails when a class and the spec differ. An optional field the spec doesn't allow to be null is left out of the JSON when it has no value |
| `schemas.py` | The LLM's structured outputs (`RouteDecision`, `SQLPlan`, `Narrative`, `RiskExplanation`) and the MCP tool results; never returned to the app as they are |
| `eval/` | Golden and red-team sets and their runner |
| `api/` | `routes.py`: `POST /ask` and `POST /explain` (`router`), which the API in [`api/`](../api/README.md) mounts behind `X-API-Key`; `/health` and `/ai/graph` (`ops_router`) for this package's own service. `service.py`: `AIService`, which holds the gateway, the MCP client and the agents |

SQL reaches data only after two checks: the sqlglot validator, then a DuckDB connection opened read-only with
external access, extension autoloading and configuration changes turned off, memory and thread caps, and a
per-query timeout.

## Run

The agents read the serving file that `LOANSIGHT_SERVING_POINTER` names; the default is the S2 fixture,
`tests/fixtures/serving/current.json`. Its `.duckdb` holds real loans, so it isn't in Git: `make fixture-pull`
downloads it, with AWS access to the DVC remote ([`tests/fixtures/README.md`](../tests/fixtures/README.md)).
The tests don't need it: they build a small serving file from the `common/` schemas
([`tests/serving_fake.py`](tests/serving_fake.py)), and [`tests/test_fixture.py`](tests/test_fixture.py)
runs on the real fixture only when it has been pulled.

```bash
make test-ai                         # installs ai/.venv (with common/) on first run, then pytest (no network, no LLM key)

cp ai/.env.example ai/.env           # add OPENAI_API_KEY (and optionally GROQ_API_KEY, OPENROUTER_API_KEY) for live runs
cd ai && .venv/bin/python -m loansight_ai.eval.run_eval --set redteam
```

Generated data (`var/`: guidance index, logs, `llm_calls`) and `.env` stay out of Git. The Docker image builds from the repo root: `docker build -f ai/Dockerfile -t loansight-ai .`
