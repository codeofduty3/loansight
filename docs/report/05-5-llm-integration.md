[LoanSight report](../../README.md) › [Contents](README.md) › 5.5 LLM integration strategy

# 5.5 LLM integration strategy

**Agentic workflow (LangGraph)**

```mermaid
flowchart LR
    U["User request"] --> G1["guard_input<br/>(input guardrail)"]
    G1 --> R{"route<br/>(llm-small; a loan ID<br/>skips the LLM)"}
    R -->|"explainer"| E["Risk Explainer"]
    R -->|"analyst"| P["Portfolio Analyst"]
    R -->|"out_of_scope"| X["Polite refusal"]
    E --> T1["load_loan: get_loan via MCP"]
    E --> T2["retrieve: search_guidance (RAG) via MCP"]
    P --> T3["plan_sql (schema_overview via MCP)"]
    T3 --> V["SQL validator<br/>(inside run_sql)"]
    V -->|"valid"| T4["run_sql via MCP, then narrate"]
    V -->|"invalid, up to 3 attempts"| T3
    T1 & T2 & T4 --> G2["check_explanation / check_narrative<br/>schema + grounding"]
    G2 --> O["Response"]
    G2 -->|"confidence: low"| H["needs_review: true<br/>(flag for human review)"]
```

The graph is built in [`graph.py`](../../ai/loansight_ai/agents/graph.py) and drawn by `GET /ai/graph` in `ai/`'s own service. `/explain` enters at `load_loan`; `/ask` enters at `guard_input`.

## Where the agents run

Everything runs on the API EC2 instance. Each environment (staging and production) has its own API container, and the agents run inside it. The agents never read S3 or the raw files; they reach data only through the MCP server's read-only tools. No tool scores a loan: every score comes from the pipeline run and is stored with its model version.

```mermaid
flowchart LR
    B["Browser"] -->|HTTPS| C["Caddy"]
    subgraph EC2["API EC2 (t3.medium)"]
        C --> UI["Streamlit app<br/>(app-staging, app-production)"]
        UI -->|"Compose network"| F["FastAPI"]
        subgraph CT["API container (api-staging, api-production)"]
            F --> LG["LangGraph graph<br/>route · Risk Explainer · Portfolio Analyst"]
            LG -->|"MCP client (stdio)"| M["MCP server<br/>loansight-data"]
            M -->|"read-only"| DB[("loansight.duckdb<br/>list and summaries")]
            M --> VS[("Guide passages (307)<br/>chunks.parquet + embeddings.npy")]
            F --> SQ[("SQLite<br/>reviews, llm_calls, cache")]
        end
    end
    LG -->|"LiteLLM Router<br/>llm-small, llm-large"| GQ["OpenAI (default)<br/>Groq, then OpenRouter (fallbacks)"]
    S3[("S3 serving/ and rag/")] -.->|"pulled when the<br/>pointer changes"| DB & VS
```

