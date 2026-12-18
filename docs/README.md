# Documentation

| Page | What it covers | Owner |
|---|---|---|
| [Final report](report/README.md) | The project report, one page per section in the proposal's order (introduction to references), as built and with the final results; the [README](../README.md) summarizes each section | All |
| [Architecture](architecture.md) | How the parts fit together, the DAGs, AWS resources, environments | Dany |
| [Data](data.md) | Sources, bronze/silver/gold, the gold tables, data-quality checks | Julio |
| [Model and the payment-trouble list](model.md) | The label, rules and tiers, the order inside a tier (rule or model), retraining, the review queues | Dany |
| [Agents](agents.md) | Router, agents, MCP tools, RAG, guardrails, fallbacks | Kahan |
| [Evaluation](evaluation.md) | The 14-release check, fairness, LLM evaluation, KPIs | Dany, Kahan |
| [Operations](operations.md) | Deploy, rollback, a new release, backfill, secrets, costs | Dany, Julio |
| [Backfill run report (AWS)](backfill-aws-report.md) | The Dec 13 2026 backfill on the processing instance: timings, resource use, why gold ran slower than on dev, cost, recommendations | Dany |
| [Token and cost report](cost-report.md) | LLM tokens and cost per request type, caching savings, AWS costs | Kahan |
| [API spec](api/openapi.yaml) | OpenAPI 3.1 contract, published at [loansight-api-docs.vercel.app](https://loansight-api-docs.vercel.app) from `main` and at [loansight-api-docs-staging.vercel.app](https://loansight-api-docs-staging.vercel.app) from `staging` | Dany, Kahan |
| [Images](images/) | Architecture diagram (draw.io source, PNG, SVG), app wireframes and app screenshots | |
| [Video script](video_script.md) | The proposal video's script, two speakers ([PDF](video_script.pdf)) | |

The submitted proposal is frozen at the [`proposal-submission`](https://github.com/codeofduty3/loansight/tree/proposal-submission) tag. The `codelab.md` source and the `codelab/` build are the Codelab. `deploy.yml` rebuilds it with claat and deploys it: a merge to `staging` updates [loansight-codelab-staging.vercel.app](https://loansight-codelab-staging.vercel.app), and a merge to `main` updates [loansight-codelab.vercel.app](https://loansight-codelab.vercel.app).

## Writing a docs section

Every issue's checklist names the section of a `docs/*.md` page it fills in. Each unwritten section starts with a `_TODO (issue)_` line, followed by a table with the columns we want and one example row in _[italics]_. In the same PR as the code, write the section's opening sentences, replace the example row with real rows, and delete the `_TODO_` line. Add columns if you need them, but keep the ones given. A good model is [Model configuration (LiteLLM)](agents.md#model-configuration-litellm) in the agents page.

### Every section has

1. **What it is, in one or two sentences**, for someone who hasn't read the code.
2. **Where it lives:** links to the code, the Airflow task, the S3 path or the endpoint, relative to the page (for example `../pipeline/...`).
3. **How it works, as built:** the steps, rules or settings, with real names (`gold/loan_scores`, `export_serving`, `review_queue_size`). Numbers come with their source and date, for example "PR-AUC 0.0xx on the June 2024 held-out release (run on 2026-12-10)".
4. **Where it differs from the proposal, and why:** a three-column table, Proposal / As built / Why. Leave it out only if nothing differs.

Until the code lands, a section can describe the plan if it starts with **Planned (issue, not built yet).** Change it to as built when the code merges.

### By kind of section

| Kind | Also include | Format |
|---|---|---|
| **A table or file** (gold tables, serving file, `model_registry`) | What one row is, who writes it, who reads it | A column table: Column / Type / Meaning, **one column per row**, never two names on one row. Types: `string`, `int`, `decimal`, `bool`, `date`, `code`, `list of …`. See [Serving file](data.md#serving-file). |
| **A procedure** (deploy, rollback, backfill, a new release, restore) | When to do it, what you need first, how to check it worked, what to do if it fails | Numbered steps, each command in its own `bash` block, then a "Check" step |
| **A result** (design check, calibration, golden set, KPIs) | What was measured, on what data, the decision rule, the outcome | A results table with the target next to the measured value, the date or release, and the decision in one sentence |
| **A component** (an agent, a DAG, guardrails, the RAG index) | Inputs, outputs, settings, failure behavior | A short flow (a list or a small diagram), then a settings table: Setting / Value / Why |

### Style

- Short sentences, plain words, present tense: "The API builds the queue", not "will build" or "is built by".
- Real names in backticks, exactly as in the code.
- No copied code or long logs: link to the file instead.
- Update the **Status** line at the top of the page once its sections are written.

**Done when:** a teammate who didn't build it can run or explain it from the page alone, with no `_TODO_` left in the section.
