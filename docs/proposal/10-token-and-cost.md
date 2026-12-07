[LoanSight proposal](../../README.md) › [Contents](README.md) › 10. Token and cost report

# 10. Token and cost report

**Measurement**
- A LiteLLM callback logs every LLM call to `llm_calls` (timestamp, agent, alias, provider and model, input tokens, cached tokens, output tokens, latency, cost from LiteLLM's price table, request ID). LangSmith traces LangGraph runs for debugging.
- The final report includes total tokens by agent and model, cost per request type, cache hit rate, and cost per 1,000 requests.
- AWS costs (S3, EC2, ECR) are tracked with Cost Explorer tags.

**Cost drivers**
- Portfolio Analyst SQL planning (schema context in the prompt) and retries after validation failures
- Risk Explainer retrieved context
- Embedding the RAG corpus (one-time, small)
- Spark compute for the quarterly parsing jobs

**Prompt optimization strategy**
- Concise system prompts; schema descriptions limited to gold tables and relevant columns
- Retrieve only the top-k chunks (k = 3–5) and trim them
- Structured outputs to avoid verbose free text
- Routing uses `llm-small`; only explanation and SQL steps use `llm-large`

**Caching and batching**
- **Prompt caching** for static prefixes (instructions, schema, few-shot examples)
- **Response caching** for repeated questions and explanations of the same loan and model version
- **Embedding cache** keyed by content hash
- **Batch processing** for offline jobs, such as pre-generating explanations for listed loans after each release

---

← [9. Expected outcomes and metrics](09-outcomes-and-metrics.md) · [Contents](README.md) · [12. References](12-references.md) →
