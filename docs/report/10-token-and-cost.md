[LoanSight report](../../README.md) › [Contents](README.md) › 10. Token and cost report

# 10. Token and cost report

**Measurement**
- A LiteLLM success and failure callback in [`gateway.py`](../../ai/loansight_ai/llm/gateway.py) logs every LLM call, including each retry, fallback attempt and response-cache hit, to `llm_calls` in the API's SQLite file: `ts`, `trace_id`, `request_id`, `agent`, `node`, `alias`, `provider`, `model`, `input_tokens`, `cached_tokens`, `output_tokens`, `latency_ms`, `cost_usd` (list price from LiteLLM's `completion_cost()`), `status`, `error` and `cache_hit` ([Total tokens](../cost-report.md#total-tokens)). Each row is also printed as one JSON line to the API container's log in CloudWatch (`/loansight/api`), so a trace ID shows each call's model, tokens and latency.
- Every `/ask` and `/explain` response carries its own `usage` (`llm_calls`, `prompt_tokens`, `completion_tokens`, `cache_hits`, `cost_usd`, `models`) and `tool_calls`, so the cost of one request is visible in the app's response.
- The evaluation runs report the cost of every question from the same price table ([Provider comparison](../evaluation.md#provider-comparison)).
- AWS resources carry the Terraform default tags `Project = loansight`, `Environment` and `ManagedBy`, and the `loansight-monthly` budget sends an email alert when the month's actual cost passes 80% of $60, so $48 ([AWS resources](../architecture.md#aws-resources-terraform)).

Measured so far:

| What | Measured | Source and date |
|---|---|---|
| LLM cost per 100 `/ask` requests, OpenAI default (`gpt-6-luna` + `gpt-6.1-sol`) | $0.72 | Provider comparison, 30 shared golden questions, 2026-12-15 |
| Same, Claude Haiku 5.5 / Gemini 4 Hydrogen / Groq `gpt-oss` | $0.16 / $2.82 / $0 on the free tier (about $0.23 at list price) | Same run |
| One `/ask` answered by the Portfolio Analyst, OpenAI | 2.96 LLM calls, 6,810 input tokens (5,308 cached), 533 output, $0.0075 | 51 requests of the OpenAI golden and red-team runs, 2026-12-16 ([cost report](../cost-report.md#cost-per-request-type)) |
| One `/explain` on `gpt-6-luna` | 1.05 LLM calls, 3,308 input tokens (1,408 cached), 2,112 output, $0.0013 | 20 explanations, 2026-12-18; not yet measured on `gpt-6.1-sol` |
| All logged evaluation calls, OpenAI | 230 calls, 560,205 input and 79,570 output tokens, $0.79 | `llm_calls`, 2026-12-15 to 2026-12-18 ([cost report](../cost-report.md#total-tokens)) |
| One rubric run: 10 explanations and their judge | About $0.15 of OpenAI calls: $0.13 for the judge (79,539 prompt tokens), $0.015 for the explanations | Rubric run, 2026-12-18 |
| Portfolio Analyst SQL prompt | 4,727 input tokens on `gpt-oss-120b`; one `/ask` about 6,200 tokens in all | API tests, 2026-12-13; latency run, 2026-12-14 |
| Golden-set questions on `gpt-oss-120b`, prompt tokens each | 6,021 to 7,022 | Groq live sample after the prompt fix, 2026-12-14 |
| Risk Explainer on `gpt-oss-120b`, prompt tokens each | 1,986 to 2,503 | Live explainer check on Groq, 2026-12-14 |
| Full backfill on the processing instance | About 15.2 instance-hours, roughly $7.70 at list price, of which about $2.40 idle | Backfill of release r-2026Q2, 2026-12-13 ([run report](../backfill-aws-report.md#cost-of-the-run)) |
| Storage not tied to running time | 150 GB gp3 disk about $12 a month; about 71 GB in S3 about $1.60 a month | Same report |

Totals by provider and agent and the cost per request type come from the evaluation runs' `llm_calls` ([cost report](../cost-report.md)). Staging and production call logs, their response-cache hit rate and the AWS bill from Cost Explorer were not read: the logs stay on the API instance, and the report's author has no Cost Explorer permission.

**Cost drivers**
- Portfolio Analyst SQL planning on `llm-large` (`openai/gpt-6.1-sol`): the rules, the full serving schema and 3 examples in every `plan_sql` prompt (about 4,700 input tokens), plus retries after validation failures (up to 3 attempts) and the `narrate` call over up to 50 rows
- Risk Explainer on `llm-large`: the loan's facts, flag and drivers with up to 6 whole guide passages (up to 220 words each)
- Hidden reasoning: the OpenAI deployments run at `reasoning_effort: medium`, and reasoning tokens count as output (each call may write up to 8,000 tokens)
- The evaluation's judge (`llm-judge`, `openai/gpt-6.1-sol`): $0.13 of the $0.15 rubric run
- Embedding the RAG corpus: local `bge-small-en-v1.5` on CPU, so no API cost; only changed passages are embedded
- Spark compute for the release runs on the processing instance (r6i.2xlarge, about $0.50 an hour while it runs), which the `daily_run` DAG stops at the end of each run; the API instance (t3.medium) runs all the time

**Prompt optimization strategy**
- Short fixed system prompts (`ROUTER_SYSTEM`, `NARRATE_SYSTEM`, `EXPLAIN_SYSTEM`); the Portfolio Analyst's `analyst_system` holds the serving tables and their columns and codes from `schema_overview`, 3 examples, and the release last
- Retrieve only what each item needs: 3 passages for the tier and 2 per driver, at most 4 drivers and 6 passages in all, with the search queries built in code
- Structured outputs with length caps (narrative 1,200 characters, each driver explanation 600, an answer 2,500) to avoid verbose free text
- The narrative sees at most 50 rows; a follow-up sends at most 5 earlier turns of 4,000 characters each, and no rows
- Routing uses `llm-small` (`openai/gpt-6-luna`, $0.10 input and $0.50 output per 1M tokens, read 2026-12-15); a question with a loan ID skips the router; guardrails and grounding checks are code, and the writing LLM grades its own confidence in the same call, so no step adds an LLM call

**Caching and batching**
- **Prompt caching** for static prefixes: instructions, schema and examples come first and the request's data last, so a provider can reuse the prefix. Groq caches repeated prefixes on its own, at half price for cached input tokens (read 2026-12-12); `llm_calls` records what each provider reports in `cached_tokens`
- **Response cache** in SQLite, keyed by the alias, the models behind it, the prompts, the output schema and the serving file's SHA-256: a repeated `/explain` at the same data makes no LLM call (`cache_hits: 1`, no tokens). An answered `/explain` is also kept in memory for the loan, release and serving file (500 entries), and the analyst's schema prompt is built once per serving file
- **Embedding cache** keyed by content hash: `rag_refresh` on 2026-12-12 embedded 10 changed passages and reused 174, then 0 and 184, then the glossary's 123 new chunks with 184 reused, then 0 and 307 ([Guidance index](../agents.md#guidance-index-rag))
- **Batching and rate limits**: independent `search_guidance` calls run in parallel; at most 4 agent requests run at once; the Router checks each deployment's `rpm` and `tpm` before a call and skips one at its limit. Explanations are generated on request and cached, not in advance

---

← [9. Expected outcomes and metrics](09-outcomes-and-metrics.md) · [Contents](README.md) · [12. References](12-references.md) →
