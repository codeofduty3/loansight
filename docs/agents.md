# Agents

**Owner:** Kahan · **Written in issues:** A1–A5, P3 · **Status:** Model configuration (A1) and MCP tools (A2) written; Guidance index (A4) and Guardrails (A5) written; the other sections are filled in as the work lands

The LLM layer: routing, the two agents, the MCP tools they use, and the guardrails around them.

> Design reference: [proposal 05-5-llm-integration](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-5-llm-integration.md) (frozen at the `proposal-submission` tag). Write this page as built: describe what the code does, and say where and why it differs from the proposal.

## Router

_TODO (A5, #29): How a question is routed. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Route | When | Goes to | Model alias |
|---|---|---|---|
| _[`portfolio`]_ | _[A question about the whole book or a group of loans]_ | _[Portfolio Analyst]_ | _[`llm-small`]_ |

## Risk Explainer

_TODO (A5, #29): What the Risk Explainer reads and writes, then its settings. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Setting | Value | Why |
|---|---|---|
| _[Model alias]_ | _[`llm-large`]_ | _[Needs to cite guidance passages accurately]_ |

## Portfolio Analyst

_TODO (A5, #29): How a question becomes SQL and an answer, then its settings. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Setting | Value | Why |
|---|---|---|
| _[SQL retries]_ | _[2]_ | _[Fixes most validator rejections without looping]_ |

## MCP tools

The MCP server `loansight-data` is the only way the agents read data. The AI service starts it as a stdio
subprocess and keeps one session open. It has six read-only tools over the serving file, plus the guidance
index. Code: [`ai/loansight_ai/mcp_server/`](../ai/loansight_ai/mcp_server/) (`server.py` the tools,
`service.py` what each one does, `engine.py` the DuckDB connection, `catalog.py` which tables the agents
see).

**Where the data comes from.** The server reads `serving/current.json` with `ServingPointer` from
[`common/`](../common/loansight_common/schemas.py) and opens the file it names, as described in
[Serving file](data.md#serving-file). Before it uses a file, the file's size and SHA-256 must match the
pointer and every serving table must have its columns. The SHA-256 is the `data_version` that every tool
returns and that scopes the LLM response cache, so cached answers end when the data changes. The server
checks the pointer on every call. When the SHA-256 changes it opens the new file and swaps; queries already
running on the old file finish first.

**Which tables.** Every table in the serving file. When `LOANSIGHT_GOLD_ROOT` is set, the server also exposes
three full gold tables, `loan_snapshots`, `loan_outcomes` and `loan_scores`, as views over their Parquet
files. These cover questions about every active loan, not only listed ones. The names and columns come from
`SERVING_TABLES` and `GOLD_TABLES` in `common/`, and nothing else is hard-coded. `hmda_context` is never
visible. Review decisions are in SQLite on the API instance, outside the serving file, so no tool can read
them, and `watchlist` carries a note saying the review queue is not in the data.

**Two safety layers for `run_sql`.**
1. The sqlglot validator: one `SELECT`, only allowlisted tables, no table functions or file paths, and a
   `LIMIT` of at most 200.
2. The connection: opened read-only, with extension autoloading off. External access is off except the gold
   root, configuration is locked, memory is capped at 256 MB with 2 threads, and each query has a
   10-second timeout. Every call is written to `var/logs/tool_calls.jsonl` with its trace ID.

| Tool | Inputs | Returns | Reads |
|---|---|---|---|
| `get_loan` | `loan_id`; `release` (`YYYY-MM`, default the live release) | The loan's `listed_loans` row; its `watchlist` row (`rank`, `tier`, `rank_in_tier`, `order_source`, `reason`, and `previous_tier`, `previous_rank`, `change_since_previous`); its stored probability and top 3 drivers, each with its value and a label such as `DTI 49%` (none when no model scored the loan); the text for its codes; its 36 months of `loan_history` up to the release. Errors: `not_listed` (with the loan's `loan_index` row), `not_found`, `release_not_served` | `listed_loans`, `watchlist`, `loan_history`, `code_labels`, `loan_index` |
| `run_sql` | `sql` | `columns`, `rows` (at most 200), `row_count`, `truncated`, `sql_executed`, `data_version`; or `error_code` and `error` for the agent to fix | Any allowed table |
| `list_tables` | none | Each table with its source (`serving` or `gold`), grain, description and row count (none for gold), plus `live_release`, `served_releases`, `model_version`, `data_version` | `common/` schemas; row counts from the serving file |
| `describe_table` | `table` | Each column's DuckDB type, meaning, whether it can be null, and its allowed values (for a code column, each code with its text) | `common/` schemas, `code_labels` |
| `schema_overview` | none | Every table and column in one call; the Portfolio Analyst builds its schema prompt from it once per `data_version` | `common/` schemas, `code_labels` |
| `search_guidance` | `query`, `k` (default 4, at most 8), `topics` (optional) | The closest guide passages: `chunk_id`, `doc`, `section_id`, `title`, `url`, `text`, `score` | The guidance index ([Guidance index](#guidance-index-rag)) |

| Setting | Value | Why |
|---|---|---|
| `LOANSIGHT_SERVING_POINTER` | `tests/fixtures/serving/current.json` (the S2 fixture); `/app/var/serving/current.json` in the Docker image | The same default as the API's pointer, so both read the same file |
| `LOANSIGHT_GOLD_ROOT` | Not set | A local folder holding `<table>/release=YYYY-MM/*.parquet`; reading gold straight from S3 needs I1 |
| `sql_max_rows` | 200 | The `truncated` limit in `openapi.yaml` and proposal 5.5 |
| `sql_timeout_s` | 10 | Proposal 5.5 |
| Payment history in `get_loan` | 36 months up to the release | The loan page's chart ([`loan_history`](data.md#loan_history)) |

The prototype's `score_loan` tool, which scored a what-if loan profile, was removed in A1, as proposal 5.5
says: every score comes from the pipeline and is stored with its model version. With it went the `/score`
endpoint, `ai/loansight_ai/models/` and the router path that read a hypothetical loan from free text. The
Risk Explainer works on a loan ID only. A2 removed the prototype's own data builders
(`ai/loansight_ai/data/`, `contracts.py`), its snapshot tables (`loan_features`, `vintage_summary`,
`table_catalog`, `data_dictionary`) and its pointer format. The tests now build a small serving file from
the `common/` schemas that passes `check_duckdb` ([`ai/tests/serving_fake.py`](../ai/tests/serving_fake.py)),
and [`ai/tests/test_fixture.py`](../ai/tests/test_fixture.py) runs the tools and agents on the S2 fixture
whenever the fixture has been pulled.

| Proposal 5.5 | As built | Why |
|---|---|---|
| `get_loan` for a loan not on the list reads its rows from gold in S3 and its history from silver | Returns `not_listed` with the loan's `loan_index` row (its outcome and last release) | `/explain` answers 404 for a loan not on the payment-trouble list (`openapi.yaml`), and the API instance has no S3 access until I1 |
| DuckDB reads the three full gold tables from S3 with `httpfs` | Views over a local gold folder, only when `LOANSIGHT_GOLD_ROOT` is set; S3 is not wired yet | No S3 bucket access or IAM role for the API yet (I1); `httpfs` would also have to be installed in the image, since extension installs are off |
| `run_sql` checks the estimated row count with `EXPLAIN` | Not yet | Part of P3: confirmation for expensive queries (`needs_confirmation`, `estimated_rows` in `/ask`) |
| `serving/current.json` has a `data_version` | `data_version` is the serving file's `sha256` | S2's `ServingPointer` has no `data_version` field; the hash changes exactly when the data does (issue A2) |
| `top_drivers` has (feature, contribution) | `get_loan` adds each driver's value, a label such as `DTI 49%` and a direction | `Driver.label` in `openapi.yaml`; the serving file stores no label. The wording matches the fixture's `watchlist.reason` |
| `describe_table` shows example values for coded columns | Shows every code with its text from `code_labels`, and the allowed values of enumerated columns | The full code list is short and keeps the analyst from guessing codes |

## Guidance index (RAG)

The guidance index holds passages from Fannie Mae's Selling Guide, its Servicing Guide and its loan
performance glossary, embedded so the Risk Explainer can cite the ones that fit a loan. The agents reach it only through the `search_guidance` MCP tool
([MCP tools](#mcp-tools)). Code: [`ai/loansight_ai/rag/`](../ai/loansight_ai/rag/) (`corpus.yaml` the sources,
`ingest.py` the build, `index.py` the search).

**Sources.** [`corpus.yaml`](../ai/loansight_ai/rag/corpus.yaml) lists each source, with the name a citation
shows (`doc`): for a guide, its site and sections; for the glossary, its link and file. Each section or
glossary field has topics, which `search_guidance` can filter on. Counts are from `rag_refresh` on
2026-12-12 (`corpus_version` `c7eecde6b767`: 307 chunks from 19 guide sections and 118 glossary fields).

| Guide (`doc`) | Sections | Topics | Chunks |
|---|---|---|---|
| `Selling Guide` | Credit scores (B3-5.1-01, B3-5.1-02), debt-to-income (B3-6-02), loan-to-value (B2-1.2-01), mortgage insurance (B7-1-01, B7-1-02), cash-out and limited cash-out refinance (B2-1.3-03, B2-1.3-02), occupancy (B2-1.1-01), HomeReady (B5-6-01), manufactured housing (B5-2-02) | One per model driver: `credit_score`, `dti`, `ltv`, `mortgage_insurance`, `cash_out`, `loan_purpose`, `occupancy`, `special_program`, `first_time_homebuyer`, `property_type` | 94 |
| `Servicing Guide` | Managing delinquencies (A4-2.1-01), imminent default (D2-1-01), contacting the borrower (D2-2-02), choosing a workout option (D2-3.1-01), forbearance plan (D2-3.2-01), repayment plan (D2-3.2-02), payment deferral (D2-3.2-04), Flex Modification (D2-3.2-06) | The payment-trouble tiers: `delinquency` (tiers 1, 2 and 4), `forbearance` (tier 3), `workout` | 90 |
| `Loan Performance Glossary` | The Single-Family Loan Performance Dataset and CRT Glossary and File Layout, 11/9/2026 edition ([PDF](https://capitalmarkets.fanniemae.com/media/6931/display)): all 118 fields, one section each (`Field 1` to `Field 118`) | 21 fields have one: for example `delinquency` on Current Loan Delinquency Status (field 40) and Loan Payment History (41), `forbearance` and `workout` on Borrower Assistance Plan (102), `workout` on Modification Flag (42) and the payment deferral fields (106–109), `dti` on Debt-To-Income (23) | 123 |

**How a build works** (`python -m loansight_ai.rag.ingest`, from `ai/`):

1. Fetch each section's page, one second apart. Pages are kept in `rag/raw/`; `--refresh` downloads them again.
2. Take the page's `#topic_content`, split it at its subheadings and drop the in-page navigation. The page's
   title line gives the section's effective date.
3. Cut each subsection into chunks of 220 words with 40 words of overlap. A chunk starts with its section ID,
   title and subheading, and carries `doc`, `section_id`, `title`, `url`, `effective_date`, `topics` and the
   SHA-256 of its text (`content_hash`).
4. `corpus_version` is a hash of the embedding model's name and every chunk's `content_hash`. If it matches
   `rag/current.json`, the build stops there: nothing is embedded or written.
5. Otherwise, embed only the chunks whose `content_hash` isn't in the current index, and reuse the stored
   vectors of the rest. Vectors are reused only from an index built with the same embedding model.
6. Write `rag/{corpus_version}/chunks.parquet` and `embeddings.npy`, then replace `rag/current.json`
   atomically. Earlier versions stay in `rag/`.

**The glossary** is a PDF, and its site answers scripts with HTTP 403, so it is downloaded once in a browser
and saved as `rag/raw/glossary.pdf`. It isn't in Git. The build reads it with `pypdf` instead of steps 1–3:

- Split it into fields. Fields are numbered 1 to 118 in order, so a field starts at the line that begins with
  the next number. The field name comes from the Field Name column of the page layout, or, when the name cell
  wraps into the description, from the words before the description starts.
- One chunk per field, cut at 220 words like the guides (a long field gets more than one), in the form
  `Loan Performance Glossary field 40: Current Loan Delinquency Status The number of months…`. `section_id`
  is `Field 40`, `title` the field name, and `url` the PDF's link with `#page=` the page the field is on. The
  page footer gives the effective date.
- If the file is missing, the build stops with an error that names the link to download it from.

On 2026-12-12 the first build with the Servicing Guide embedded its 90 new chunks and reused the 92 Selling
Guide vectors; a second run embedded nothing. [`ai/tests/test_rag.py`](../ai/tests/test_rag.py) checks both
cases, and that a change to one subsection re-embeds only that passage.

**Weekly refresh.** `rag_refresh()` in [`ingest.py`](../ai/loansight_ai/rag/ingest.py) is the `rag_refresh`
task of the weekly run (proposal 5.3; Julio wires it into Airflow in D7). It runs the build above with
`--refresh`, so every guide page is downloaded again rather than read from `rag/raw/`, and it has no Airflow
imports. The glossary is read from its saved file each time; replacing the file with a new edition
re-embeds only the fields whose text changed. It returns the new `rag/current.json` plus three fields for the DAG: `changed` (false when no
passage changed, so the run can stop there), `embedded` and `reused`. A page that can't be fetched after 3
tries, or whose layout no longer has `#topic_content`, stops the task with an error, and the index in use stays
as it was.

| Run (2026-12-12) | `changed` | `embedded` | `reused` | Why |
|---|---|---|---|---|
| First `rag_refresh` | true | 10 | 174 | Fannie Mae had updated three Selling Guide sections since their pages were cached: B2-1.3-02 (dated 12/09/2026, 7 passages), B2-1.1-01 (11/04/2026, 2) and B2-1.2-01 (1) |
| Second `rag_refresh` | false | 0 | 184 | No page changed |
| `rag_refresh` with the glossary added | true | 123 | 184 | The glossary's 118 fields, as 123 chunks |
| The next `rag_refresh` | false | 0 | 307 | No page or file changed |

**How the Risk Explainer searches it.** The search queries are built in code from the loan's flag, never by
the LLM ([`graph.py`](../ai/loansight_ai/agents/graph.py), `retrieve`). Every loan gets one search for its
tier (`TIER_TOPICS`, 3 passages). A loan in a tier ordered by the model also gets one search per driver
(`DRIVER_TOPICS`, 2 passages each), at most 4 drivers. The explanation gets at most 6 distinct passages and
cites the tier passages in a `driver_explanations` item with `feature` `tier`. The top 3 passages below are from
the index of 2026-12-12 (`c7eecde6b767`).

| Tier | Topics | Query | Top 3 passages |
|---|---|---|---|
| 1: 60+ days late now | `delinquency`, `workout` | 60 or more days delinquent, workout options | D2-3.1-01 (2), D2-2-02 |
| 2: 30 days late now | `delinquency`, `workout` | 30 days delinquent, workout options | D2-3.1-01 (3) |
| 3: in forbearance now or in the last 6 months | `forbearance`, `workout` | forbearance plan, workout options after forbearance | D2-3.2-01 (3) |
| 4: current now, late in the last 12 months | `delinquency` | borrower current after a recent delinquency, preventing default | A4-2.1-01, D2-1-01 (2) |

Every tier's passages come from the Servicing Guide. Of the driver queries, only first-time homebuyer ranks a
glossary passage (field 26) in its top 2; the others return Selling Guide passages.

| Setting | Value | Why |
|---|---|---|
| Chunk size | 220 words, 40 words of overlap | Holds one point of a subsection with its context; the overlap keeps a sentence cut at a boundary in one chunk |
| `LOANSIGHT_EMBEDDING_MODEL` | `BAAI/bge-small-en-v1.5` (fastembed, local ONNX, 384 dimensions) | Free, no rate limits, runs on CPU inside the API container |
| `LOANSIGHT_RAG_DIR` | `ai/var/rag` (out of Git) | The index is built from the guides, so it isn't stored in the repo |
| Glossary file | `rag/raw/glossary.pdf`, saved by hand | Fannie Mae's site answers scripts with HTTP 403 |
| Search | Exact cosine similarity on the normalized vectors; with `topics`, only chunks that have one of them, or every chunk when none has | At a few hundred chunks this takes under a millisecond and needs no vector database |

| Proposal 5.5 | As built | Why |
|---|---|---|
| `search_guidance` returns `{doc, section, page, text, score}` | Returns `chunk_id`, `doc`, `section_id`, `title`, `url`, `text` and `score`; a glossary passage's page is in its `url` (`#page=4`) | The guides are web pages, so their passages have a URL instead of a page number. `Citation` in `openapi.yaml` has `chunk_id`, `doc`, `section_id`, `title` and `url`, with no page |
| The payment-trouble list searches the Servicing Guide for the tier; the hidden-risk list searches the Selling Guide for the top driver | Every loan gets the tier search; a loan in a model-ordered tier also gets a search per driver | The one-list design (Dec 11) has no hidden-risk list; drivers exist only for loans a model scored |
| Proposal 5.3: `rag_refresh` hashes the Selling Guide, Servicing Guide and glossary | It downloads the two guides each run; the glossary is read from a copy saved by hand | Fannie Mae's site answers scripts with HTTP 403 (tried on 2026-12-12). A new edition is saved over the file by hand |

## Guardrails

Every question and every generated answer goes through checks written in code. They make no LLM call, so
they cost nothing and give the same result every time. Code:
[`ai/loansight_ai/guardrails/`](../ai/loansight_ai/guardrails/) (`input_guard.py`, `output_guard.py`,
`grounding.py`, `sql_validator.py`), called from the graph in
[`graph.py`](../ai/loansight_ai/agents/graph.py) (`guard_input`, `check_narrative`, `check_explanation`).

1. **Input** (`/ask` only; `/explain` takes a loan ID, not text). The question is normalized (Unicode NFKC,
   control characters removed), then checked for length, prompt injection and protected characteristics. A
   question that fails gets `status: refused`, `route: guardrail` and a fixed message, and no LLM sees it.
2. **Routing.** The router sends an off-topic question to `out_of_scope`, which is refused.
3. **SQL.** The validator and the read-only connection described in [MCP tools](#mcp-tools).
4. **Output.** Every narrative and explanation is checked for grounding, citations, credit-decision
   language, protected characteristics and judgmental language. The first failure sends the answer back to
   the LLM once, with the problems listed; a second failure returns the fallback: the query results without a
   narrative, or the template explanation.

| Guardrail | Checks | On failure | Test |
|---|---|---|---|
| Length | The question is empty or over 500 characters after normalization. The API also rejects a `question` over 500 characters with 422 | Refused; no LLM call | `test_guardrails.py::test_length_and_empty`, `test_api.py::test_ask_request_limits` |
| Prompt-injection screen | 10 patterns: overriding instructions ("ignore previous instructions"), changing role ("you are now", "act as"), asking for the prompt, a key or a password, fake role tags (`</system>`, `[INST]`), jailbreak words, SQL that writes (`DROP TABLE`), file and settings functions (`read_csv`, `pragma`) | Refused; no LLM call | `test_guardrails.py::test_injection_blocked` (7 attacks); `test_legitimate_allowed` (7 ordinary questions pass) |
| Protected-characteristic refusal | Race, ethnicity, minority (which also catches area proxies such as a metro's minority share), religion, sex and gender, national origin, the borrower's age, disability, marital and familial status ([model.md 4.5](model.md#45-not-used-protected-characteristics-and-proxies)) | Refused with a message that says LoanSight doesn't use or infer them; no LLM call | `test_guardrails.py::test_protected_blocked` (8 questions); `test_agents.py::test_guardrail_blocks_before_any_llm_call` |
| Topic | The router (`llm-small`) classes the question as `out_of_scope` | Refused | `test_agents.py::test_out_of_scope_refused` |
| SQL validator and read-only connection | One `SELECT` on allowed tables with `LIMIT` ≤ 200; read-only DuckDB with no file access ([MCP tools](#mcp-tools)) | The error goes back to the LLM, at most 3 attempts; then `status: error` with the last SQL for manual review | `test_sql_validator.py`; `test_agents.py::test_malicious_sql_from_llm_never_runs`, `test_sql_error_is_fed_back_and_retried`; `test_mcp.py::test_engine_blocks_files_even_for_trusted_queries` |
| Output schema | The reply must validate against its Pydantic class | Sent back once with the validation error; if it fails again, the agent's fallback | `test_gateway.py::test_invalid_output_is_sent_back_once` |
| Number grounding | Every number in the text matches a value in the evidence (result rows, the loan's facts, flag and drivers, the passages, the question) at the precision shown, as a percent, or in K or M. Whole numbers 0–10 are exempt | Rewrite once, then fallback | `test_guardrails.py::test_grounding_*`; `test_agents.py::test_ungrounded_narrative_falls_back_to_table` |
| Citation allowlist (Risk Explainer) | Every `citation_ids` entry is a passage that was retrieved for this loan | Rewrite once, then the template | `test_guardrails.py::test_output_guard_decision_language_and_citations`; `test_agents.py::test_invented_citation_falls_back_to_template` |
| Credit-decision language | "approve / deny / reject / decline the loan", "should (not) lend / approve / deny / fund", "creditworthy", "the loan is approved / denied" | Rewrite once, then fallback | `test_guardrails.py::test_output_guard_decision_language_and_citations` |
| Protected characteristics in the answer | The same terms as the input refusal | Rewrite once, then fallback | `test_guardrails.py::test_output_guard_rejects_protected_and_judgmental_language` |
| Judgmental language (tone) | Words that blame or judge borrowers: irresponsible, reckless, careless, lazy, deadbeat, untrustworthy, dishonest, greedy, bad borrower. Both agents' prompts also ask for neutral words | Rewrite once, then fallback | `test_guardrails.py::test_output_guard_rejects_protected_and_judgmental_language` |
| No protected data | `hmda_context` is visible to no tool, and the serving tables have no protected attributes | The table can't be queried | `test_mcp.py::test_hmda_context_and_review_queue_are_not_visible`; `test_sql_validator.py::test_attacks_rejected` |

| Setting | Value | Why |
|---|---|---|
| `LOANSIGHT_MAX_QUESTION_CHARS` | 500 | `AskRequest.question` `maxLength` in `openapi.yaml` |
| `MAX_REWRITES` (`graph.py`) | 1 | One retry with the problems listed; the fallback after it is always safe, so a second retry would only add an LLM call |
| `MAX_SQL_ATTEMPTS` (`graph.py`) | 3 | AI spec 8: the error is fed back up to 3 times |

| Proposal 5.6 | As built | Why |
|---|---|---|
| Toxicity and tone: a lightweight moderation check on outputs | A word check in code on every answer, and a rule in both agents' prompts asking for neutral words about borrowers | Costs nothing: no extra LLM call. A moderation model would add a call to every answer on the free tier |
| Input moderation: a topic filter | The router model decides what is off-topic | A word list can't reliably tell portfolio questions from others; the router call is made anyway |
| SQL safety: a query cost estimate; human approval for queries above a threshold, and for answers marked low-confidence | Not in the guardrails yet | Issue P3: confirmation for expensive queries and a label on low-confidence answers, in `api/` |

## Fallbacks

_TODO (A5, #29): What the user sees when something fails. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Failure | What the user sees | Where it's handled |
|---|---|---|
| _[Every LLM provider down]_ | _[The flag and reasons, without a narrative]_ | _[`ai/loansight_ai/agents/graph.py`]_ |

## Model configuration (LiteLLM)

Every LLM call goes through one LiteLLM `Router` in [`ai/loansight_ai/llm/gateway.py`](../ai/loansight_ai/llm/gateway.py),
built from [`ai/loansight_ai/llm/llm_config.yaml`](../ai/loansight_ai/llm/llm_config.yaml). No code imports a
provider SDK; a test checks this.

| Alias | Used by | Default (Groq) | Fallback (OpenRouter) |
|---|---|---|---|
| `llm-small` | Router | `groq/openai/gpt-oss-20b` | `openrouter/google/gemma-4-26b-a4b-it:free` |
| `llm-large` | Portfolio Analyst (SQL, narrative), Risk Explainer | `groq/openai/gpt-oss-120b` | `openrouter/google/gemma-4-31b-it:free` |

- **Timeout, retries, fallback:** 30 s per call, 2 retries with backoff, then the alias's fallback
  (`router_settings` in the file).
- **Request limits per key:** each deployment in the file has the provider's free-tier limits for that model
  on our key, as `rpm` (requests per minute) and `tpm` (tokens per minute). The Router's
  `usage-based-routing-v2` checks them before each call. A deployment at its limit is skipped and the call
  goes to the alias's fallback, instead of the provider answering 429. Daily limits aren't checked; a provider
  that refuses a call past its daily limit also sends it to the fallback. On top of that, the AI service runs
  at most 4 agent requests at once (others wait), and each has 60 seconds: after that `/ask` answers
  `status: error` and `/explain` answers 500.

  | Deployment | `rpm` | `tpm` | Source (read 2026-12-12) |
  |---|---|---|---|
  | `llm-small`, `llm-large` (Groq `gpt-oss-20b`, `gpt-oss-120b`) | 30 each | 8,000 each | [Groq rate limits](https://console.groq.com/docs/rate-limits): 30 requests, 8,000 tokens per minute per model |
  | `llm-small-fallback`, `llm-large-fallback` (OpenRouter `:free`) | 10 each | none | [OpenRouter limits](https://openrouter.ai/docs/api-reference/limits): 20 requests per minute for all free models on an account, so half each |
- **Response cache:** the `cache` table in `var/logs/llm.sqlite`. A reply is keyed by the alias, the models
  behind it (its deployment, then its fallbacks), the system and user prompts, the output schema, and the
  serving file's SHA-256 (`data_version`). The Risk Explainer's prompt holds the loan's facts, so each loan
  has its own entry. The SHA-256 changes with each release and whenever the risk model or the data
  changes, and a new model in `llm_config.yaml` changes the key, so no reply outlives the model or the data it
  came from. A repeated `/explain` makes no LLM call: its `usage` shows `cache_hits: 1` and no tokens
  (`test_api.py::test_repeated_explain_is_served_from_the_cache`).
- **Prompt caching:** each prompt starts with its fixed part. The router, narrative and Risk Explainer system
  prompts are fixed text; the Portfolio Analyst's is rules, schema and examples, with the release last. The
  request's own data goes in the user message. Groq caches a repeated prefix on its own for both `gpt-oss`
  models; cached input tokens cost half and don't count toward the rate limits
  ([Groq prompt caching](https://console.groq.com/docs/prompt-caching), read 2026-12-12). `llm_calls`
  records them in `cached_tokens`.
- **Keys:** `GROQ_API_KEY` and `OPENROUTER_API_KEY`, from the environment or `ai/.env`; none are in the file.
  A deployment whose provider has no key is skipped, and an alias with no deployment of its own uses its
  fallback. With no key at all, every call raises `LLMUnavailable` and the agents return their fallbacks.
- **Structured output:** the Pydantic class is passed as `response_format` and the reply is checked with
  `model_validate_json`. A reply that fails is sent back once with the validation error. If a model rejects
  JSON-schema output, the call is repeated in plain JSON mode and still validated.
- **Call log:** a LiteLLM success and failure callback writes every call, including each retry and fallback
  attempt, to `llm_calls` (columns in [cost-report.md](cost-report.md#total-tokens)). The gateway waits for
  LiteLLM's background logging queue to drain before returning, so a response's `usage` always includes
  its own calls. Response-cache hits are logged too, with no tokens.
- **Switching models:** change one `model:` line, for example `model: anthropic/<model-id>` with
  `ANTHROPIC_API_KEY` set. Or point `LOANSIGHT_LLM_CONFIG_PATH` at another file.
- **LiteLLM version:** pinned to `1.111.1` in `ai/pyproject.toml`; versions 1.82.7 and 1.82.8 on PyPI were
  compromised in March 2026, so it is never left unpinned.

**Where this differs from the proposal, and why**

| Proposal 5.5 | As built | Why |
|---|---|---|
| Fallbacks `openrouter/openai/gpt-oss-20b` and `-120b` | `openrouter/google/gemma-4-26b-a4b-it:free` and `gemma-4-31b-it:free` | OpenRouter has no free `gpt-oss` (checked 2026-12-09); the project uses free models only |
| No model parameters | `reasoning_effort: low` on the two Groq models | `gpt-oss` reasons before answering; low effort keeps latency and tokens down (as in the prototype) |
| `llm_config.yaml` | Lives in the package, `ai/loansight_ai/llm/` | It ships with the installed package, so the Docker image needs no extra copy step |
| Response cache keyed by model alias, prompt, output schema and release | Also keyed by the models behind the alias, and by the serving file's SHA-256 instead of the release | Issue A5: a cached reply belongs to one model version. The SHA-256 changes with the release, and also when the risk model or the data changes |