- **FastAPI** receives `/explain` and `/ask` (both behind `X-API-Key`), runs the LangGraph graph, and writes every LLM call to `llm_calls` in SQLite. It copies the SQLite file to S3 after each review decision and nightly ([Backups and restore](../operations.md#backups-and-restore)). The API installs the `ai/` package in the same image, so the agents and the read endpoints share one container ([api/README.md](../../api/README.md)).
- **The MCP server** (`loansight-data`, Python MCP SDK) is started by the API as a child process on the first agent request and talks to it over stdio. It is the only code that opens the DuckDB file or the guidance index. The SQL validator lives inside it, so no agent prompt can get around it. Every tool call is written to `var/logs/tool_calls.jsonl` with its trace ID.
- **The data files** come from the pipeline. `export_serving` writes `serving/{release}/loansight.duckdb` and points `serving/staging.json` at it; `promote_serving` points `serving/production.json` at a promoted build. `rag_refresh` (a task of the `daily_run` DAG) writes the guide passages and their embeddings to `rag/{corpus_version}/`, then updates `rag/current.json`. The API reads its pointer at startup, every 15 minutes (`LOANSIGHT_SERVING_REFRESH_SECONDS`, 900) and on `POST /serving/reload`, downloads a new file to local disk, checks its size and SHA-256, and switches to it between requests ([Release switching](../../api/README.md#release-switching)). It reads `rag/current.json` on the same schedule and downloads a new index version ([Guidance index](../../api/README.md#guidance-index)).

## What data the agents can see

The agents read two kinds of data, both read-only. Neither contains names or addresses (Fannie Mae publishes none) or HMDA demographic data.

**1. The serving file** (`loansight.duckdb`, downloaded to the API instance's disk each release). It holds only what the pages need, so they load fast: the payment-trouble list, the rows for listed loans only, and summary tables, for every served release (March 2022 to the live release). The first full file, written by `risk-backfill-4` on Dec 15 2026, is 1.52 GB for 18 releases (2022-03 to 2026-06), and grows about 85 MB a release ([Serving file](../data.md#serving-file)). `loan_history` stores each loan-month once, so a loan that stays on the list for several releases does not repeat its history.

**Size check.** The API disk (29 GB) was 12 GB used (43%) with the 1.52 GB file loaded, and the API container used 561 MiB of its 1,536 MiB limit (Dec 15 2026). DuckDB reads only the pages a query needs, so the file does not have to fit in memory. The MCP server's DuckDB connection is capped at 256 MB and 2 threads ([API instance memory](../operations.md#api-instance-memory)).

Full column lists are in [Serving file](../data.md#serving-file).

| Table | One row per | Main columns |
|---|---|---|
| `watchlist` | payment-trouble loan × release | `rank`, `tier`, `rank_in_tier`, `order_source` (`rule` or `model`), `reason`, `previous_tier`, `previous_rank`, `change_since_previous`, `rule_rank_in_tier` |
| `list_movement` | release × status at the previous release × status now × servicer | Loan counts and balance moving between tiers, off the list, into default or paid off |
| `loan_flags` | loan × release (payment-trouble loans only) | `r1_30dpd` to `r4_forbearance_6m`, `tier`, `tier_reason` |
| `listed_loans` | payment-trouble loan × release | The `loan_snapshots` and `loan_flags` columns, `pd_calibrated` and `top_drivers` (the three largest coefficient × standardized value terms), `default_next_12m`, `outcome`, `outcome_status` |
| `typical_values` | release × numeric feature of `listed_loans` | `n`, `p25`, `median`, `p75`: the typical range each driver is compared with |
| `loan_history` | loan × month (loans on the list), each month stored once | `months_delinquent`, `in_forbearance`, `modified`, `current_upb`, `current_interest_rate`, from 36 months before the loan's first listing |
| `portfolio_summary` | release × acquisition year × state × metro × servicer | `active_loans`, `trouble_loans`, `loans_by_tier`, `defaults_next_12m`, `default_rate`, `pd_p50`, `pd_p90`, `pd_p99` |
| `fairness_report` | release × scope (`list` or `queue`) × group | Flag rate, precision and recall by state and by HMDA metro band (aggregates only) |
| `model_registry` | retrain | Training releases, held-out release, `C`, held-out results, `decision` and `decision_reason` |
| `design_check`, `queue_results` | replayed release × tier; release × tier | Defaults in each tier's first 50 under each order |
| `code_labels` | field × code | Text the app shows for each Fannie Mae code |
| `loan_index` | loan (every loan acquired from 2019 Q1 on, about 15 million) | Acquisition quarter, first and last release, final outcome: where to find any loan |

The table names and columns come from `SERVING_TABLES` in `common/`. `hmda_context` is not in the serving file and no tool can see it, so no agent can join metro demographics to an individual loan. Review decisions stay in SQLite and are not visible to the agents; `watchlist` carries a note that the review queue is not in the data.

**2. The guidance index.** It holds passages from Fannie Mae's Selling Guide, Servicing Guide and loan performance glossary: 307 chunks in the index of 2026-12-12 (`corpus_version` `c7eecde6b767`), 94 from 11 Selling Guide sections, 90 from 8 Servicing Guide sections and 123 from the glossary's 118 fields ([Guidance index](../agents.md#guidance-index-rag)). Guide pages are split at their subheadings into chunks of 220 words with 40 words of overlap; the glossary has one chunk per field, and a long field gets more than one. Each passage carries `doc`, `section_id`, `title`, `url`, `page` (glossary only), `effective_date`, `topics` and a content hash. Passages are embedded with `BAAI/bge-small-en-v1.5` (fastembed, local ONNX, 384 dimensions, runs on CPU), both in `rag_refresh` and at query time; unchanged passages reuse their stored embeddings. The agents reach the index only through the MCP server's `search_guidance` tool, which embeds the question and returns the closest passages by exact cosine similarity, optionally only those with the requested topics.

## MCP server tools

| Tool | Input | Output | What it does |
|---|---|---|---|
| `get_loan` | `loan_id`, `release` (`YYYY-MM`, default: live) | The loan's `listed_loans` and `watchlist` rows; its stored probability and up to 3 drivers, each with its value, a label such as `DTI 49%`, its `typical` range on the list, its `position` against it and `odds_change_pct`; the text for its codes; 36 months of `loan_history`. Errors: `not_listed`, `not_found`, `release_not_served` | Fixed, parameterized queries; no SQL from the model. Called by the Risk Explainer (`load_loan`). |
| `search_guidance` | `query`, `k` (default 4, max 8), `topics` (optional filter, for example `dti`, `ltv`, `mortgage_insurance`, `delinquency`, `forbearance`, `workout`) | List of `{chunk_id, doc, section_id, title, url, page, text, score}` | Embeds the query and returns the `k` nearest passages from the Selling Guide, Servicing Guide and glossary. Called by the Risk Explainer (`retrieve`). |
| `list_tables` | none | Each table with its grain, description and row count, plus `live_release`, `served_releases`, `model_version`, `data_version` | Lets a client see what data exists. The agents don't call it; `/health` calls it to check the MCP server. |
| `describe_table` | `table` | That table's columns: DuckDB type, meaning, whether it can be null, and every code with its text for coded columns | Lets a client check a table before writing SQL. The agents don't call it. |
| `schema_overview` | none | All allowed tables and columns in one call | Called by the Portfolio Analyst once per serving file (`data_version`) to build its schema prompt. |
| `run_sql` | `sql` | `{columns, rows, row_count, truncated, sql_executed, data_version}` or `{error_code, error}` | Validates with `sqlglot` (one `SELECT`, allowed tables only, no table functions or file paths, `LIMIT` added or lowered to ≤ 200), then runs on a read-only connection with a 10-second timeout. Called by the Portfolio Analyst (`run_sql`). |

Every tool returns the serving file's SHA-256 as `data_version`, which also scopes the LLM response cache. The tables, settings and errors are in [MCP tools](../agents.md#mcp-tools).

## Agent inputs and outputs

| Agent | Called by | Input | Tools | Output (Pydantic) |
|---|---|---|---|---|
| **Router** (`llm-small`) | `POST /ask` | The analyst's question and up to 5 earlier turns (`history`) | none | `RouteDecision{route: analyst \| explainer \| out_of_scope, confidence, reason}` (skipped when the question contains a 12-digit loan ID) |
| **Risk Explainer** (`llm-large`) | `POST /explain`, or the router | `loan_id`, `release` | `get_loan`, `search_guidance` | `RiskExplanation{narrative, driver_explanations[{feature, explanation, citation_ids[]}], caveats, confidence}`, returned to the app as `FlagExplanation{loan_id, release, data_as_of, tier, reason, order_source, pd_calibrated, top_drivers[], narrative, driver_explanations[], caveats, template}` |
| **Portfolio Analyst** (`llm-large`) | The router | Question, `release`, earlier turns | `schema_overview`, `run_sql` | `SQLPlan{sql, rationale, clarifying_question}`, then `Narrative{answer, caveats, confidence}` over the returned rows |

**What the API returns.** FastAPI wraps every agent result in one response shape (full schema in [`docs/api/openapi.yaml`](../api/openapi.yaml), version 0.2.0): `trace_id` (links to the request's rows in `llm_calls`), `status` (`answered`, `fallback`, `needs_clarification`, `refused` or `error`), `release` and `data_version`, `answer`, `grounded`, `fallback_used`, `confidence`, `needs_review`, `warnings`, `usage` (`llm_calls`, `prompt_tokens`, `completion_tokens`, `cache_hits`, `cost_usd`, `models`), `tool_calls` (each tool, its arguments, `ok`, `error_code`, latency) and `latency_ms`. `/ask` adds `route` (`analyst`, `explainer`, `out_of_scope` or `guardrail`), `sql`, `columns`, `rows`, `row_count` and `truncated`; `/explain` (and `/ask` when it routes to the Risk Explainer) adds the `FlagExplanation` as `explanation` and its `citations` (`chunk_id`, `doc`, `section_id`, `title`, `url`, `page`). A fallback is still a 200 response, with `status: fallback`, so the app always has something to show. `/explain` answers 404 for a loan that is not found, not on the list, or at a release not served.

**Risk Explainer, step by step.** Only step 3 uses the LLM.

```mermaid
sequenceDiagram
    participant UI as Streamlit
    participant API as FastAPI
    participant RE as Risk Explainer
    participant MCP as MCP server
    participant LLM as LiteLLM (llm-large)
    UI->>API: POST /explain {loan_id, release}
    API->>RE: start graph at load_loan
    RE->>MCP: get_loan(loan_id, release)
    MCP-->>RE: loan, flag (tier, rank, order_source, probability), drivers with typical values, 36-month history
    Note over RE: retrieve: build the search queries from the flag,<br/>e.g. tier 2 → "30 days delinquent, workout options"
    RE->>MCP: search_guidance(query, k=3, topics) for the tier,<br/>and k=2 per driver, in parallel
    MCP-->>RE: up to 6 distinct passages, each marked with the item it was found for
    RE->>LLM: EXPLAIN_SYSTEM + facts + passages + output schema
    LLM-->>RE: RiskExplanation (JSON)
    Note over RE: check_explanation: schema valid,<br/>every number appears in the evidence,<br/>every citation is a retrieved passage
    RE-->>API: FlagExplanation + citations
    API-->>UI: 200 + ExplainResponse
```

The search queries are built by code from the flag, not by the LLM (`TIER_TOPICS` and `DRIVER_TOPICS` in `graph.py`): every loan gets one search of the Servicing Guide passages for its tier (delinquency, forbearance, workout options), and a loan in a tier ordered by the model also gets one search per driver, at most 4 drivers (for example, DTI limits, or mortgage insurance above 80% LTV).

**Portfolio Analyst, step by step.**

```mermaid
sequenceDiagram
    participant UI as Streamlit
    participant API as FastAPI
    participant R as Router (llm-small)
    participant PA as Portfolio Analyst
    participant MCP as MCP server
    participant LLM as LiteLLM (llm-large)
    UI->>API: POST /ask {question, release, history}
    API->>R: question (after guard_input)
    R-->>API: route = analyst
    API->>PA: plan_sql
    PA->>MCP: schema_overview()
    MCP-->>PA: tables and columns (cached per serving file)
    PA->>LLM: analyst_system (rules + schema + examples + release) + question
    LLM-->>PA: SQLPlan
    PA->>MCP: run_sql(sql)
    alt validation or execution error
        MCP-->>PA: {error_code, error}
        PA->>LLM: same prompt + failed SQL + error (up to 3 attempts in all)
    else rows returned
        MCP-->>PA: {columns, rows, row_count}
    end
    PA->>LLM: narrate: question + SQL + first 50 rows
    LLM-->>PA: Narrative
    Note over PA: check_narrative: every number in<br/>the answer appears in the rows
    PA-->>API: SQL, rows and Narrative
    API-->>UI: 200 + AskResponse
```

**Shortcuts, rewrites and fallbacks inside the graph**
- **Routing without the LLM when the answer is obvious.** A question that contains a 12-digit number is taken as a loan ID and goes straight to the Risk Explainer, without calling `llm-small`. Only other questions go to the router model. If the router model is unavailable, the question goes to the Portfolio Analyst with a warning rather than being refused. Below a routing confidence of 0.6 (`LOANSIGHT_ROUTER_MIN_CONFIDENCE`) the question still goes where the router sent it, with a warning.
- **A clarifying question instead of a guess.** When a question is too vague to write one query for, `plan_sql` returns a `clarifying_question` and no SQL: the response has `status: needs_clarification` and no query runs. At most two clarifying questions run in a row (`MAX_CLARIFICATIONS`); after that the planner uses its defaults (the viewed release, the whole list, the 12-month default-rate definition).
- **One rewrite before a fallback.** If a narrative or explanation fails its checks (a number not in the evidence, a citation not among the retrieved passages, an item that cites none of its own passages, or decision, protected or judgmental language), it is sent back to the LLM once with the problems listed (`MAX_REWRITES`, 1). If the rewrite also fails, the agent falls back.
- **Template explanation.** When the LLM is unavailable or both attempts fail, the Risk Explainer builds a short explanation from the serving file alone: the tier and its rule, the loan's place in the tier and what orders it, and, when a model scored the loan, the probability and up to 3 drivers in plain words. It is grounded by construction and returned with `template: true`.
- **Rows sent to the LLM.** The Portfolio Analyst's narrative sees at most the first 50 rows of a result (`LOANSIGHT_SQL_ROWS_TO_LLM`). The app still shows every returned row (up to the 200-row limit).
- **Explanation cache.** An answered `/explain` is kept in memory for the loan, release and serving file (`EXPLAIN_CACHE_SIZE`, 500), so a refresh or a new tab gets it with no model call and no data lookup. A template fallback is not kept.

**LLM calls per request:** `/explain` makes 1 call to `llm-large`, plus 1 repair if the reply fails its schema and 1 rewrite if it fails the output checks. `/ask` makes at most 1 call to `llm-small` (none when the question names a loan); a data question then makes 2 calls to `llm-large` (`plan_sql` and `narrate`), plus up to 2 SQL retries and 1 rewrite. Repeat requests served from the response cache or the explanation cache make no call. The token and cost report (Section 10) is built from these calls in `llm_calls`.

**Prompt design**
- The prompts are in [`prompts.py`](../../ai/loansight_ai/agents/prompts.py): `ROUTER_SYSTEM`, `analyst_system(schema_text, release)`, `NARRATE_SYSTEM` and `EXPLAIN_SYSTEM`, with the request's own data in the user message (`router_user`, `analyst_user`, `narrate_user`, `explain_user`). They define each agent's role and rules: use only numbers in the input, cite a passage for every item that has its own, never use or infer protected characteristics, describe borrowers in neutral words, and never present a flag or score as a credit decision.
- The Portfolio Analyst prompt includes the serving schema from `schema_overview` (tables, columns and codes), 3 question → SQL examples, and the analyst's release last.
- `EXPLAIN_SYSTEM` states the four tier rules, asks for one sentence per driver that compares its value with the typical range on the list and gives `odds_change_pct` exactly as given, and forbids calling the typical values thresholds or guideline values.
- All agent outputs use Pydantic models (`RouteDecision`, `SQLPlan`, `Narrative`, `RiskExplanation` in [`schemas.py`](../../ai/loansight_ai/schemas.py)). The class is passed to LiteLLM as `response_format`, so the provider is asked for JSON matching its schema; the reply is then checked with `model_validate_json()`. If that fails, the call is repeated once with the validation error in the prompt.
- Static prompt parts (instructions, schema, examples) come first so they can be cached.

**Retrieval-augmented generation.** The Risk Explainer explains every loan on the payment-trouble list the same way:
- **The tier:** the rule that put the loan in its tier and its payment and forbearance history, in a `driver_explanations` item with `feature` `tier`, citing Servicing Guide passages on delinquency, forbearance and workout options.
- **The drivers** (a loan in a tier ordered by the model): each driver's value against the typical range on the list and the change its weight makes to the odds of default, citing Selling Guide or glossary passages on the measure (for example, maximum DTI, or mortgage insurance above 80% LTV) ([Typical values](../agents.md#typical-values-for-the-drivers)).

**API usage pattern**
- Every LLM call goes through one LiteLLM `Router` in [`gateway.py`](../../ai/loansight_ai/llm/gateway.py), built from [`llm_config.yaml`](../../ai/loansight_ai/llm/llm_config.yaml). Agents ask for `llm-small` or `llm-large`; the config maps each alias to a provider and model. No code imports a provider SDK.
- The router uses `llm-small` (`openai/gpt-6-luna`); SQL planning, narratives and explanations use `llm-large` (`openai/gpt-6.1-sol`). The evaluation's rubric judge uses `llm-judge` (`openai/gpt-6.1-sol`); no agent calls it.
- Tool calls run in parallel where they are independent (one `search_guidance` call for the tier and one per driver).
- **Response cache.** Replies are cached in the `cache` table of the API's SQLite file, keyed by the alias, the models behind it, the system and user prompts, the output schema and the serving file's SHA-256. The same request on the same data is answered from the cache, and a new serving file or a new model starts a fresh cache.
- **Limits that protect the providers.** At most 4 agent requests run at once (others wait), and each request has a 60-second limit, after which `/ask` returns `status: error` and `/explain` the template explanation. Each deployment carries its provider's `rpm` and `tpm` limits, which the Router checks before each call (`usage-based-routing-v2`); a deployment at its limit is skipped.
- LiteLLM applies a timeout to every LLM call (30 seconds) and retries twice with backoff, then falls back to Groq `gpt-oss`, then to OpenRouter's free Gemma. A call refused at a rate limit is not retried (`RateLimitErrorRetries: 0`): it goes straight to the fallback. Every call may write up to 8,000 tokens (`MAX_TOKENS`). MCP tool calls have their own timeouts (MCP server tools, above).
- A LiteLLM success and failure callback writes every call, including each retry and fallback attempt, to the `llm_calls` table (agent, node, alias, provider, model, tokens, latency, cost from `completion_cost()`), and prints it as one JSON line to the container's log in CloudWatch (`/loansight/api`).

`llm_config.yaml` (as deployed). LiteLLM reads the keys from the `OPENAI_API_KEY`, `GROQ_API_KEY` and `OPENROUTER_API_KEY` environment variables, so none are in the file; on the API instance they come from Parameter Store, `/loansight/api/<environment>/` ([Secrets](../operations.md#secrets)). A deployment whose provider has no key is skipped. To use another model, change one line, for example `model: anthropic/<model-id>`:

```yaml
model_list:
  - model_name: llm-small
    litellm_params: {model: openai/gpt-6-luna, reasoning_effort: medium, drop_params: true, rpm: 5000, tpm: 2000000}
  - model_name: llm-large
    litellm_params: {model: openai/gpt-6.1-sol, reasoning_effort: medium, drop_params: true, rpm: 5000, tpm: 1000000}
  - model_name: llm-small-groq
    litellm_params: {model: groq/openai/gpt-oss-20b, reasoning_effort: low, rpm: 30, tpm: 8000}
  - model_name: llm-large-groq
    litellm_params: {model: groq/openai/gpt-oss-120b, reasoning_effort: low, rpm: 30, tpm: 8000}
  - model_name: llm-small-fallback
    litellm_params: {model: "openrouter/google/gemma-4-26b-a4b-it:free", rpm: 10}
  - model_name: llm-large-fallback
    litellm_params: {model: "openrouter/google/gemma-4-31b-it:free", rpm: 10}
  - model_name: llm-judge
    litellm_params: {model: openai/gpt-6.1-sol, reasoning_effort: medium, drop_params: true, rpm: 5000, tpm: 1000000}
router_settings:
  timeout: 30
  num_retries: 2
  routing_strategy: usage-based-routing-v2
  retry_policy: {RateLimitErrorRetries: 0}
  fallbacks:
    - {llm-small: [llm-small-groq, llm-small-fallback]}
    - {llm-large: [llm-large-groq, llm-large-fallback]}
```

OpenAI stayed the default after the provider comparison of 2026-12-15, decided on 2026-12-18 ([Provider comparison](../evaluation.md#provider-comparison)).

---

← [5.4 Data processing and transformation](05-4-data-processing.md) · [Contents](README.md) · [5.6 Guardrails and fallbacks](05-6-guardrails.md) →
