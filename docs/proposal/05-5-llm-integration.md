[LoanSight proposal](../../README.md) › [Contents](README.md) › 5.5 LLM integration strategy

# 5.5 LLM integration strategy

**Agentic workflow (LangGraph)**

```mermaid
flowchart LR
    U["User request"] --> G1["Input guardrail"]
    G1 --> R{"Router<br/>(small model)"}
    R -->|"why flagged"| E["Risk Explainer"]
    R -->|"data question"| P["Portfolio Analyst"]
    R -->|"out of scope"| X["Polite refusal"]
    E --> T1["Tool: get_flag + reasons"]
    E --> T2["Tool: search_guidance (RAG) via MCP"]
    P --> T3["Tool: plan_sql"]
    T3 --> V["SQL validator"]
    V -->|"valid"| T4["Tool: run_sql via MCP"]
    V -->|"invalid, retry ≤ 2"| T3
    T1 & T2 & T4 --> G2["Output guardrail<br/>schema + grounding"]
    G2 --> O["Response"]
    G2 -->|"low confidence"| H["Flag for human review"]
```

## Where the agents run

Everything runs in one Docker container on the API EC2 instance. The agents never read S3 or the raw files; they reach data only through the MCP server's six read-only tools. (The proof of concept's `score_loan` tool, which scored a what-if loan profile on the spot, is not in the final version: every score comes from the quarterly pipeline run and is stored with its model version.)

```mermaid
flowchart LR
    UI["Streamlit app"] -->|HTTPS| C["Caddy"]
    subgraph EC2["API EC2 (t3.medium)"]
        C --> F["FastAPI"]
        subgraph CT["Docker container"]
            F --> LG["LangGraph graph<br/>router · Risk Explainer · Portfolio Analyst"]
            LG -->|"MCP client (stdio)"| M["MCP server<br/>loansight-data"]
            M -->|"read-only"| DB[("loansight.duckdb<br/>lists and summaries")]
            M --> VS[("Guide passages (92)<br/>chunks.parquet + embeddings.npy")]
            F --> SQ[("SQLite<br/>reviews, llm_calls")]
        end
    end
    LG -->|"LiteLLM Router<br/>llm-small, llm-large"| GQ["Groq (default)<br/>OpenRouter (fallback)"]
    S3[("S3 serving/ and rag/")] -.->|"pulled when<br/>current.json changes"| DB & VS
    M -->|"read-only, chat questions<br/>that need every loan"| GOLD[("S3 gold/<br/>full tables, all loans")]
```

- **FastAPI** receives `/explain` and `/ask`, runs the LangGraph graph, and writes every LLM call to `llm_calls` in SQLite. After each review decision it copies the SQLite file to S3 (Section 5.3, Pipeline orchestration).
- **The MCP server** (`loansight-data`, Python MCP SDK) is started by FastAPI as a child process and talks to it over stdio. It is the only code that opens the DuckDB file or the guidance index. The SQL validator lives inside it, so no agent prompt can get around it.
- **The data files** come from the pipeline. `export_serving` writes `serving/{release}/loansight.duckdb`, and `rag_refresh` writes the guide passages and their embeddings to `rag/{corpus_version}/`, then updates `rag/current.json`. The API checks `serving/current.json` every 15 minutes, downloads a new release to local disk, and switches to it between requests.

## What data the agents can see

The agents read two kinds of data, both read-only. Neither contains names or addresses (Fannie Mae publishes none) or HMDA demographic data.

