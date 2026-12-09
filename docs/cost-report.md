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
| `provider`, `model` | For example `groq` and `groq/openai/gpt-oss-120b` |
| `input_tokens`, `cached_tokens`, `output_tokens` | From the provider's usage block (`cached_tokens` is empty when the provider doesn't report it) |
| `latency_ms` | Call time, including retries inside LiteLLM's client |
| `cost_usd` | `completion_cost()` from LiteLLM's price table: list price. Groq's free tier bills nothing, so this is what the same calls would cost on the paid tier; free OpenRouter models are $0 |
| `status`, `error` | `ok` or `error`, with the error for failed attempts |
| `cache_hit` | 1 when the response cache answered (no tokens, no cost) |

## Cost per request type

_TODO_

## Caching and batching

_TODO_

## AWS costs

_TODO_

