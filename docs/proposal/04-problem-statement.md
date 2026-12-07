[LoanSight proposal](../../README.md) › [Contents](README.md) › 4. Problem statement

# 4. Problem statement

## 4.1 Current challenges

- **Fragmented data:** loan performance and lending activity come from separate agencies' systems, formats and release schedules.
- **Big-data bottlenecks:** a single acquisition quarter has about 28 million loan-month rows, and the full history needs distributed processing or careful sampling.
- **Manual workflows:** analysts hand-build extracts and reports for each question.
- **Too many flags, no order:** loans with payment trouble (Section 2.2) are about 3.7% of active loans each release, roughly 400,000 loans among 2019–2024 originations alone. No team can review that many, so the order of review matters as much as the list.
- **Hidden risk:** in our 2024 test releases, about a third of next year's defaults came from loans with clean payment records, and in 2020 the share was far higher. Payment rules cannot see these loans, and simple thresholds on credit score, DTI or LTV find them only weakly.
- **Black-box risk scores:** model outputs are rarely explained in terms non-technical stakeholders can act on.

## 4.2 Opportunities

- **Scalable pipelines:** a Spark-based pipeline processes each quarter in parallel and adds new releases as they are published.
- **Use rules and models where each works best:** transparent payment rules for loans that are late or recently in forbearance; a model only for loans with clean payment records, where no payment rule can fire, held to beating simple rankings on credit score, DTI and LTV.
- **LLM-assisted analysis:** analysts ask questions in plain English, and the agent writes and runs validated read-only SQL.
- **Explainable flags:** each flag comes with its reason (the rule that fired, or the model's main drivers) and a plain-English explanation grounded in Fannie Mae guidance.
- **Automated decision support:** each quarterly release re-scores every active loan and refreshes both lists, with the change since the previous release; analysts see where payment trouble is growing and what changed, and review the hidden-risk queue.

## 4.3 Existing tools and where LoanSight fits

Mortgage credit monitoring is a mature field. Fannie Mae uses Desktop Underwriter at origination and runs its own loan-level default, prepayment and loss models on its full data, which includes fields the public files leave out (updated credit scores, automated property valuations, servicer data that is days old rather than months). Servicers run their own behavioral and collections scores. Commercial tools come from ICE (formerly Black Knight), CoreLogic, Moody's Analytics, Andrew Davidson and others, and platforms such as dv01 and Recursion work with this same public data.

LoanSight does not compete with those systems. Its contribution is an **open, reproducible reference pipeline** on public data: scoring that uses only data available at each release, a published comparison of rules against a model, flags explained in plain English with citations to Fannie Mae's guides, and a fairness check. That is useful to groups without vendor licenses, such as smaller lenders, housing finance agencies, researchers and students.

---

← [3. Project overview](03-project-overview.md) · [Contents](README.md) · [5.1 Data sources](05-1-data-sources.md) →
