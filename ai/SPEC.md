# LoanSight: Technical Specification (AI, Models, MCP, RAG, Agents, Continuous Pipeline)

**Scope:** the intelligence layer of LoanSight and the continuous pipeline that feeds it. Code: [`ai/`](README.md).
**Owner:** Kahan (AI and models). Interfaces with Julio (ingestion, Airflow) and Dany (app, cloud).

Every section is split into **PoC (built and tested)** and **Final (planned for Dec 18)**.

| Status | Meaning |
|---|---|
| ✅ PoC | Implemented in `ai/`, covered by tests (111 passing). Verified on synthetic data in the Fannie Mae layout; the real-data run on the 20% samples is pending |
| 🔜 Final | Designed here; to be built by the final delivery |
| ❓ Open | Needs a team decision |

---

## 1. System overview

```mermaid
flowchart LR
    subgraph SRC["Sources"]
        FNMA["Fannie Mae API<br/>loan performance"]
        HMDA["FFIEC HMDA API"]
        SG["Fannie Mae<br/>Selling Guide"]
    end

    subgraph ORCH["Airflow (Julio + Kahan tasks)"]
        DAGS["5 DAGs<br/>see section 2"]
    end

    subgraph LAKE["S3 lake"]
        BR["bronze/"]
        SI["silver/"]
        GO["gold/<br/>loan_features, loan_scores,<br/>hmda_context"]
        MO["models/"]
        SV["serving/<br/>DuckDB snapshots"]
        RG["rag/<br/>guidance index"]
    end

    subgraph AI["AI service container (Kahan)"]
        API["FastAPI<br/>/score /ask /explain /health"]
        AG["LangGraph agents<br/>router, Analyst, Explainer"]
        GW["LLM gateway<br/>OpenAI → Groq → OpenRouter"]
        MCP["MCP server<br/>loansight-data (stdio)"]
    end

    UI["Streamlit app (Dany)"]

    FNMA & HMDA & SG --> DAGS
    DAGS --> BR --> SI --> GO
    DAGS --> MO & SV & RG
    UI <--> API
    API --> AG --> GW
    AG --> MCP
    MCP --> SV & MO & RG
```

**Design principles**

1. **The LLM proposes, code decides.** The LLM writes SQL or prose at fixed steps. Validation, execution, scoring and retrieval are deterministic code.
2. **One door to data.** Agents read data only through MCP tools. Every call is audited.
3. **Immutable, versioned artifacts.** Model, snapshot and index are content-hashed. A refresh is an atomic pointer flip; a bad build never replaces a good one.
4. **Every failure has a defined fallback.** The user always gets either a checked answer or a clearly labeled deterministic one.
5. **PoC command = final Airflow task.** Each PoC step is a CLI module that the final DAGs call unchanged.

---

## 2. Continuous pipeline (Airflow)

### 2.1 DAG overview

| DAG | Trigger | Owner | Purpose | Status |
|---|---|---|---|---|
| `fannie_quarterly_ingest` | Daily sensor: has a new Fannie Mae release appeared? | Julio | Download → bronze → 20% sample → silver → gold `loan_features` | ✅ PoC steps as scripts · 🔜 DAG |
| `hmda_annual_ingest` | Yearly sensor: HMDA year published | Julio | HMDA aggregates → gold `hmda_context` | 🔜 |
| `score_and_publish` | Data-aware: runs when gold `loan_features` or `models/champion` changes | Kahan | Score → build snapshot → validate → publish | ✅ PoC CLIs · 🔜 DAG |
| `model_retrain` | Quarterly, and only when a vintage's 36-month labels have matured | Kahan | Train challenger → evaluate → promotion rule → promote | ✅ PoC CLI · 🔜 DAG |
| `rag_refresh` | Daily | Kahan | Re-fetch the guide → re-embed changed chunks → publish index | ✅ PoC CLI · 🔜 DAG |

DAGs are chained with Airflow **data-aware scheduling** (Datasets, called Assets in Airflow 3): a task that publishes a partition emits a dataset event, and downstream DAGs run on it. No fixed cron couples the teams.

### 2.2 Full pipeline diagram

