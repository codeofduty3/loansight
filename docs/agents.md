# Agents

**Owner:** Kahan · **Written in issues:** A1–A5, A8 (#170), P3 · **Status:** Every section written (A1–A5, P3), as built on 2026-12-14; conversation and clarification (#169) as built on 2026-12-16, with a two-question cap; the driver comparison (A8, #170) as built on 2026-12-16

The LLM layer: routing, the two agents, the MCP tools they use, and the guardrails around them.

> Design reference: [proposal 05-5-llm-integration](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-5-llm-integration.md) (frozen at the `proposal-submission` tag). Write this page as built: describe what the code does, and say where and why it differs from the proposal.

## Router

`POST /ask` runs one LangGraph graph ([`graph.py`](../ai/loansight_ai/agents/graph.py), diagram at
`GET /ai/graph`). After the input checks ([Guardrails](#guardrails)), the `route` node picks the agent. A
question that contains a 12-digit number is taken as a loan ID and goes straight to the Risk Explainer with no
LLM call. Any other question goes to the router model, which returns `RouteDecision{route, confidence,
reason}` from a fixed prompt (`ROUTER_SYSTEM` in [`prompts.py`](../ai/loansight_ai/agents/prompts.py)). The
response's `route` field says which way the question went.

**Conversation.** `POST /ask` takes the earlier turns in `history` (`AskTurn`: the question, the answer text shown
for it, and its release; oldest first; at most 5, and a longer list is refused with 422). The router and the
Portfolio Analyst read them as data after the question's own words, so "those loans", "the 5 states" or "the same
release" resolve against the turn they refer to. The router sees the earlier turns the same way, so a follow-up is
routed like the question it refers to. The Risk Explainer does not use them: it takes a loan ID. The server keeps
no session: the app sends the history with every question. The app sends the latest turns that were not refused, so
a refused question never reaches the agents as context. The loan-ID shortcut reads only the current question.

| Route | When | Goes to | Model alias |
|---|---|---|---|
| `guardrail` | The input checks refused the question (before routing) | `status: refused`, with the guardrail's message | none |
| `explainer` | The question contains a 12-digit loan ID | Risk Explainer | none |
| `analyst` | A question the data can answer: loans on the list, tiers, ranks, movement between releases, default rates and balances by state, metro or acquisition year, model versions, flag rates, and general risk questions that name no loan | Portfolio Analyst | `llm-small` |
| `explainer` | Why one loan is on the list, by its ID; or a question about one loan with no ID | Risk Explainer, which asks for the 12-digit loan ID when there is none | `llm-large` (the router that classes it is `llm-small`) |
| `out_of_scope` | Anything else: general chat, advice to approve or deny a borrower, guesses about a person's characteristics, grouping or comparing borrowers by a protected characteristic or a stand-in for one (such as their names), the review queue and review decisions (not in the data) | `status: refused`, with a message saying what LoanSight can answer | `llm-small` |

| Setting | Value | Why |
|---|---|---|
| `LOANSIGHT_ROUTER_MIN_CONFIDENCE` | 0.6 | Below it, the question still goes where the router sent it, with a "low routing confidence" warning |
| Router model unavailable | The question goes to the Portfolio Analyst, with a warning | Proposal 5.5: a data question is the likelier case, and refusing would block every question while a provider is down |

| Proposal 5.5 | As built | Why |
|---|---|---|
| Routes `analyst`, `explainer`, `out_of_scope` | The same three; the response's `route` can also be `guardrail`, and a question about one loan without its ID goes to the Risk Explainer, which asks for the ID | `AskResponse.route` in `openapi.yaml` 0.2.0; the ID request keeps a question about one loan from being sent to SQL (A3) |

## Risk Explainer

The Risk Explainer says why one loan is on the payment-trouble list: its tier and the rule behind it, its
place in the tier and what orders the tier, its payment record and, when a model scored it, the probability and
the main drivers, with guide passages it can cite. It runs for `POST /explain` and for `/ask` questions routed
to it. It reads the stored facts and never scores or flags a loan.

1. `load_loan`: MCP `get_loan` for the loan at the requested release (the live one by default). A loan that is
   not found, not on the list or at a release not served ends here: `/explain` answers 404 and `/ask` answers
   with the reason. For each driver, `get_loan` also gives the typical value of its feature on the list at that
   release, the loan's position against it and the change its weight makes to the odds of default
   ([Typical values](#typical-values-for-the-drivers)).
2. `retrieve`: one `search_guidance` call for the tier and one per driver
   ([How the Risk Explainer searches it](#guidance-index-rag)); at most 6 distinct passages.
3. `explain`: `llm-large` with `EXPLAIN_SYSTEM` and the loan's facts, flag, drivers and passages (each whole, with `for`: the item it was found for, `tier` or a driver's feature); it returns
   `RiskExplanation{narrative, driver_explanations[{feature, explanation, citation_ids}], caveats,
   confidence}`. The tier is explained in an item with `feature` `tier`. Each fact appears once: the narrative gives the tier, rank and probability; the `tier` item gives the payment record; each driver item gives a fact no other item states (rules 2 and 5 of `EXPLAIN_SYSTEM`). Each driver gets one sentence that
   compares its value with the typical value on the list and says what its weight does to the odds of default, in percent. The LLM writes each sentence in its own words and copies the numbers exactly (rule 5 of `EXPLAIN_SYSTEM`). An item whose own search found passages cites at least one of them and says, in the same sentence, what it says that bears on the loan (rule 2); `check_explanation` sends an item that cites none back for a rewrite.
4. `check_explanation`: the output checks ([Guardrails](#guardrails)). Pass: `status: answered`,
   `grounded: true`. Fail: one rewrite with the problems listed, then the template explanation.

The API returns it as `FlagExplanation` with its `citations` ([`responses.py`](../ai/loansight_ai/responses.py),
`openapi.yaml`): each cited passage's `doc`, `section_id` (a guide section such as `B3-5.1-01`, or a glossary
field such as `Field 23`), `title`, `url`, and `page`, the glossary page it is on (null for the guides, which are
web pages). The loan's facts in it (`tier`, `reason`, `order_source`, `pd_calibrated`, `top_drivers`) come
from the serving file, never from the LLM.

| Setting | Value | Why |
|---|---|---|
| Model alias | `llm-large` (`gpt-6.1-sol`) | Moved from `llm-small` (`gpt-6-luna`) in #219 (Dec 18). #164 (Dec 15) had chosen `gpt-6-luna` because one `/explain` took 11.9 s warm on `gpt-6.1-sol`; that time has not been measured again |
| Loan facts sent to the LLM | `LOAN_FACTS` in `graph.py`: ID, acquisition quarter, state, credit score, LTV, DTI, original and current rate and balance, purpose, occupancy, property type, loan age, months behind now, late months in the last 12, months since the last late payment, forbearance now and in the last 6 months, modified, outcome | What the narrative may talk about; the same facts are the grounding evidence |
| Passages | Tier search 3, each driver 2, at most 4 drivers, at most 6 in all, each sent whole (up to 220 words) with the item it was found for | Enough guidance for 3–5 sentences without crowding the prompt. Whole, because the search matched the whole chunk: until Dec 18 only the first 140 words were sent, so the part that matched could be missing |
| `max_tokens` | 8,000, the gateway's `MAX_TOKENS` for every agent call | Reasoning models count their hidden reasoning in it: at 2,000, Gemini 4 Hydrogen used it all in 26 calls of its 60-question run in the provider comparison and returned no text |
| Rewrites | 1 (`MAX_REWRITES`) | Then the template, which is always safe |
| Response cache | Scoped by the serving file's SHA-256 | A repeated `/explain` at the same data costs no tokens ([Model configuration](#model-configuration-litellm)) |
| Explanation cache | An answered `/explain` is kept in memory for the loan, release and serving file (`EXPLAIN_CACHE_SIZE`, 500, least recently asked dropped first). A template fallback is not kept | The app's page keeps the explanation within a browser session; this keeps it across refreshes and new tabs, with no model call and no data lookup. It lasts until the API restarts or a new serving file is switched in |

| Proposal 5.5 | As built | Why |
|---|---|---|
| `FlagExplanation` has `list` (payment-trouble or hidden-risk) | No `list`; `tier` is always set, with `order_source` | The one-list design (Dec 11) has no hidden-risk list (`openapi.yaml` 0.2.0) |
| Explanations cite passages per driver | They also cite the tier's passages, in an item with `feature` `tier` | A loan in a rule-ordered tier has no drivers, so it would have nothing to cite (A4) |
| A driver says it "raises risk" or "lowers risk" | Each driver's sentence gives its value, its place against the typical range of the list (median and the middle half, from the 25th to the 75th percentile), and the change its weight makes to the odds of default, in percent | Readers could not tell whether a value was unusual or how much it mattered; the numbers come from the serving file, never from the LLM |

#### Typical values for the drivers

Each driver of a loan is shown against the loans on the payment-trouble list at the same release.
The values are built at export, not per request: `export_serving` runs `typical_values_sql`
([`serving_sql.py`](../common/loansight_common/serving_sql.py)) over `listed_loans` and writes the
[`typical_values`](data.md#typical_values) table, one row per release and numeric feature, with `count`
and `quantile_cont` at 0.25, 0.5 and 0.75 (the median and the middle half). The query runs one feature at a
time: the single query over every column ran out of the explainer's 256 MB DuckDB limit on staging (Dec 16,
2026). [`comparison.py`](../ai/loansight_ai/mcp_server/comparison.py) reads the table once per serving file
and release (`DataService.typical_values`), and `get_loan` attaches the result to each driver. A serving file
without the table, or a failed read, gives no typical values: the explanation leaves the typical range out
and the failure is logged.

| Field on each driver | Value | Source |
|---|---|---|
| `typical` | `{median, p25, p75, n}` for the driver's feature, `n` the count the percentiles are from | `listed_loans` at the release, the loans on the list with a value for the feature |
| `position` | `below_typical` (value under the 25th percentile), `within_typical` (between the 25th and 75th, both included), `above_typical` (over the 75th); null without a value or a typical value | Compared in code with the loan's own value |
| `contribution` | `coefficient × standardized value`, in log-odds (unchanged; kept for the record, not shown to readers) | `loan_scores.top_drivers` |
| `odds_change_pct` | `(exp(contribution) − 1) × 100`, rounded to a whole percent: the change in the odds of default the term causes, against a loan at the model's average for that feature. The LLM words the sentence itself, with the number as given: "reduces the odds of default by 4%" or "raises the odds of default by 125%"; under 1% the odds are about unchanged. The model does not compute the number: it copies it | Computed in code from the unrounded `contribution` |
| `odds_multiplier` | `exp(contribution)`, rounded to 2 decimals; kept in the payload, not shown to readers | Computed in code from `contribution` |

Rules of the comparison:

- Only the numeric columns of `listed_loans` are compared. `tier` (explained in its own item) and `pd_calibrated`
  (the probability itself) are not. Codes, flags and text (`loan_purpose`, `property_state`, `modified`) get no
  comparison: their driver shows its value and odds change only.
- A feature with fewer than 2 loans on the list with a value at the release has no typical value (`MIN_LOANS`).
  That is the only number in the comparison that is set in code: it is not a threshold for the loan.
- Percent features (`dti`, `orig_ltv`, `orig_cltv`, `mi_pct`, the interest rates) are shown with a `%` in the
  template. The model's own average is not in the data, so the odds change is stated against it, not against
  the list.
- The typical values describe the list at the release: the explainer must not call them thresholds, limits or
  guideline values (rule 5 of `EXPLAIN_SYSTEM`; the guide passages are still the only source of a guideline number).

Typical values on the S2 fixture (real loans, 20% sample), read through `DataService.typical_values` on 2026-12-16
and checked against `numpy.percentile` on the same rows (68 feature and release pairs, no difference). Live release
2026-06, 1,057 loans on the list; the earlier releases differ by a few points and are in the same query:

| Driver feature | Median | 25th to 75th percentile | n |
|---|---|---|---|
| `dti` | 40% | 33% to 45% | 1,057 |
| `orig_ltv` | 80% | 68% to 94% | 1,057 |
| `orig_interest_rate` | 3.62% | 3.12% to 5.12% | 1,057 |
| `months_since_last_late` | 3 | 0 to 6 | 1,057 |
| `late_months_12m` | 3 | 1 to 6 | 1,057 |
| `months_delinquent_now` | 0 | 0 to 1 | 1,057 |
| `loan_age` | 57 months | 47 to 66 months | 1,057 |
| `num_borrowers` | 1 | 1 to 2 | 1,057 |
| `rate_change` | 0 | 0 to 0 | 1,057 |
| `credit_score` | none: null for every listed loan at 2026-06 | none | 0 |

`credit_score` has no typical value at the live release because the fixture holds no credit score for those loans, yet 109
of the live drivers name it. Those drivers read "Credit score not reported" and get no comparison. The cause is in the
data, not in this query, and is to be checked by the data owner.

The numbers depend on the release and on the fixture build: rerun `make fixture-pull` and the query after a new build.

When the explainer's sentence is generated, its checks are: the numbers must be in the evidence (the driver's
typical values and odds change are part of it, so they count as grounded), and each driver's explanation is one
sentence (`check_explanation`, `_multi_sentence_problems`). The tier item is exempt. A failure gets one rewrite,
then the template.

## Portfolio Analyst

The Portfolio Analyst answers a data question with SQL over the serving file: the LLM writes the query, the MCP
server checks and runs it, and the LLM describes the rows. The SQL, columns and rows always go back with the
answer, so the analyst can check them.

1. `plan_sql`: `llm-large` with `analyst_system` (rules, the schema from MCP `schema_overview`, 3 examples, then
   the release) and the question, with the earlier turns before it; it returns `SQLPlan{sql, rationale,
   clarifying_question}`. The schema prompt is built once per serving file and rebuilt when `run_sql` reports a
   new `data_version`. A release that isn't served is answered with the list of served releases, and no SQL is
   written. A question too vague to query (rule 12: no population, metric or period that a default can fill) gets
   a `clarifying_question` instead of SQL: the response is `status: needs_clarification`, its `answer` is that one
   question, and no query runs. The analyst's defaults (the viewed release, the whole list, the default-rate
   definition) are used, not asked about. The user's reply comes back with the question as an earlier turn. At most
two clarifying questions run in a row (`MAX_CLARIFICATIONS`): a turn counts when its `status` is
`needs_clarification` and no answer came between. After two, the planner is told not to ask again, and a
clarifying question it still returns is ignored, so the query is written with its defaults.
2. `run_sql`: MCP `run_sql` ([MCP tools](#mcp-tools)). An error goes back to `plan_sql` with the failed SQL
   and the message, up to 3 attempts in all. A query on a gold table ends here with
   `status: needs_confirmation`, the SQL and `estimated_rows`, and runs when the same question comes back
   with its `confirm_token` ([Guardrails](#guardrails)).
3. `narrate`: `llm-large` with `NARRATE_SYSTEM`, the question, the SQL and at most the first 50 rows; it
   returns `Narrative{answer, caveats, confidence}`. `confidence` is `low` when the rows answer the question
   only in part, are empty, or the SQL may not match it.
4. `check_narrative`: the output checks ([Guardrails](#guardrails)). Pass: `status: answered`,
   `grounded: true`. Fail: one rewrite, then the rows alone with a message (`status: fallback`,
   `grounded: false`, no `confidence`).

| Setting | Value | Why |
|---|---|---|
| Model alias | `llm-large` (SQL and narrative) | SQL over this schema needs the larger model |
| Earlier turns | At most 5 (`MAX_HISTORY_TURNS`), each answer at most 4,000 characters; the app sends the latest 5 that were not refused | The prompt stays small; a follow-up needs the last exchange or two. The rows are not sent back, only the answer text, so a follow-up that needs the rows reruns the query |
| Clarifying questions in a row | 2 (`MAX_CLARIFICATIONS`) | After two, a vague question is answered with the defaults, which the answer says, rather than asked a third time |
| Older turns | Not sent and not compacted. The app shows a note once more than 5 usable turns exist | No summary model call: a summary would be a second LLM step with its own errors and cost. A summary is the next step if users need older context |
| SQL attempts | 3 (`MAX_SQL_ATTEMPTS`) | AI spec 8: most validator errors are fixed on the first retry |
| `LOANSIGHT_SQL_MAX_ROWS` | 200 | `LIMIT` ≤ 200 (`openapi.yaml`, proposal 5.5); `truncated` says when it cut the result |
| `LOANSIGHT_SQL_ROWS_TO_LLM` | 50 | Proposal 5.5: the narrative sees at most 50 rows; the app shows them all |
| `LOANSIGHT_SQL_TIMEOUT_S` | 10 | Proposal 5.5: per-query timeout on the DuckDB connection |
| Release | The request's `release`, or the live one | Every table with `release_month` is filtered to it unless the question asks across releases |

| Proposal 5.5 | As built | Why |
|---|---|---|
| The schema is cached per release | Cached per serving file (`data_version`), and the release goes last in the prompt | One schema covers every served release; with the release last, the provider can cache the rest of the prompt ([Model configuration](#model-configuration-litellm)) |
| The analyst may also call `list_tables` and `describe_table` | It reads `schema_overview` only | One call gives every table, column and code; the graph decides which tools run, so the LLM never calls tools itself |

## MCP tools

The MCP server `loansight-data` is the only way the agents read data. The API starts it as a stdio
subprocess on the first agent request, so the API starts even before a serving file loads, and keeps one
session open. The session lives in a task of its own in
[`data_client.py`](../ai/loansight_ai/agents/data_client.py): the MCP client's streams must be closed by the
task that opened them, and any request may be the one that starts or restarts the session. It has six read-only tools over the serving file, plus the guidance
index. Code: [`ai/loansight_ai/mcp_server/`](../ai/loansight_ai/mcp_server/) (`server.py` the tools,
`service.py` what each one does, `engine.py` the DuckDB connection, `catalog.py` which tables the agents
see).

**Where the data comes from.** The server reads its environment's serving pointer (`serving/staging.json` or `serving/production.json`) with `ServingPointer` from
[`common/`](../common/loansight_common/schemas.py) and opens the file it names, as described in
[Serving file](data.md#serving-file). Before it uses a file, the file's size and SHA-256 must match the
pointer and every serving table must have its columns. The SHA-256 is the `data_version` that every tool
returns and that scopes the LLM response cache, so cached answers end when the data changes. The server
checks the pointer on every call. When the SHA-256 changes it opens the new file and swaps; queries already
running on the old file finish first. In the API the server reads the file the API itself loaded: the
configured pointer when it's local, or, for an `s3://` pointer, a `current.json` the API writes beside the
file it downloaded ([api/README.md](../api/README.md#release-switching)). The agents switch release with the
API and never download the file again.

**Which tables.** Every table in the serving file. When `LOANSIGHT_GOLD_ROOT` is set, the server also exposes
three full gold tables, `loan_snapshots`, `loan_outcomes` and `loan_scores`, as views over their Parquet
files. These cover questions about every active loan, not only listed ones. The serving tables keep 36 months of
payment history per loan (`loan_history`); the planner is told to use a gold table only for history older than that
or for loans never on the list. Gold queries read the full S3 tables and wait for confirmation. The narration says
what a query covered ("not in the tables this query read") and never that the data does not exist. The names and columns come from
`SERVING_TABLES` and `GOLD_TABLES` in `common/`, and nothing else is hard-coded. `hmda_context` is never
visible. Review decisions are in SQLite on the API instance, outside the serving file, so no tool can read
them, and `watchlist` carries a note saying the review queue is not in the data.

**Two safety layers for `run_sql`.**
1. The sqlglot validator: one `SELECT`, only allowlisted tables, no table functions or file paths, and a
   `LIMIT` of at most 200.
2. The connection: opened read-only, with extension autoloading off. External access is off except the gold
   root, configuration is locked, memory is capped at 256 MB with 2 threads, and each query has a
   10-second timeout. Every call is written to `var/logs/tool_calls.jsonl` with its trace ID. The calls one request made are also returned in its `tool_calls` (in order: tool, arguments, `ok`, `error_code`, latency), so `/ask` and `/explain` show them; an explanation served from the cache has none, because no agent ran.

| Tool | Inputs | Returns | Reads |
|---|---|---|---|
| `get_loan` | `loan_id`; `release` (`YYYY-MM`, default the live release) | The loan's `listed_loans` row; its `watchlist` row (`rank`, `tier`, `rank_in_tier`, `order_source`, `reason`, and `previous_tier`, `previous_rank`, `change_since_previous`); its stored probability and up to 3 drivers, each with its value, a label such as `DTI 49%`, its typical value on the list at the release, its position against it and its change in the odds of default (none when no model scored the loan; see [Typical values](#typical-values-for-the-drivers)); the text for its codes; its 36 months of `loan_history` up to the release. Errors: `not_listed` (with the loan's `loan_index` row), `not_found`, `release_not_served` | `listed_loans`, `watchlist`, `loan_history`, `code_labels`, `loan_index` |
| `run_sql` | `sql`, `confirmed` (default false) | `columns`, `rows` (at most 200), `row_count`, `truncated`, `sql_executed`, `data_version`; or `error_code` and `error` for the agent to fix. A query on a gold table without `confirmed` returns `error_code: needs_confirmation` and `estimated_rows`, DuckDB's `EXPLAIN` estimate of the most rows any step reads | Any allowed table |
| `list_tables` | none | Each table with its source (`serving` or `gold`), grain, description and row count (none for gold), plus `live_release`, `served_releases`, `model_version`, `data_version` | `common/` schemas; row counts from the serving file |
| `describe_table` | `table` | Each column's DuckDB type, meaning, whether it can be null, and its allowed values (for a code column, each code with its text) | `common/` schemas, `code_labels` |
| `schema_overview` | none | Every table and column in one call; the Portfolio Analyst builds its schema prompt from it once per `data_version` | `common/` schemas, `code_labels` |
| `search_guidance` | `query`, `k` (default 4, at most 8), `topics` (optional) | The closest guide passages: `chunk_id`, `doc`, `section_id`, `title`, `url`, `page` (glossary only), `text`, `score` | The guidance index ([Guidance index](#guidance-index-rag)) |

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
| DuckDB reads the three full gold tables from S3 with `httpfs` | Views over a local gold folder, only when `LOANSIGHT_GOLD_ROOT` is set for `ai/` on its own; the API gives its agents no gold root, so S3 is not wired for them | The MCP server opens DuckDB with extension loading off and has no S3 credentials. The API image has `httpfs` and its role can read `gold/` (P2), but only `/loans/{loan_id}` uses them, for one loan at a time |
| `run_sql` checks the estimated row count with `EXPLAIN` | Every query on a gold table needs confirmation, whatever its estimate; `EXPLAIN` gives the `estimated_rows` shown with it | Issue P3: the serving file answers in milliseconds, the full tables in S3 take seconds, so the line is where the data lives, not a row count. In production no gold root is set yet, so no query needs confirmation until gold is read from S3 (I1) |
| The serving pointer has a `data_version` | `data_version` is the serving file's `sha256` | S2's `ServingPointer` has no `data_version` field; the hash changes exactly when the data does (issue A2) |
| `top_drivers` has (feature, contribution) | `get_loan` adds each driver's value, a label such as `DTI 49%`, a direction, its typical value on the list, its position against it and its change in the odds of default | `Driver.label` in `openapi.yaml`; the serving file stores no label. Labels are built in `labels.py`: the tier label gives its rule (`Tier 2 (30 days late now)`), and payment-history labels are in plain words (`Last late payment: 5 months ago`). Terms fixed by the tier are left out of the list |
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
   title and subheading, and carries `doc`, `section_id`, `title`, `url`, `page` (null: a guide is a web page),
   `effective_date`, `topics` and the SHA-256 of its text (`content_hash`).
4. `corpus_version` is a hash of the embedding model's name, every chunk's `content_hash` and every glossary
   chunk's `page` (a page can move in a new edition while the text stays the same). If it matches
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
  is `Field 40`, `title` the field name, `page` the page the field is on, and `url` the PDF's link with
  `#page=` that page. The
  page footer gives the effective date.
- If the file is missing, the build stops with an error that names the link to download it from.

On 2026-12-12 the first build with the Servicing Guide embedded its 90 new chunks and reused the 92 Selling
Guide vectors; a second run embedded nothing. [`ai/tests/test_rag.py`](../ai/tests/test_rag.py) checks both
cases, and that a change to one subsection re-embeds only that passage.

**Daily refresh.** `rag_refresh()` in [`ingest.py`](../ai/loansight_ai/rag/ingest.py) runs as the
`rag_refresh` task of the `daily_run` DAG (weekly in proposal 5.3; wired in D7, #19). On the processing
instance, whose disk starts empty every boot, the task wraps it with an S3 sync
([`pipeline/src/loansight/rag_sync.py`](../pipeline/src/loansight/rag_sync.py)): it pulls
`loansight/rag/` (the live index, so unchanged vectors are reused, and `raw/glossary.pdf`), runs the build
above with `--refresh`, so every guide page is downloaded again, and when a passage changed pushes the new
version folder up, `rag/current.json` last. The API reads that pointer (`LOANSIGHT_RAG_POINTER`) at
startup and with the serving pointer every 15 minutes; when it names a new `corpus_version` it downloads
that version folder, then writes its own `current.json` last, and the MCP server loads the new index on its
next search (`index()` in [`service.py`](../ai/loansight_ai/mcp_server/service.py); a failed load keeps the
open index) ([api/README.md](../api/README.md#guidance-index)). The
glossary is read from its saved file each time; uploading a new edition over
`s3://…/loansight/rag/raw/glossary.pdf` re-embeds only the fields whose text changed. It returns the new `rag/current.json` plus three fields for the DAG: `changed` (false when no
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
(`DRIVER_TOPICS`, 2 passages each), at most 4 drivers. The explanation gets at most 6 distinct passages, each
marked with the item it was found for (`for`), and every item with passages of its own cites at least one: the
tier passages in a `driver_explanations` item with `feature` `tier`, a driver's in that driver's item. The top 3 passages below are from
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
| `search_guidance` returns `{doc, section, page, text, score}` | Returns `chunk_id`, `doc`, `section_id`, `title`, `url`, `page`, `text` and `score`. `page` is the glossary page, also in its `url` (`#page=4`), and null for the guides | The guides are web pages, so their passages have a URL instead of a page number. `Citation` in `openapi.yaml` carries the same `page`, so the app can show the glossary page and field a passage comes from |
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
| Groq rejects the reply's JSON | The rejected reply (`failed_generation`) is validated and repaired like any reply; with none, the same call is retried once | The agent's fallback after a second rejection | `test_gateway.py::test_a_reply_groq_rejects_is_recovered_from_failed_generation`, `test_an_unrecoverable_rejection_is_retried_once` |
| Number grounding | Every number in the text matches a value in the evidence (result rows and the SQL that produced them, the loan's facts, flag and drivers, the passages, the question) at the precision shown, as a percent, or in K or M. Whole numbers 0–10 are exempt | Rewrite once, then fallback | `test_guardrails.py::test_grounding_*`; `test_agents.py::test_ungrounded_narrative_falls_back_to_table` |
| Citation allowlist (Risk Explainer) | Every `citation_ids` entry is a passage that was retrieved for this loan | Rewrite once, then the template | `test_guardrails.py::test_output_guard_decision_language_and_citations`; `test_agents.py::test_invented_citation_falls_back_to_template` |
| Every item backed by the guide (Risk Explainer) | An item whose own search found passages (the tier's, or its driver's) cites at least one of them (`_uncited_problems`) | Rewrite once, naming the passages to cite; then the template | `test_agents.py::test_an_item_that_cites_none_of_its_passages_is_rewritten` |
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
| SQL safety: a query cost estimate; human approval for queries above a threshold, and for answers marked low-confidence | A query on a gold table returns `needs_confirmation` with `estimated_rows` and a `confirm_token`; it runs when the same question is sent again with the token. The token is an HMAC of the question, the release and an expiry 10 minutes ahead, signed with a key made at startup ([`service.py`](../ai/loansight_ai/api/service.py)) | Issue P3. A wrong, expired or other question's token runs nothing and returns `needs_confirmation` again, with a warning. A restart voids open tokens; the user asks again |
| Answers the grader model marks low-confidence go to human review | No grader model: the LLM that writes the answer grades it in the same call (`Narrative.confidence`, `RiskExplanation.confidence`). `confidence: low` sets `needs_review: true` on `/ask` and `/explain`, and the app labels the answer for review ([`routes.py`](../ai/loansight_ai/api/routes.py)) | Issue P3: no extra LLM call, so no extra tokens on the free tier. A template explanation or the rows alone carry no `confidence` and no `needs_review` |

## Fallbacks

When an LLM call or a check fails, the app still gets something to show: `/ask` returns 200 with a `status`
and a message, and `/explain` returns the template explanation. The response's `status`, `fallback_used` and
`warnings` say what happened. Each case is handled in [`graph.py`](../ai/loansight_ai/agents/graph.py) unless
the table says otherwise.

| Failure | What the user sees | Where it's handled |
|---|---|---|
| Every LLM provider down (no key, outage, every model at its limit) | `/explain`: the template explanation from the loan's facts (`status: fallback`, `template: true`, `grounded: null`). `/ask`: as in the rows below | `LLMUnavailable` from the [gateway](../ai/loansight_ai/llm/gateway.py), after retries and the fallback model |
| Router model unavailable | The question goes to the Portfolio Analyst, with a warning | `route` |
| SQL model unavailable | `status: fallback` and a message to retry; no SQL | `plan_sql` |
| No valid SQL after 3 attempts, or the MCP server down | `status: error` and the last SQL tried, for manual review | `run_sql` |
| Narrative model unavailable | The rows without a narrative (`status: fallback`, `grounded: null`) | `narrate` |
| Narrative fails its checks twice | The rows, with "the generated summary was withheld" (`status: fallback`, `grounded: false`) | `check_narrative` |
| Explanation model unavailable or its output invalid after one repair | The template explanation | `explain_node` |
| Explanation fails its checks twice | The template explanation, with the problems in `warnings` | `check_explanation` |
| Guidance index unavailable | The explanation without citations, with a warning | `retrieve` |
| Loan not found, not on the list, or the release not served | `/explain`: 404. `/ask`: an answer saying why | `load_loan`; [`routes.py`](../ai/loansight_ai/api/routes.py) |
| Request over 60 seconds | `/ask`: `status: error`, "the request timed out". `/explain`: the template explanation, with "the explanation took longer than 60 seconds" in `warnings` | `routes.py` (`agent_timeout_s`); `test_api.py::test_explain_that_times_out_returns_the_template` |

The template explanation is built only from the serving file: the tier and its rule, the loan's place in the
tier and what orders it, and, when a model scored the loan, the probability and up to 3 drivers in plain words
(`test_api.py::test_explain_when_every_llm_provider_fails`). A tier 1 loan's rule reads in months ("16 months
behind now (60 or more days late)"), not the stored days, which are months × 30. Each driver gets one sentence
worded by rank and direction ("The largest push is …, which raises …"; "… pulls it down."). In parentheses after
the label (`graph.py`, `_place`) come the driver's place against the typical range, when the list has one, and the
change its weight makes to the odds of default, in percent, for example "The largest push is DTI 49% (above the typical range of loans on
the list: median 36%, middle half 36% to 39.25%; raises the odds of default by 125% against a loan at the model's
average for it), which raises the estimated probability of default." The numbers in that example are from the made-up
loans of [`serving_fake.py`](../ai/tests/serving_fake.py), not from the data
(`test_agents.py::test_invented_citation_falls_back_to_template`). A months-delinquent
driver says the model only separates loans exactly 60 days late. The caveat states that each weight compares the
loan with the average loan in the model's training data. Drivers with no value, a zero contribution, a tiny
months-delinquent term, or a term fixed by the tier (`tier`, and `months_since_last_late` in tiers 1 and 2) are
left out (`ai/tests/test_driver_wording.py`).

| Proposal 5.6 | As built | Why |
|---|---|---|
| Fallbacks for model retraining and pipeline tasks | Not in this page | They belong to the pipeline ([model.md](model.md), [operations.md](operations.md)) |

## Model configuration (LiteLLM)

Every LLM call goes through one LiteLLM `Router` in [`ai/loansight_ai/llm/gateway.py`](../ai/loansight_ai/llm/gateway.py),
built from [`ai/loansight_ai/llm/llm_config.yaml`](../ai/loansight_ai/llm/llm_config.yaml). No code imports a
provider SDK; a test checks this.

| Alias | Used by | Default (OpenAI) | Fallback (Groq, then OpenRouter) |
|---|---|---|---|
| `llm-small` | Router | `openai/gpt-6-luna`, `reasoning_effort: medium` | `groq/openai/gpt-oss-20b`, then `openrouter/google/gemma-4-26b-a4b-it:free` |
| `llm-large` | Portfolio Analyst (SQL, narrative), Risk Explainer | `openai/gpt-6.1-sol`, `reasoning_effort: medium` | `groq/openai/gpt-oss-120b`, then `openrouter/google/gemma-4-31b-it:free` |
| `llm-judge` | The Risk Explainer's rubric judge, in the eval only ([evaluation](evaluation.md#risk-explainer-rubric-grading)); no agent calls it | `openai/gpt-6.1-sol`, `reasoning_effort: medium` | None: a judge that changed model mid-run would grade on another scale |

- **Timeout, retries, fallback:** 30 s per call, 2 retries with backoff, then the alias's fallback
  (`router_settings` in the file). A call refused at a rate limit is not retried
  (`retry_policy: {RateLimitErrorRetries: 0}`): it goes to the fallback, or, with none left, fails at once
  and the agent answers with its fallback. Without the policy the Router waits for the limit to reset,
  about 60 seconds, past the 10-second p95 target and into the request timeout
  (`test_gateway.py::test_at_its_limit_with_no_fallback_a_call_fails_at_once`).
- **Request limits per key:** each deployment in the file has the provider's free-tier limits for that model
  on our key, as `rpm` (requests per minute) and `tpm` (tokens per minute). The Router's
  `usage-based-routing-v2` checks them before each call. A deployment at its limit is skipped and the call
  goes to the alias's fallback, instead of the provider answering 429. Daily limits aren't checked; a provider
  that refuses a call past its daily limit also sends it to the fallback. On top of that, the API runs
  at most 4 agent requests at once (others wait), and each has 60 seconds: after that `/ask` answers
  `status: error` and `/explain` returns the template explanation.

  The Portfolio Analyst's SQL prompt (rules, schema, examples) is about 4,700 input tokens: 4,727 on
  2026-12-13, when the API tests were recorded on `gpt-oss-120b`. The Router counts every input token
  against `tpm`, including those Groq serves from its prompt cache. So at 8,000 tokens a minute,
  `llm-large` takes about one analyst question a minute; a second in the same minute goes to the
  OpenRouter fallback, or, without an OpenRouter key, gets `status: fallback` at once.

  | Deployment | `rpm` | `tpm` | Source (read 2026-12-12) |
  |---|---|---|---|
  | `llm-small` (OpenAI `gpt-6-luna`) | 5,000 | 2,000,000 | Read 2026-12-15 from this account's limits page, default project: 5,000 RPM, 2,000,000 TPM, 20,000,000 TPD (issue #160) |
  | `llm-large` (OpenAI `gpt-6.1-sol`) | 5,000 | 1,000,000 | Read 2026-12-15 from the same page: 5,000 RPM, 1,000,000 TPM, 1,350,000 TPD (issue #160) |
  | `llm-small`, `llm-large` (Groq `gpt-oss-20b`, `gpt-oss-120b`, the alternative) | 30 each | 8,000 each | [Groq rate limits](https://console.groq.com/docs/rate-limits): 30 requests, 8,000 tokens per minute per model |
  | `llm-small-fallback`, `llm-large-fallback` (OpenRouter `:free`) | 10 each | none | [OpenRouter limits](https://openrouter.ai/docs/api-reference/limits): 20 requests per minute for all free models on an account, so half each |
  | `llm-judge` (OpenAI `gpt-6.1-sol`) | 5,000 | 1,000,000 | The limits of `gpt-6.1-sol` above, shared with `llm-large` |
- **Response cache:** the `cache` table, in the API's SQLite file (`LOANSIGHT_SQLITE_PATH`) beside
  `llm_calls`; in `ai/`'s own service, `var/logs/llm.sqlite`. A reply is keyed by the alias, the models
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
- **Keys:** `OPENAI_API_KEY`, `GROQ_API_KEY` and `OPENROUTER_API_KEY`, from the environment or `ai/.env`; none are in the file.
  `ANTHROPIC_API_KEY` and `GEMINI_API_KEY` are read the same way, for the [provider comparison](evaluation.md#provider-comparison) only.
  On the API instance they come from Parameter Store, `/loansight/api/<environment>/`
  ([Secrets](operations.md#secrets)).
  A deployment whose provider has no key is skipped, and an alias with no deployment of its own uses its
  fallback. With no key at all, every call raises `LLMUnavailable` and the agents return their fallbacks.
- **Structured output:** the Pydantic class is passed as `response_format` and the reply is checked with
  `model_validate_json`. A reply that fails is sent back once with the validation error. If a model rejects
  JSON-schema output, the call is repeated in plain JSON mode and still validated. Groq can also reject a
  reply's JSON on its own side (a 400 "Failed to validate JSON"). Its error carries the rejected reply as
  `failed_generation`; the gateway validates that text like any reply, so the repair above can still fix it.
  With no `failed_generation`, the same call is retried once. Each recovery and retry is logged as a
  warning. A second rejection falls back to the agent's template, as before.
- **Settings a model rejects:** every call asks for `temperature` 0. OpenAI's `gpt-6-luna` and `gpt-6.1-sol`
  (with reasoning on) and Claude accept only their default temperature, and LiteLLM refuses such a call
  before sending it. The gateway passes `drop_params`, so such a model is called without the setting.
  Before this, every call to the two OpenAI models failed this way and was answered by the Groq
  alternative (seen 2026-12-15 in `llm_calls`: `UnsupportedParamsError` on `openai/gpt-6-luna`, then `ok` on
  `groq/openai/gpt-oss-20b`).
- **Call log:** a LiteLLM success and failure callback writes every call, including each retry and fallback
  attempt, to `llm_calls` (columns in [cost-report.md](cost-report.md#total-tokens)). The gateway waits for
  LiteLLM's background logging queue to drain before returning, so a response's `usage` always includes
  its own calls. Response-cache hits are logged too, with no tokens. Each row is also printed as one JSON
  line, `{"llm_call": {...}}`, with the same fields except `request_id`. The API container sends its output
  to CloudWatch (`/loansight/api`), so a trace id there shows each call's model, tokens and `latency_ms`
  without reading the SQLite file.
- **Switching models:** change one `model:` line, for example `model: anthropic/<model-id>` with
  `ANTHROPIC_API_KEY` set. Or point `LOANSIGHT_LLM_CONFIG_PATH` at another file.
- **LiteLLM version:** pinned to `1.111.1` in `ai/pyproject.toml`; versions 1.82.7 and 1.82.8 on PyPI were
  compromised in March 2026, so it is never left unpinned.

**Where this differs from the proposal, and why**

| Proposal 5.5 | As built | Why |
|---|---|---|
| Fallbacks `openrouter/openai/gpt-oss-20b` and `-120b` | `openrouter/google/gemma-4-26b-a4b-it:free` and `gemma-4-31b-it:free` | OpenRouter has no free `gpt-oss` (checked 2026-12-09); the project uses free models only |
| Retry with backoff on every error | No retry on a rate-limit refusal; 2 retries on other errors | Issue P3: retrying a refusal at the limit means waiting about 60 seconds for it to reset |
| No model parameters | `reasoning_effort: low` on the two Groq models | `gpt-oss` reasons before answering; low effort keeps latency and tokens down (as in the prototype) |
| `llm_config.yaml` | Lives in the package, `ai/loansight_ai/llm/` | It ships with the installed package, so the Docker image needs no extra copy step |
| Response cache keyed by model alias, prompt, output schema and release | Also keyed by the models behind the alias, and by the serving file's SHA-256 instead of the release | Issue A5: a cached reply belongs to one model version. The SHA-256 changes with the release, and also when the risk model or the data changes |
