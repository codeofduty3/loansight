# Documentation

| Page | What it covers | Owner |
|---|---|---|
| [Architecture](architecture.md) | How the parts fit together, the DAGs, AWS resources, environments | Dany |
| [Data](data.md) | Sources, bronze/silver/gold, the gold tables, data-quality checks | Julio |
| [Model and the two lists](model.md) | The label, rules and tiers, the model, retraining, the lists | Dany |
| [Agents](agents.md) | Router, agents, MCP tools, RAG, guardrails, fallbacks | Kahan |
| [Evaluation](evaluation.md) | The 14-release check, fairness, LLM evaluation, KPIs | Dany, Kahan |
| [Operations](operations.md) | Deploy, rollback, a new release, backfill, secrets, costs | Dany, Julio |
| [Token and cost report](cost-report.md) | LLM tokens and cost, AWS costs | Kahan |
| [API spec](api/openapi.yaml) | OpenAPI 3.1 contract, published at [loansight-api-docs-staging.vercel.app](https://loansight-api-docs-staging.vercel.app). **This is the staging spec, the contract we are building against. It switches to the production link after release.** | Dany, Kahan |
| [Images](images/) | Architecture diagram (draw.io source, PNG, SVG) and app wireframes | |

The submitted proposal is frozen at the [`proposal-submission`](https://github.com/codeofduty3/loansight/tree/proposal-submission) tag. The `codelab.md` source and the `codelab/` build are the Codelab. `deploy.yml` rebuilds it with claat and deploys it: a merge to `staging` updates [loansight-codelab-staging.vercel.app](https://loansight-codelab-staging.vercel.app), and a merge to `main` updates [loansight-codelab.vercel.app](https://loansight-codelab.vercel.app), which shows the proposal Codelab until the first release.
