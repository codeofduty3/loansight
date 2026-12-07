[LoanSight proposal](../../README.md) › [Contents](README.md) › 5.6 Guardrails and fallbacks

# 5.6 Guardrails and fallbacks

| Layer | Mechanism |
|---|---|
| **Input moderation** | Length limits; prompt-injection pattern detection; topic filter (mortgage and portfolio questions only); requests to infer or use race, ethnicity, sex or other protected characteristics are refused |
| **Output validation and schema enforcement** | Pydantic models for every agent output and API response; invalid outputs are retried once with the validation error, then fall back |
| **SQL safety** | SQL parsed with `sqlglot`: only `SELECT`, approved tables only, mandatory `LIMIT`, query cost estimate; the DuckDB connection is opened read-only on the gold tables |
| **Hallucination detection** | Grounding check: every number in a narrative must appear in the tool results; explanations must cite retrieved sources; unsupported claims fail validation |
| **Toxicity and tone** | Lightweight moderation check on outputs; neutral language required for anything describing borrowers |
| **No credit-decision language** | A pattern check on every narrative and explanation rejects wording such as "approve the loan", "should not lend" or "not creditworthy"; the text is rewritten once, then falls back. Flags and scores are always described as signals for review |
| **Fair-lending safeguard** | Fair lending law applies to servicing, modifications and collections, not just approval, so it covers both lists. Protected attributes and area-level proxies for them (such as metro minority share) are never model inputs. HMDA demographic aggregates are used only in the fairness check (Section 5.7), never as inputs or in agent answers about individual loans |
| **Human approval required** | (1) the hidden-risk review queue (50 loans per release); (2) queries estimated above a cost or row threshold; (3) answers the grader model marks low-confidence |
| **Fallbacks** | LLM timeout or error → retry with backoff → same model on OpenRouter → if still failing, a template explanation built only from the loan's facts (the rule and tier, or the probability and top drivers), labeled as such; for chat, the query results without a narrative, with a clear message. SQL failure → retry → return the generated SQL for manual review. Guidance index unavailable → explanation without citations, labeled as such. Model retrain fails or loses the champion check → the previous model keeps scoring. Pipeline task or data-quality failure → Airflow retries, then alerts; the app keeps serving the last successful release |

---

← [5.5 LLM integration strategy](05-5-llm-integration.md) · [Contents](README.md) · [5.7 Evaluation and testing](05-7-evaluation.md) →