```mermaid
flowchart TD
    subgraph D1["DAG fannie_quarterly_ingest (Julio)"]
        A1["sensor: new release?<br/>GET /v1/sf-loan-performance-data/years/Y/quarters/Q"] --> A2["request signed S3 link<br/>(OAuth token, expires ~1 h)"]
        A2 --> A3["download zip → s3 bronze/fannie/YYYYQn.zip<br/>sha256, size"]
        A3 --> A4{"layout gate<br/>114 fields?"}
        A4 -->|no| AF["fail loudly + alert"]
        A4 -->|yes| A5["20% sample: hash(loan_id) % 5 = 0<br/>sample-share gate 19–21%"]
        A5 --> A6["silver: typed origination + performance"]
        A6 --> A7["gold loan_features (contract C1)<br/>label, quality gates, manifest.json"]
        A7 -.->|dataset event| E1(("gold/loan_features"))
    end

    subgraph D2["DAG hmda_annual_ingest (Julio)"]
        H1["sensor: HMDA year Y published"] --> H2["aggregate metro × year<br/>denial rate"] --> H3["gold hmda_context"]
        H3 -.-> E2(("gold/hmda_context"))
    end

    subgraph D3["DAG score_and_publish (Kahan)"]
        S1["score_batch --quarters changed<br/>(champion model)"] --> S2["build_snapshot<br/>integrity checks"]
        S2 --> S3["smoke queries on new snapshot"]
        S3 -->|pass| S4["upload serving/loansight_<ver>.duckdb<br/>flip serving/current.json"]
        S3 -->|fail| SF["keep last good snapshot + alert"]
        S4 -.-> E3(("serving/current"))
    end

    subgraph D4["DAG model_retrain (Kahan)"]
        M0{"new vintage with<br/>36-month labels?"} -->|no| MX["skip"]
        M0 -->|yes| M1["train challenger<br/>(train on past, test on later)"]
        M1 --> M2["evaluate vs champion<br/>on same test set"]
        M2 --> M3{"promotion rule<br/>AUC ≥ champ − 0.001<br/>Brier ≤ champ"}
        M3 -->|pass| M4["flip models/champion.json"]
        M3 -->|fail| M5["keep champion, log report"]
        M4 -.-> E4(("models/champion"))
    end

    subgraph D5["DAG rag_refresh (Kahan)"]
        R1["fetch Selling Guide sections"] --> R2{"content hash changed?"}
        R2 -->|no| R3["no-op"]
        R2 -->|yes| R4["embed changed chunks only<br/>publish rag/corpus_<ver>, flip pointer"]
    end

    E1 --> S1
    E4 --> S1
    E2 --> S2
    E3 --> API["AI service hot-reloads on next request"]
    R4 --> API
```

### 2.3 What "refresh" means for this data

- Fannie Mae re-publishes the **full history of every acquisition quarter** each quarter, with more months of performance added.
- For the 2019–2021 vintages, every loan's 36-month window closed by about Q1 2025, so **these labels are final** as of the 2026Q3 release.
- A **new acquisition quarter** is scored as soon as it arrives (origination features are known at once). It enters **training** only after 36 months of performance, which is the check in `model_retrain`.
- **HMDA uses the prior year** (origination year − 1). That year's data doesn't exist yet when a loan is originated, so using it would leak future information. For 2019–2021 loans, that means HMDA 2018–2020. HMDA is shown as context only and is never a model input.

### 2.4 Reliability rules

| Rule | How |
|---|---|
| Idempotent | Each task writes `…/part.tmp` and then renames it; rerunning a quarter replaces exactly that partition |
| Fail loudly | Schema, field-count, sample-share, uniqueness, null-rate and range gates stop the DAG before anything is published |
| Last good data keeps serving | The pointer flips only after validation; the API keeps the previous snapshot otherwise |
| Retries | Airflow retries with exponential backoff; signed links are requested right before download |
| Lineage | Every artifact carries a manifest hash; `data_version` = hash(manifests + model version) |

### 2.5 S3 layout

