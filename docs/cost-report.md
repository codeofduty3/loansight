# Token and cost report

**Owner:** Kahan · **Written in issues:** A1, Z1 · **Status:** stub, filled in as the work lands

Tokens and money spent: LLM calls by agent and model, caching, and AWS costs.

> Design reference: [proposal 10-token-and-cost](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/10-token-and-cost.md) (frozen at the `proposal-submission` tag). Write this page as built: describe what the code does, and say where and why it differs from the proposal.

## Total tokens

_Numbers: Z1._ Every LLM call is a row in `llm_calls` (SQLite, written by the LiteLLM callback in
[`ai/loansight_ai/llm/gateway.py`](../ai/loansight_ai/llm/gateway.py) since A1), so every total in this report is
a query on that table.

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

_TODO (Z1, #43): LLM cost per kind of request, measured from `llm_calls`. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Request type | LLM calls per request | Input tokens | Output tokens | Cost per request ($) | Measured on |
|---|---|---|---|---|---|
| _[`/explain`]_ | _[2]_ | _[3,100]_ | _[450]_ | _[0.0004]_ | _[Staging, 2026-12-11, 50 requests]_ |

## Caching and batching

_TODO (Z1, #43): Each way we cut cost, and what it saved. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Technique | Where | Hit rate or saving | Measured on |
|---|---|---|---|
| _[Response cache]_ | _[`/explain` by loan and release]_ | _[38% hit rate]_ | _[Staging, 2026-12-11]_ |

## AWS costs

_TODO (Z1, #43): AWS spend by service, from Cost Explorer. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Service | Cost ($) | Period | Notes |
|---|---|---|---|
| _[EC2]_ | _[42.10]_ | _[2026-12-01 to 2026-12-14]_ | _[Processing instance stopped between runs]_ |

