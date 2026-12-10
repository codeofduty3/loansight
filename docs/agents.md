# Agents

**Owner:** Kahan · **Written in issues:** A1–A5, P3 · **Status:** stub, filled in as the work lands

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

_TODO (A2)._ The prototype's `score_loan` tool, which scored a what-if loan profile, was removed in A1, as
proposal 5.5 says: every score comes from the pipeline and is stored with its model version. `get_loan` now
returns the loan's stored score and its top 3 stored drivers (`driver_{1,2,3}_feature` and `_logodds` in
`loan_scores`) and recomputes nothing. With it went the `/score` endpoint, `ai/loansight_ai/models/`, and the
router path that read a hypothetical loan from free text: the Risk Explainer now works on a loan ID only.

_TODO (A2, #26), the table: Every MCP tool the agents can call. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Tool | Inputs | Returns | Reads |
|---|---|---|---|
| _[`get_loan`]_ | _[`loan_id`, `release`]_ | _[Stored score, top 3 drivers, flags]_ | _[`listed_loans`, or gold in S3]_ |

## Guidance index (RAG)

_TODO (A4, #28): The guidance corpus and how it's indexed and searched. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Setting | Value | Why |
|---|---|---|
| _[Chunk size]_ | _[About 220 words, 40 words overlap]_ | _[Keeps one guide section per chunk]_ |

## Guardrails

_TODO (A5, #29): Every guardrail, what it checks and what happens when it trips. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Guardrail | Checks | On failure | Test |
|---|---|---|---|
| _[SQL validator]_ | _[SELECT only, allowed tables, mandatory LIMIT]_ | _[Query rejected and retried]_ | _[`ai/tests/test_sql_validator.py`]_ |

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