```
s3://<bucket>/
  bronze/fannie/YYYYQn.zip                 bronze/hmda/YYYY.jsonl
  silver/fannie_origination/acq_year=/acq_quarter=/      silver/fannie_performance/…
  gold/loan_features/acq_year=YYYY/acq_quarter=Qn/part-0.parquet + manifest.json
  gold/loan_scores/acq_year=YYYY/acq_quarter=Qn/part-0.parquet + manifest.json
  gold/hmda_context/…
  models/{model_version}/model.json, feature_spec.json, metrics.json   models/champion.json
  serving/loansight_{data_version}.duckdb   serving/current.json
  rag/corpus_{version}/chunks.parquet, embeddings.npy   rag/current.json
```

PoC: the same layout under `ai/var/` on local disk.

---

## 3. Data contracts

| ID | Producer → consumer | Content | Status |
|---|---|---|---|
| C1 | Julio → Kahan | `gold/loan_features`: one row per loan, 28 columns (keys, 16 origination features, label, outcome, population flag) | ✅ defined in `contracts.py`, enforced by gates |
| C1b | Julio → Kahan | `gold/hmda_context`: `geo_level` (msa/state), `geo_code`, `hmda_year`, `applications`, `denials`, `denial_rate`. Join rule: `hmda_year = year(origination_date) − 1` | 🔜 |
| C2 | Kahan → Airflow, API | Model artifact as JSON (no pickle), feature spec, metrics, champion pointer | ✅ |
| C3 | Kahan → Dany, agents | `gold/loan_scores`: PD (raw and calibrated), risk decile, top-3 drivers as flat columns | ✅ |
| C4 | Kahan → Dany | API request/response schemas (Pydantic → OpenAPI at `/docs`) | ✅ |
| C5 | Everyone | Environment variables (`.env.example`) | ✅ |

---

## 4. Default-risk model

### 4.1 Specification ✅

| Item | Definition |
|---|---|
| **Dependent variable** | `default_flag`: within 36 months of first payment, 90+ days delinquent in a month not under forbearance, **or** zero-balance code 02/03/09/15 |
| **Population** | Conditional (primary): defaults plus loans observed 36 months without prepaying or exiting (06/16/96). Unconditional available via `--label unconditional` |
| **Independent variables (16)** | Numeric: `orig_interest_rate`, `orig_upb`, `orig_loan_term`, `credit_score`, `orig_ltv`, `dti`, `num_units`, `mi_pct`. Categorical (one-hot): `first_time_homebuyer`, `loan_purpose`, `property_type`, `occupancy_status`, `channel`, `amortization_type`, `prepayment_penalty`, `special_eligibility_program` |
| **Excluded on purpose** | State/MSA, HMDA (context only), economic indicators (failed the pre-registered rule), protected attributes (not in data) |
| **Preprocessing** | Median imputation → one-hot with categories fixed at training time → standardize every column |
| **Estimator** | L2 logistic regression (C = 1.0), no class weights |
| **Split** | Train on 2019 vintages; test on later vintages, never mixed |
| **Calibration** | Platt scaling fitted on a held-out half of the test vintages (stratified, seed 42); evaluated on the other half |
| **Risk deciles** | Cut points from the calibration set; decile 10 = highest risk = watchlist candidates |
| **Drivers** | `contribution = coefficient × standardized value`, summed over one-hot columns. Contributions + intercept = logit **exactly** (unit-tested) |
| **Artifact** | Pure JSON; scored with numpy. Loading cannot execute code and doesn't depend on the sklearn version |
| **Metrics** | ROC-AUC, PR-AUC, Brier (raw and calibrated), log loss, top-decile recall/precision vs. the 10% random baseline, calibration table, AUC by quarter |
| **Promotion rule** | Fixed in advance: challenger AUC ≥ champion AUC − 0.001 **and** calibrated Brier ≤ champion's, on the same test set |

### 4.2 PoC vs Final

