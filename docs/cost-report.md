# Token and cost report

**Owner:** Kahan · **Written in issues:** A1, Z1 · **Status:** written (Z1, 2026-12-18) from the `llm_calls` log of the evaluation runs, 2026-12-15 to 2026-12-18; staging and production call totals are not in it; the AWS billed total for Dec 1–18 is added from Cost Explorer (see [AWS costs](#aws-costs))

Tokens and money spent: LLM calls by agent and model, caching, and AWS costs.

> Design reference: [proposal 10-token-and-cost](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/10-token-and-cost.md) (frozen at the `proposal-submission` tag). Write this page as built: describe what the code does, and say where and why it differs from the proposal.

## Total tokens

_Numbers: Z1._ Every LLM call is a row in `llm_calls` (SQLite, written by the LiteLLM callback in
[`ai/loansight_ai/llm/gateway.py`](../ai/loansight_ai/llm/gateway.py) since A1), so every total in this report is
a query on that table.

The numbers below are queries on the `llm_calls` log of the evaluation runs (`ai/var/logs/llm.sqlite`, the golden set, red team, provider comparison and rubric runs, on the fixture, 2026-12-15 to 2026-12-18). Each environment's API writes its own log on the API instance; those were not read for this report. `cost_usd` is LiteLLM's list price, so Groq's row is what its free-tier calls would cost on the paid tier.

| Provider | LLM calls | Failed | Input tokens | Cached input tokens | Output tokens | Cost at list price ($) |
|---|---|---|---|---|---|---|
| OpenAI (`gpt-6-luna`, `gpt-6.1-sol`) | 230 | 4 | 560,205 | 321,403 | 79,570 | 0.79 |
| Anthropic (`claude-haiku-5-5`, provider comparison only) | 355 | 0 | 1,312,308 | 0 | 156,501 | 0.21 |
| Google (`gemini-4-hydrogen`, provider comparison only) | 320 | 10 | 880,986 | 4,059 | 317,911 | 3.70 |
| Groq (`gpt-oss-20b`, `gpt-oss-120b`) | 61 | 2 | 120,684 | 7,424 | 10,441 | 0.08 (billed 0 on the free tier) |
| Response cache (no provider call) | 32 | 0 | 0 | 0 | 0 | 0 |

By agent, over the same calls: the Portfolio Analyst made 561 calls ($4.00, most of it Gemini's), the router 324 ($0.36), the rubric judge 50 ($0.39) and the Risk Explainer 31 ($0.04). The four OpenAI failures were `gpt-6.1-sol` SQL steps that timed out at 30 s ([provider comparison](evaluation.md#provider-comparison)).

| Column | What it holds |
|---|---|
| `ts` | UTC time the row was written |
| `trace_id` | The API request (`trace_id` in every `/ask` and `/explain` response) |
| `request_id` | The provider's response id (LiteLLM's call id for a failed call) |
| `agent` | `router`, `portfolio_analyst` or `risk_explainer` |
| `node` | Graph step: `route`, `plan_sql`, `narrate`, `explain`; `:repair` marks the one validation retry |
| `alias` | `llm-small`, `llm-large`, or the `-fallback` alias that served the call |
| `provider`, `model` | For example `openai` and `openai/gpt-6-luna`, or `groq` and `groq/openai/gpt-oss-120b` |
| `input_tokens`, `cached_tokens`, `output_tokens` | From the provider's usage block (`cached_tokens` is empty when the provider doesn't report it) |
| `latency_ms` | Call time, including retries inside LiteLLM's client |
| `cost_usd` | `completion_cost()` from LiteLLM's price table: list price. OpenAI calls are billed at this price; Groq's free tier bills nothing, so for Groq this is what the same calls would cost on the paid tier; free OpenRouter models are $0 |
| `status`, `error` | `ok` or `error`, with the error for failed attempts |
| `cache_hit` | 1 when the response cache answered (no tokens, no cost) |

## Cost per request type

What one request costs on the default provider, OpenAI: the `llm_calls` rows of each request (one `trace_id`) added up, then averaged. Output tokens include the model's reasoning tokens, which are billed as output.

| Request type | LLM calls per request | Input tokens (cached) | Output tokens | Cost per request ($) | Measured on |
|---|---|---|---|---|---|
| `/ask` answered by the Portfolio Analyst (route, SQL, answer) | 2.96 | 6,810 (5,308) | 533 | 0.0075 | 51 requests of the OpenAI golden and red-team runs, 2026-12-16 (`eval_golden_openai_20261216001523.json`, `eval_redteam_openai_20261216013223.json`) |
| `/ask` the router refused or answered alone | 1 | 454 (0) | 86 | 0.0001 | 10 requests of the same runs |
| `/explain` on `gpt-6-luna` | 1.05 | 3,308 (1,408) | 2,112 | 0.0013 (0.0008 to 0.0023) | 20 explanations of the rubric runs, 2026-12-18; one in twenty was rewritten once |
| `/explain` on `gpt-6.1-sol` | Not measured | Not measured | Not measured | Not measured | The Risk Explainer moved to `gpt-6.1-sol` in #219 (2026-12-18), after these runs |
| Rubric judge, one explanation (evaluation only) | 1 | 3,509 (0) | 251 | 0.0113 | 30 calls on `gpt-6.1-sol`, 2026-12-18 |

On all 30 shared questions of the provider comparison, `/ask` cost $0.72 per 100 requests on OpenAI, $0.16 on Claude Haiku 5.5 and $2.82 on Gemini 4 Hydrogen ([provider comparison](evaluation.md#provider-comparison)). Every measured figure is under the $0.02-a-request target ([KPIs](evaluation.md#kpis)).

## Caching and batching

Each way LoanSight cuts LLM cost, and what it saved where it was measured. Savings use LiteLLM's list prices, the same table as `cost_usd`: `gpt-6.1-sol` $2.00 per 1M input tokens and $0.10 per 1M cached input tokens; `gpt-6-luna` $0.10 and $0.01.

| Technique | Where | Hit rate or saving | Measured on |
|---|---|---|---|
| Provider prompt cache (OpenAI caches a repeated prompt prefix) | The fixed start of each prompt: system prompt, schema and examples first, the question last ([`prompts.py`](../ai/loansight_ai/agents/prompts.py)) | `gpt-6.1-sol`: 83.5% of 324,342 input tokens came from the cache, about $0.51 saved against $0.38 spent (58% less). `/explain` on `gpt-6-luna`: 43% of input tokens, about 9% less | OpenAI golden and red-team runs, 2026-12-16; rubric runs, 2026-12-18 |
| Response cache | The `cache` table in each API's SQLite file, keyed by alias, models, prompt, output schema and the serving file's SHA-256 ([agents](agents.md#model-configuration-litellm)) | A hit costs no tokens: 32 hits in the local runs. The hit rate on staging and production was not measured, and the comparison runs turn the cache off so every answer is a fresh call | Local runs, 2026-12-15 to 2026-12-18 |
| Explanation cache | `/explain` kept in memory per loan, release and serving file (`EXPLAIN_CACHE_SIZE` 500) | Not logged, so not measured | — |
| Embedding cache | `rag_refresh` reuses the vector of every passage whose text is unchanged ([guidance index](agents.md#guidance-index-rag)) | Four runs on 2026-12-12 embedded 10, 0, 123 and 0 passages and reused 174, 184, 184 and 307 | `rag_refresh`, 2026-12-12 |
| Small model for routing | The router on `gpt-6-luna` (`llm-small`) | $0.0001 a routed request, against $0.0075 for a full analyst answer | 2026-12-16 |
| Parallel guidance searches | The Risk Explainer's searches run at the same time | Saves time, not tokens | — |

The KPI "at least 40% fewer tokens from caching" was not measured as written: a provider prompt cache doesn't remove tokens, it bills them at the cached rate, and the response-cache hit rate needs staging or production logs.

## AWS costs

Billed AWS spend for December 1–18, 2026, from Cost Explorer (`aws ce get-cost-and-usage`, grouped by service, queried 2026-12-18). Cost Explorer marks it as an estimate, so it changes until the bill closes.

| Service | Billed ($), Dec 1–18 |
|---|---|
| Amazon EC2, compute | 17.17 |
| EC2, other | 2.18 |
| Amazon S3 | 1.23 |
| Amazon VPC | 0.75 |
| Amazon ECR | 0.11 |
| AWS Payment Cryptography | 0.00 |
| CloudWatch, Glue, KMS, Events, tax | under 0.01 |
| **Total** | **21.44** |

The run costs below are measured runs, at list prices in `us-east-1`. They are not the bill.

| Service | Cost ($) | Period | Notes |
|---|---|---|---|
| EC2, processing instance (r6i.2xlarge) | About 7.70 | The 2026-12-13 backfill, 15.2 instance-hours | About $0.504 an hour; about $2.40 of it idle between and after the steps ([backfill run report](backfill-aws-report.md)) |
| EBS, the processing instance's 150 GB gp3 disk | About 12 a month | While the disk exists | Charged whether the instance runs or not ([backfill run report](backfill-aws-report.md)) |
| S3, about 71 GB | About 1.60 a month | Measured 2026-12-13 | Bronze, silver, gold and the serving files ([backfill run report](backfill-aws-report.md)) |
| Budget | 60 a month | Monthly | `loansight-monthly` emails at 80% ($48) ([architecture](architecture.md)) |

The always-on API instance (t3.medium), ECR, CloudWatch Logs and Parameter Store have no measured cost in the docs.

| Proposal | As built | Why |
|---|---|---|
| Totals by agent and model, cost per request type, cache hit rate, cost per 1,000 requests | Totals and cost per request type from the evaluation runs' `llm_calls`; cost per 100 requests from the provider comparison; no production hit rate | Production logs stay on the API instance and were not read |
| Batch pre-generation of explanations after each release | Explanations are made on request and cached | A release lists hundreds of thousands of loans; most are never opened |
| AWS costs from Cost Explorer | Billed total for Dec 1–18 from Cost Explorer (estimate); run costs are measured at list prices | The billed total is added, with its query date; it is not final until the bill closes |