**1. The serving file** (`loansight.duckdb`, downloaded to the API instance's disk each release). It holds only what the pages need, so they load fast: the lists, the rows for listed loans only, and summary tables, for every served release (March 2022 to the live release). With every loan this is about 9 million list rows (about 450,000 listed loans per release over 18 releases) and an estimated 1–2 GB file. A page for release *t* reads the 36 months before *t* from `loan_history`, which stores each loan-month once, so a loan that stays on the list for several releases does not repeat its history.

**Size check.** M2 measures the file on one full release. The API disk (30 GB) holds the live file and the previous one, and DuckDB reads from disk, so 4 GiB of memory is enough. If the file grows past 5 GB, the serving file keeps list rows only for the latest 4 releases, and pages for older releases read S3 gold instead (seconds rather than under a second).

Full column lists are in Section 5.4 (Gold table design).

| Table | One row per | Main columns |
|---|---|---|
| `watchlist` | loan × release × list | `list` (`trouble` or `hidden`), `rank`, `change_since_previous`, `in_review_queue` |
| `list_movement` | release × previous status × status now | Loan counts and balance moving between tiers, off the list, into default or paid off |
| `loan_flags` | loan × release (loans on the payment-trouble list) | `r1_30dpd` to `r4_forbearance_6m`, `tier`, `tier_reason` |
| `listed_loans` | loan × release (loans on either list) | The `loan_snapshots` and `loan_flags` columns, `pd_calibrated` and `top_drivers` (three largest coefficient × standardized value terms) for hidden-risk loans, and the outcome so far |
| `loan_history` | loan × month (loans on either list), each month stored once | `months_delinquent`, `in_forbearance`, `modified`, from 36 months before the loan's first listing |
| `portfolio_summary` | release × acquisition year × state × metro | Active loans, loans on each list, default rate (where outcomes are known), score distribution |
| `fairness_report` | release × list × group | Flag rate and precision by state and by HMDA metro group (aggregates only) |
| `model_registry` | retrain | Training releases, held-out release, `C`, held-out results, promoted or not |
| `code_labels` | field × code | Text the app shows for each Fannie Mae code |
| `loan_index` | loan (every loan, about 15 million) | Acquisition quarter, first and last release, final outcome: where to find any loan |

**2. The full tables in S3** (`gold/`, Parquet). Every active loan at every release: `loan_snapshots`, `loan_outcomes` and `loan_scores`. DuckDB on the API instance reads them directly from S3 (its `httpfs` extension), reading only the release and columns a query needs. These queries take seconds rather than milliseconds, so they are used only by chat questions that need every loan (for example, a default rate by state across the whole book) and by `get_loan` for a loan that is not on either list.

`hmda_context` is not in the serving file, and the API instance's IAM role is denied `gold/hmda_context/`, so no agent can join metro demographics to an individual loan. Review decisions stay in SQLite and are not visible to the agents.

The guidance index holds passages from the Fannie Mae guides (92 passages today), split at section headings into chunks of about 220 words with 40 words of overlap. Each passage carries `doc`, `section_id`, `title`, `url`, `topics` and a content hash. Passages are embedded with `BAAI/bge-small-en-v1.5` (fastembed, runs on CPU), both in `rag_refresh` and at query time; unchanged passages reuse their stored embeddings. The agents reach the index only through the MCP server's `search_guidance` tool, which embeds the question and returns the closest passages by cosine similarity, optionally only those with the requested topics.

## MCP server tools

| Tool | Input | Output | What it does |
|---|---|---|---|
| `get_loan` | `loan_id`, `release` (default: live) | `LoanFacts`: snapshot columns, flag and tier or probability and `top_drivers`, outcome so far, 36-month `loan_history` | Fixed, parameterized queries. No SQL from the model. Reads the serving file for listed loans. For any other loan, looks up `loan_index`, then reads only that loan's rows from the full tables in S3 (snapshot, score, outcome) and from silver for its 36-month history; about 1–3 seconds. |
| `search_guidance` | `query`, `k` (default 4, max 8), `topics` (optional filter, for example `dti`, `ltv`, `mortgage_insurance`, `delinquency`, `forbearance`, `workout`) | List of `{doc, section, page, text, score}` | Embeds the query and returns the `k` nearest passages from the Selling Guide, Servicing Guide and glossary |
| `list_tables` | none | Each allowed table with a description and row count | Lets the agent see what data exists |
| `describe_table` | `table` | That table's columns: type, description, example values for coded columns | Lets the agent check a table before writing SQL |
| `schema_overview` | none | All allowed tables and columns in one call | Used once per release to build the Portfolio Analyst's schema prompt |
| `run_sql` | `sql` | `{columns, rows, row_count, truncated, sql_executed}` or `{error, message}` | Validates with `sqlglot` (single `SELECT`, allowed tables only: the serving tables and the three full tables in S3, `LIMIT` ≤ 200 added if missing), checks the estimated row count with `EXPLAIN`, runs on a read-only connection with a 10-second timeout |

## Agent inputs and outputs

| Agent | Called by | Input | Tools | Output (Pydantic) |
|---|---|---|---|---|
| **Router** (`llm-small`) | `POST /ask` | The analyst's question | none | `RouteDecision{route: analyst \| explainer \| out_of_scope, confidence, reason}` (skipped when the question names a loan) |
| **Risk Explainer** (`llm-large`) | `POST /explain`, or the router | `loan_id`, `release` | `get_loan`, `search_guidance` | `FlagExplanation{loan_id, release, data_as_of, list, reason, tier?, pd_calibrated?, top_drivers[], narrative, driver_explanations[{feature, explanation, citation_ids[]}], caveats, template}` |
| **Portfolio Analyst** (`llm-large`) | The router | Question, `release` | `schema_overview`, `list_tables`, `describe_table`, `run_sql` | `SQLPlan{sql, rationale}`, then `Narrative{answer, caveats}` over the returned rows |

**What the API returns.** FastAPI wraps every agent result in one response shape (full schema in [`docs/api/openapi.yaml`](../api/openapi.yaml)): `trace_id` (links to the request's rows in `llm_calls`), `status` (`answered`, `fallback`, `needs_confirmation`, `refused` or `error`), `release` and `data_version`, `answer`, `grounded`, `fallback_used`, `confidence`, `needs_review`, `warnings`, `usage` (calls, tokens, cache hits, cost) and `latency_ms`. `/ask` adds `route`, `sql`, `columns`, `rows`, `row_count`, `truncated`, and, for an expensive query, `estimated_rows` and `confirm_token`; `/explain` (and `/ask` when it routes to the Risk Explainer) adds the `FlagExplanation` and its `citations` (`chunk_id`, `doc`, `section_id`, `title`, `url`). A fallback is still a 200 response, with `status: fallback`, so the app always has something to show.

**Risk Explainer, step by step.** Only step 3 uses the LLM.

```mermaid
sequenceDiagram
    participant UI as Streamlit
    participant API as FastAPI
    participant RE as Risk Explainer
    participant MCP as MCP server
    participant LLM as LiteLLM (llm-large)
    UI->>API: POST /explain {loan_id, release}
    API->>RE: start graph
    RE->>MCP: get_loan(loan_id, release)
    MCP-->>RE: LoanFacts (flag or score, drivers, 36-month history)
    Note over RE: build the search query from the facts,<br/>e.g. tier 2 → "30 days delinquent, workout options"
    RE->>MCP: search_guidance(query, topics)
    MCP-->>RE: 4 passages with doc, section, page
    RE->>LLM: facts + passages + output schema
    LLM-->>RE: FlagExplanation (JSON)
    Note over RE: output guardrail: schema valid,<br/>every number appears in LoanFacts,<br/>every citation is one of the 4 passages
    RE-->>API: FlagExplanation
    API-->>UI: 200 + ExplainResponse
```

The search query is built by code from the flag, not by the LLM: the payment-trouble list searches the Servicing Guide for the tier (delinquency, forbearance, workout options), and the hidden-risk list searches the Selling Guide for the top driver (for example, DTI limits, or mortgage insurance above 80% LTV).

**Portfolio Analyst, step by step.**

```mermaid
sequenceDiagram
    participant UI as Streamlit
    participant API as FastAPI
    participant R as Router (llm-small)
    participant PA as Portfolio Analyst
    participant MCP as MCP server
    participant LLM as LiteLLM (llm-large)
    UI->>API: POST /ask {question, release}
    API->>R: question
    R-->>API: Route = analyze
    API->>PA: start graph
    PA->>MCP: schema_overview()
    MCP-->>PA: tables and columns (cached per release)
    PA->>LLM: schema + examples + question
    LLM-->>PA: SQL
    PA->>MCP: run_sql(sql)
    alt validation or execution error
        MCP-->>PA: {error, message}
        PA->>LLM: same prompt + error (at most 2 retries)
    else rows returned
        MCP-->>PA: {columns, rows, row_count}
    end
    PA->>LLM: question + rows
    LLM-->>PA: Narrative
    Note over PA: grounding check: every number in<br/>the answer appears in the rows
    PA-->>API: SQL, rows and Narrative
    API-->>UI: 200 + AskResponse
```

**Shortcuts, rewrites and fallbacks inside the graph**
- **Routing without the LLM when the answer is obvious.** A question that contains a loan ID goes straight to the Risk Explainer, without calling `llm-small`. Only other questions go to the router model. If the router model is unavailable, the question is treated as a data question rather than refused.
- **One rewrite before a fallback.** If a narrative or explanation fails the grounding check (a number not in the tool results, a citation not among the retrieved passages, or decision language), it is sent back to the LLM once with the problems listed. If the rewrite also fails, the agent falls back.
- **Template explanation.** When the LLM is unavailable or both attempts fail, the Risk Explainer builds a short explanation from `LoanFacts` alone: the rule and tier, or the probability and the top 3 drivers in plain words. It is grounded by construction and labeled "template explanation" in the app.
- **Rows sent to the LLM.** The Portfolio Analyst's narrative sees at most the first 50 rows of a result. The app still shows every returned row (up to the 200-row limit).

**LLM calls per request:** `/explain` makes 1 call to `llm-large` (plus 1 rewrite if the output fails validation or grounding). `/ask` makes at most 1 call to `llm-small` (none when the question names a loan) and 2 to `llm-large` (plus up to 2 SQL retries and 1 rewrite). Repeat requests served from the response cache make no call. The token and cost report (Section 10) is built from these counts in `llm_calls`.

**Prompt design**
- System prompts define each agent's role, allowed tools and rules: use only numbers returned by tools, cite retrieved guidance, never infer borrower demographics, and never present a flag or score as a credit decision.
- The Portfolio Analyst prompt includes the gold schema (table and column descriptions) and a few question → SQL examples.
- All agent outputs use Pydantic models, for example `FlagExplanation{list, reason, narrative, driver_explanations[], caveats}`. The class is passed to LiteLLM as `response_format`, so the provider is asked for JSON matching its schema; the reply is then checked with `FlagExplanation.model_validate_json()`. If that fails, the call is repeated once with the validation error in the prompt.
- Static prompt parts (instructions, schema, examples) come first so they can be cached.

**Retrieval-augmented generation.** The Risk Explainer explains each list differently:
- **Payment-trouble list:** the rule that fired, the tier, and the loan's payment and forbearance history, with Servicing Guide passages on delinquency, forbearance and workout options.
- **Hidden-risk list:** the model's main drivers for that loan (coefficient × value), with Selling Guide passages on the relevant underwriting limits (for example, maximum DTI, or mortgage insurance above 80% LTV).

**API usage pattern**
- Every LLM call goes through one LiteLLM `Router`, built from `llm_config.yaml`. Agents ask for `llm-small` or `llm-large`; the config maps each alias to a provider and model.
- The router uses `llm-small`; explanations and SQL planning use `llm-large`.
- Tool calls run in parallel where they are independent (for example, one `search_guidance` call per top driver).
- **Response cache.** Replies are cached in SQLite, keyed by model alias, prompt, output schema and release. The same question on the same release is answered from the cache, and a new release starts a fresh cache.
- **Limits that protect the free tiers.** At most 4 agent requests run at once (others wait), and each request has a 60-second limit, after which it returns its fallback.
- LiteLLM applies a timeout to every LLM call (30 seconds), retries twice with backoff, then falls back to the same model on OpenRouter. MCP tool calls have their own timeouts (MCP server tools, above).
- A LiteLLM success and failure callback writes every call to the `llm_calls` table (model, provider, tokens, latency, cost from `completion_cost()`).

`llm_config.yaml` (default setup). LiteLLM reads the keys from the `GROQ_API_KEY` and `OPENROUTER_API_KEY` environment variables (and `ANTHROPIC_API_KEY` or `OPENAI_API_KEY` if a direct model is used), so none are in the file. To use a direct model, change one line, for example `model: anthropic/<model-id>` or `model: openai/<model-id>`:

```yaml
model_list:
  - model_name: llm-small
    litellm_params: {model: groq/openai/gpt-oss-20b}
  - model_name: llm-large
    litellm_params: {model: groq/openai/gpt-oss-120b}
  - model_name: llm-small-fallback
    litellm_params: {model: openrouter/openai/gpt-oss-20b}
  - model_name: llm-large-fallback
    litellm_params: {model: openrouter/openai/gpt-oss-120b}
router_settings:
  timeout: 30
  num_retries: 2
  fallbacks: [{llm-small: [llm-small-fallback]}, {llm-large: [llm-large-fallback]}]
```

---

← [5.4 Data processing and transformation](05-4-data-processing.md) · [Contents](README.md) · [5.6 Guardrails and fallbacks](05-6-guardrails.md) →