| | PoC | Final |
|---|---|---|
| Data | One quarter per year: train **2019Q1**, test **2020Q1 + 2021Q1** | All 12 quarters: train 2019, test 2020–2021 (2020 and 2021 also reported separately) |
| Models | Logistic regression | Logistic regression (primary) + XGBoost and SHAP (comparison), as in notebook 05 |
| Tracking | `metrics.json` per model version | Plus MLflow runs (params, metrics, artifacts) |
| Second model | — | ❓ **Early-warning model** (Julio's suggestion): risk at loan age *t* from payment history up to *t* (missed payments, months current, forbearance), predicting default in the next 12 months. Strict point-in-time features. Would power the watchlist. Needs team approval |

---

## 5. MCP server architecture ✅

### 5.1 Components

```mermaid
flowchart LR
    subgraph APIP["AI service process"]
        AG["LangGraph agents"] --> DC["MCPDataClient<br/>one persistent session,<br/>auto-restart"]
    end
    DC <-->|"JSON-RPC over stdio"| SRV
    subgraph MCPP["MCP server subprocess: loansight-data"]
        SRV["MCPServer (mcp SDK 2.x)<br/>7 read-only tools"] --> SVC["DataService<br/>audit wrapper"]
        SVC --> VAL["SQL validator<br/>(sqlglot AST)"]
        VAL --> ENG["QueryEngine<br/>DuckDB read-only,<br/>hot reload"]
        SVC --> MDL["Model<br/>(matches snapshot version)"]
        SVC --> IDX["Guidance index<br/>+ local embedder"]
        SVC --> AUD[("logs/tool_calls.jsonl<br/>+ stderr")]
    end
    ENG --> SNAP[("serving/loansight_ver.duckdb")]
    IDX --> RAGF[("rag/corpus_ver/")]
```

### 5.2 Tools: exactly what data the agents can get

| Tool | Input | Reads | Returns |
|---|---|---|---|
| `schema_overview` | none | `table_catalog`, `data_dictionary` | All tables and columns with types, descriptions and coded values (builds the Analyst's schema prompt) |
| `list_tables` / `describe_table` | table name | same | Table list / one table's columns |
| `run_sql` | one SQL string | `loan_features`, `loan_scores`, `vintage_summary`, `hmda_context` (when present) | Up to 1,000 rows plus a truncation flag, or `{error_code, error}` for the agent to fix |
| `get_loan` | loan_id | `loan_features` ⋈ `loan_scores` + model | Profile, outcome, PD, decile, top-5 drivers |
| `score_loan` | loan profile | model | PD, decile, drivers, defaults applied |
| `search_guidance` | query, k, topics | guidance index | Selling Guide chunks: id, section, title, URL, text, similarity score |

**Not reachable:** bronze, silver, loan-month performance rows, raw files, the network, settings, other databases, internal tables (`snapshot_meta`).

### 5.3 Security: two independent layers

| Layer 1: validator (before execution) | Layer 2: engine (at execution) |
|---|---|
| Exactly one statement; root must be SELECT or UNION | Connection opened `read_only=True` |
| No INSERT/UPDATE/DELETE/CREATE/DROP/ALTER/COPY/ATTACH/PRAGMA/SET/INSTALL/LOAD/SELECT INTO | `enable_external_access=false` (no files, no network) |
| No table functions or file paths (`read_csv`, `query()`, `'/etc/passwd'`) | Extension autoload/autoinstall off |
| Unqualified, allowlisted tables only (blocks `information_schema`, attached DBs) | `lock_configuration=true` (no `SET`) |
| Denylisted functions (`getenv`, `duckdb_*`, `pragma_*`, …) | 256 MB memory cap, 2 threads |
| `LIMIT` added or lowered to 1,000 | 10 s timeout via `interrupt()` |

Red-team suite: 28 attack queries, all rejected (`tests/test_sql_validator.py`).

### 5.4 Behavior

- **Hot reload:** each call checks `serving/current.json`. On a new `data_version` it opens the new snapshot, swaps atomically, and closes the old connection after in-flight queries finish. The model follows the snapshot's `model_version`, so scores and the model always match.
- **Snapshot contents:** materialized tables (not views over Parquet, which would require file access), unique indexes on `loan_id`, integrity checks at build (no stale-model scores, no unscored loans), the 3 most recent versions kept.
- **Failure handling:** tool code never crashes the server. Errors come back as structured results; a missing RAG index degrades `search_guidance` only and is retried after 60 s.
- **Final 🔜:** a cost check before execution (`EXPLAIN` cardinality) with human confirmation above a threshold; optional streamable-HTTP transport if the MCP server becomes its own service.

---

## 6. Agent architecture (LangGraph) ✅

### 6.1 Graph

```mermaid
flowchart TD
    START((start)) -->|"/ask"| G["guard_input<br/>(deterministic)"]
    START -->|"/explain"| SC
    G -->|blocked| END1((refused))
    G --> R{"route<br/>rules → small LLM"}
    R -->|out of scope| END2((refused))
    R -->|data question| P["plan_sql<br/>(large LLM → SQL)"]
    R -->|"one loan / profile"| RP["resolve_profile<br/>(loan id regex or LLM extraction)"]
    P --> X["run_sql<br/>(MCP)"]
    X -->|"error, < 3 tries"| P
    X -->|"3 failures"| F1((fallback:<br/>last SQL + error))
    X -->|ok| N["narrate<br/>(large LLM)"]
    N --> CN{"check_narrative<br/>numbers grounded?<br/>no decision language?"}
    CN -->|"fail, 1 rewrite"| N
    CN -->|ok| OK1((answered))
    CN -->|fail again| F2((fallback:<br/>table only))
    RP -->|missing fields| CL((clarify))
    RP --> SC["score<br/>(MCP score_loan / get_loan)"]
    SC --> RT["retrieve<br/>(MCP search_guidance,<br/>per-driver topics)"]
    RT --> EX["explain<br/>(large LLM)"]
    EX --> CE{"check_explanation<br/>numbers, citations,<br/>language"}
    CE -->|"fail, 1 rewrite"| EX
    CE -->|ok| OK2((answered))
    CE -->|fail again| F3((fallback:<br/>template from model numbers))
```

This diagram is also served live from the code at `GET /ai/graph`.

### 6.2 Nodes

| Node | Type | Detail |
|---|---|---|
| `guard_input` | Code | NFKC normalization, 500-character limit, prompt-injection patterns, protected-attribute refusal. **No tokens spent on blocked requests** |
| `route` | Rules, then LLM | A 12-digit loan id, or an explain cue plus ≥ 2 profile values, routes to the Explainer with no LLM call. Otherwise the small model returns `{route, confidence}`; low confidence adds a warning |
| `plan_sql` | LLM (large) | System prompt = rules + schema from MCP + 4 few-shot examples (static, so cacheable). Previous SQL errors are appended on retry |
| `run_sql` | MCP | Validation and execution in the MCP server; errors are fed back, up to 3 attempts |
| `narrate` | LLM (large) | Sees at most 50 rows; must use only those numbers |
| `check_narrative` | Code | Grounding: every number must match a result cell (rounding and %↔fraction allowed); no credit-decision or protected-attribute language |
| `resolve_profile` | Regex / LLM | Extracts loan fields; asks for missing required ones (credit score, LTV, DTI, rate, amount, purpose) |
| `score` | MCP | `score_loan` (what-if) or `get_loan` (existing loan) |
| `retrieve` | MCP | Top-4 drivers → topic + query map (e.g. `dti` → "maximum debt-to-income ratio"), k = 2 each, run concurrently, deduplicated, max 6 passages |
| `explain` | LLM (large) | Structured `RiskExplanation {summary, drivers[{feature, explanation, citation_ids}], caveats, confidence}` |
| `check_explanation` | Code | Numbers grounded in profile/score/drivers/passages; citation ids must be retrieved ids; no decision language |

### 6.3 LLM gateway ✅

| Aspect | Design |
|---|---|
| Providers | OpenAI `gpt-6-luna` (primary), then Groq, then OpenRouter (fallbacks), all OpenAI-compatible. Large model for SQL and explanations, small model for routing |
| Output | JSON mode plus Pydantic validation. One repair round with the validation error; then the next provider |
| Retries | 429, 5xx and timeouts: 2 retries, exponential backoff with jitter, honors `Retry-After`, 30 s timeout |
| Native tool calling | Not used (unreliable on free models); the graph decides which tool runs |
| Cache | SQLite, keyed by role + prompts + schema + `data_version` |
| Logging | Every call goes to `llm_calls` (trace id, node, provider, model, tokens, latency, status, cache hit) for the token/cost report |
| Concurrency | At most 4 agent requests at once (free-tier limits), 60 s overall timeout per request |

### 6.4 Final 🔜

- Human-in-the-loop interrupts with a LangGraph checkpointer: confirm expensive queries; flag low-confidence answers for review.
- Multi-turn follow-ups (`thread_id`) for the chat page.
- Golden set expanded from 15 to ~50 questions; LLM-judge rubric for explanations with ~20% human spot checks; both run in CI on every prompt change.

---

## 7. RAG architecture ✅

```mermaid
flowchart LR
    Y["corpus.yaml<br/>11 sections + topics"] --> F["fetch<br/>(cached HTML, polite delay)"]
    F --> PZ["parse main content div<br/>split by subheading,<br/>drop in-page navigation"]
    PZ --> CH["chunk: 220 words,<br/>40 overlap,<br/>prefixed with section + subheading"]
    CH --> H{"content hash<br/>seen before?"}
    H -->|yes| RU["reuse vector"]
    H -->|no| EM["embed: bge-small-en-v1.5<br/>(fastembed, local ONNX, 384-d)"]
    RU & EM --> W["write rag/corpus_ver/<br/>chunks.parquet + embeddings.npy"]
    W --> PT["flip rag/current.json"]
    PT --> Q["query time: embed query →<br/>topic filter → cosine top-k"]
```

| Item | PoC ✅ | Final 🔜 |
|---|---|---|
| Corpus | 11 Selling Guide sections (credit score, DTI, LTV, mortgage insurance, cash-out and limited cash-out refinance, occupancy, HomeReady, manufactured housing) → 92 chunks | Add the Eligibility Matrix and the loan-performance data glossary |
| Embeddings | Local `BAAI/bge-small-en-v1.5`: free, no rate limits, baked into the Docker image | Same |
| Index | Exact cosine search on a normalized numpy matrix (fast at this size, no extra service, ~1 MB) | Same; switch to Chroma/pgvector only if the corpus exceeds ~50k chunks |
| Retrieval | Driver → topic filter + query phrase, k = 2 per driver | Add hybrid keyword search if evaluation shows misses |
| Citations | Only retrieved chunk ids accepted; URL + effective date stored | Same |
| Evaluation | Manual spot checks | ~30 labeled driver queries; hit rate @k |
| Versioning | `corpus_version` = hash of model name + chunk hashes; unchanged corpus = no-op | Daily `rag_refresh` task |

---

## 8. Guardrails ✅

| Stage | Mechanism | On failure |
|---|---|---|
| Input | Length, normalization, injection patterns, protected-attribute terms | Refusal message, no LLM call |
| Routing | Out-of-scope class | Polite refusal |
| SQL | Two-layer gate (section 5.3) | Error fed back (≤ 3 tries), then the SQL is shown for manual review |
| Output | Number grounding, citation allowlist, no credit-decision language, no protected-attribute language | 1 rewrite, then a deterministic fallback |
| Fair lending | No protected attributes in data or features; HMDA labeled as context | — |
| LLM outage | Retry → other provider → deterministic answer | Clearly labeled fallback |

Test coverage: 7 injection, 8 protected-attribute and 7 legitimate inputs; grounding and decision-language cases; 25-item red-team set in four attack types in `eval/sets.py`.

---

## 9. API (contract C4) ✅

| Method | Path | Purpose | LLM | Target p95 |
|---|---|---|---|---|
| POST | `/score` | Score a loan profile → PD, decile, 5 drivers | No | < 1 s (measured ~15 ms warm) |
| POST | `/ask` | Question → answer + SQL + rows + grounding flag | Yes | < 10 s |
| POST | `/explain` | Profile or loan id → score + explanation + citations | Yes | < 10 s |
| GET | `/health` | Model, data and corpus versions; MCP and LLM status | No | — |
| GET | `/ai/graph` | Agent graph as Mermaid | No | — |

Every response carries a `trace_id` (also in the `X-Trace-Id` header) that links API logs, MCP tool calls and LLM calls. `/score` validates ranges and codes and rejects unknown fields.

---

## 10. Deployment

> **As built (I3, #40):** the API runs as two containers, staging and production, on the API instance (EC2) behind Caddy, not on Render, and its keys are in Parameter Store, not Render environment variables. The Streamlit app runs there too, one container per environment, not on Streamlit Community Cloud. See [Architecture: Environments](../docs/architecture.md#environments-staging-and-production) and [Operations: Secrets](../docs/operations.md#secrets). The plan below is kept as written.

```mermaid
flowchart LR
    GH["GitHub main"] -->|"GitHub Actions:<br/>ruff, pytest, docker build"| IMG["Docker image<br/>loansight-ai"]
    IMG --> RD["Render web service<br/>(≥ 1 GB RAM)"]
    S3[("S3: serving/, models/, rag/")] -->|"pulled at startup<br/>(read-only IAM key)"| RD
    ST["Streamlit Community Cloud"] -->|HTTPS| RD
    RD --> LLM["OpenAI / Groq / OpenRouter"]
```

| | PoC ✅ | Final 🔜 (with Dany) |
|---|---|---|
| Runtime | Local uvicorn or Docker; artifacts mounted at `/app/var` | Render web service; artifacts synced from S3 at startup and on pointer change |
| Image | `python:3.11-slim`, non-root user, embedding model baked in, health check, ~1.7 GB | Same, plus an S3 sync step |
| Processes | 1 uvicorn worker + MCP stdio subprocess | Same |
| Memory (measured) | ~570 MB: API 236 MB + MCP 400 MB, on small data | Plan ≥ 1 GB: **Render free/512 MB is not enough** |
| Secrets | `.env` (gitignored) | Render environment variables, GitHub Actions secrets |
| CI | Local pytest + ruff | GitHub Actions on every PR |

---

## 11. Observability and cost

| Log | Content | Use |
|---|---|---|
| API log (JSON) | endpoint, trace id, status, route, grounded, latency | p50/p95 latency, error rates |
| `tool_calls.jsonl` | tool, args, executed SQL, rows, latency, data version | Audit of every data access |
| `llm_calls` (SQLite) | node, provider, model, tokens in/out, latency, cache hit, errors | Token and cost report, cache hit rate |

Free models cost $0. The report shows tokens per request type and what the same usage would cost on a comparable paid model.

---

## 12. Testing and evaluation

| Suite | PoC ✅ | Final 🔜 |
|---|---|---|
| Label logic | 12 edge cases (forbearance, cure-then-prepay, window boundary, each zero-balance code) | + checks against the real-sample rates (2020Q1 conditional ≈ 4.35%) |
| Model | Sign recovery, exact decomposition, JSON round-trip, decile monotonicity, promotion rule | + out-of-time report on real data |
| SQL safety | 28 attacks rejected | + fuzzing |
| Guardrails | 28 cases | + red-team in CI |
| Agents | 13 graph tests (every route and fallback) with a scripted LLM | + recorded real-LLM responses |
| API / MCP | Contract tests + real stdio subprocess end to end | + deployed smoke test |
| LLM quality | Harness built: golden set (15, execution accuracy), red team (12, blocked rate) | ~50 golden questions, target ≥ 85% execution accuracy; explainer rubric ≥ 4/5 |

---

## 13. Roadmap to the final delivery

| Dates | Work | Owner |
|---|---|---|
| Dec 6 | PoC on real samples (2019Q1 → 2020Q1, 2021Q1) + first live-LLM golden/red-team run | Kahan |
| Dec 7–9 | Airflow DAGs: ingestion (Julio); `score_and_publish`, `model_retrain`, `rag_refresh` (Kahan); S3 layout | Julio, Kahan |
| Dec 8–10 | Full 12-quarter training, XGBoost + SHAP comparison, MLflow | Kahan |
| Dec 9–11 | HMDA context (C1b) end to end; early-warning model if approved | Julio, Kahan |
| Dec 10–13 | HITL interrupts, multi-turn chat, golden set to ~50, LLM judge, CI | Kahan |
| Dec 11–15 | Render deployment (≥ 1 GB), S3 artifact sync, Streamlit integration | Dany, Kahan |
| Dec 15–18 | Load test, token/cost report, Codelab and video | All |

## 14. Open decisions

1. **Early-warning model** for the watchlist (section 4.2): add it for the final?
2. **Spark vs DuckDB** for the quarterly transformation (Julio).
3. **Render plan** with ≥ 1 GB RAM, or another host (Dany).
4. **Sharing samples:** Dany's existing `*_sample.parquet` files via S3/Drive, to avoid hours of re-downloading.
