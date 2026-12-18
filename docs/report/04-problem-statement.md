[LoanSight report](../../README.md) › [Contents](README.md) › 4. Problem statement

# 4. Problem statement

## 4.1 Current challenges

- **Fragmented data:** loan performance and lending activity come from separate agencies' systems, formats and release schedules. Even shared codes drift: Fannie Mae moved to new metro codes in late 2025, so older releases need a map before they can join HMDA ([HMDA context](../data.md#hmda-context)).
- **Big-data bottlenecks:** a full Fannie Mae release is 752,361,905 loan-month rows. Loading the whole history on the processing instance took 4 h 48 min for download and silver and 5 h 41 min for gold (Dec 13 2026, [backfill run report](../backfill-aws-report.md)).
- **Manual workflows:** analysts hand-build extracts and reports for each question.
- **Too many flags, no order:** loans with payment trouble are hundreds of thousands a release. At June 2025, the list held 347,041 loans outside the 20% development sample alone ([Design check](../evaluation.md#design-check-14-releases)). No team can review that many, so the order of review matters as much as the list.
- **Hidden risk:** on the 20% development sample, loans with clean payment records held 31.2% of next year's defaults in the 2024 test releases, at a 0.24% base rate; in the releases from 2019 to March 2020, 79% to 91% of defaults came from loans that were current at the release ([model.md Section 5](../model.md#5-snapshot-table)). Payment rules cannot see these loans, and a model finds them only weakly: its top 0.5% of them defaulted at 0.78–3.57% across 14 releases (20% sample, 2026-12-10), so LoanSight does not list them.
- **Black-box risk scores:** model outputs are rarely explained in terms non-technical stakeholders can act on.

## 4.2 Opportunities

- **Scalable pipelines:** a Spark-based pipeline processes quarters in parallel and adds new releases as they are published. Once history is loaded, a new release adds one gold build (12.3 min for June 2026) and about 3.3 minutes of risk steps, plus the export ([Operations](../operations.md#steps-3-and-4-the-risk-tables-and-the-serving-file)).
- **Use rules and models where each works best:** transparent payment rules choose the loans and their tiers; inside each tier, the rule order or a model's probability of default, whichever caught more defaults in the tier's first 50 on recent releases. On the 14-release check the order check chose the rule for tier 1 in 13 of 14 releases and the model for tiers 2, 3 and 4 in all 14 ([Design check](../evaluation.md#design-check-14-releases)).
- **LLM-assisted analysis:** analysts ask questions in plain English, and the agent writes and runs validated read-only SQL, showing the SQL and the rows with its answer.
- **Explainable flags:** each flag comes with its reason (the tier's rule, plus the model's main drivers compared with typical loans on the list) and a plain-English explanation that cites Fannie Mae guidance.
- **Automated decision support:** each quarterly release re-scores every loan on the list and refreshes it, with the change since the previous release; analysts see where payment trouble is growing, work a review queue of 50 in each tier, and follow the loans they confirmed to their outcomes.

## 4.3 Existing tools and where LoanSight fits

Mortgage credit monitoring is a mature field. Fannie Mae uses Desktop Underwriter at origination and runs its own loan-level default, prepayment and loss models on its full data, which includes fields the public files leave out (updated credit scores, automated property valuations, servicer data that is days old rather than months). Servicers run their own behavioral and collections scores. Commercial tools come from ICE (formerly Black Knight), CoreLogic, Moody's Analytics, Andrew Davidson and others, and platforms such as dv01 and Recursion work with this same public data.

LoanSight does not compete with those systems. Its contribution is an **open, reproducible reference pipeline** on public data: scoring that uses only data available at each release, a published comparison of a rule order against a model on loans the two were never tuned on, flags explained in plain English with citations to Fannie Mae's guides, and a fairness report. That is useful to groups without vendor licenses, such as smaller lenders, housing finance agencies, researchers and students.

---

← [3. Project overview](03-project-overview.md) · [Contents](README.md) · [5.1 Data sources](05-1-data-sources.md) →
