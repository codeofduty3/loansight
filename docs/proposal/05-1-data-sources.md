[LoanSight proposal](../../README.md) › [Contents](README.md) › 5.1 Data sources

# 5.1 Data sources

| # | Source | Access | Content | Why we need it | Expected volume |
|---|---|---|---|---|---|
| 1 | **Fannie Mae Single-Family Loan Performance Data** (primary dataset) | Developer Portal API (`/v1/sf-loan-performance-data/years/{year}/quarters/{quarter}`), OAuth client credentials, returns signed S3 links | Loan-level origination attributes and monthly performance, 114 fields per row | Everything the lists and models use | About 8.5 GiB uncompressed per 2020 quarter (658 MB compressed); 28.3 million loan-month rows in 2020 Q1 alone. The 24 quarters for 2019–2024 hold about 14.6 million loans (measured on a 20% sample of 2.9 million in the prototype), and every new quarter adds more |
| 2 | **HMDA** (FFIEC Data Browser) | Aggregations endpoint, no key required | Applications, decisions and applicant demographics, aggregated to metro × year | The fairness check: Fannie Mae's files have no demographics, so HMDA is the only way to see whether the lists fall more heavily on some communities | Aggregated outputs, small; the underlying HMDA files are tens of GB per year |
| 3 | **Fannie Mae Selling Guide, Servicing Guide and data glossary** (RAG corpus) | Public PDFs and HTML | Underwriting and servicing guidance (delinquency, forbearance, workouts) and file layout documentation | Grounding for the Risk Explainer's explanations | Hundreds of pages, thousands of chunks |
| 4 | **Economic indicators** (stretch goal): FHFA house price index, BLS local unemployment, FRED 30-year mortgage rate | Public downloads and APIs | Metro and state house prices and unemployment; national mortgage rate | Candidate model inputs, kept only if they pass the decision rule (Section 5.7) | Small; already joined in the prototype |

**Why this is big data**

- **Volume:** the 2019–2024 Fannie Mae files contain hundreds of millions of loan-month rows; a single 2020 quarter is 8.5 GiB uncompressed. Rebuilding every loan's history as of each quarterly release needs distributed compute.
- **Variety:** fixed-layout delimited files, JSON API responses, aggregated HMDA tables and unstructured regulatory text.
- **Velocity:** Fannie Mae publishes new data quarterly and HMDA annually, so loads run incrementally as new data appears.
- **Veracity:** coded values, blanks that mean different things in different fields, forbearance-period distortions, layout changes between releases and geographic code changes between years all require handling and auditing.

---

← [4. Problem statement](04-problem-statement.md) · [Contents](README.md) · [5.2 Technology stack](05-2-technology-stack.md) →
