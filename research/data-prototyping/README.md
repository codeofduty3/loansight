# Data prototyping

This folder holds two things:

1. **The first prototyping phase**, kept exactly as it was run: the original download-and-sample script, the first models (origination-only logistic regression vs XGBoost, economic features, out-of-time tests) and the full 2020 Q1 file audit. That work predates the two-list design. Notebooks 01–06 in [`../notebooks`](../notebooks) re-run most of it from the saved samples, with explanations and audit checks.
2. **The result tables written by the notebooks** (`outputs/`), including those of notebooks 07–09, which compare simple rules with the model and lead to the current design: a payment-trouble list ranked by tiers and a hidden-risk list ranked by the model (proposal Section 5.8, Findings 1–5, at the [`proposal-submission`](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-8-proof-of-concept.md) tag).

Everything here uses a 20% sample of loans. The pipeline uses every loan.

## Scripts (`scripts/`)

| Script | What it does |
|---|---|
| [`sample_quarters.sh`](scripts/sample_quarters.sh) | Ingestion for one or more quarters: OAuth token → signed S3 link → download → layout gate (114 fields) → 20% loan sample with `hash(loan_id) % 5 = 0` in DuckDB → sample-share gate (19–21%) → `{year}{quarter}_sample.parquet`. Credentials come from `FNMA_CLIENT_ID` / `FNMA_CLIENT_SECRET` environment variables. |
| [`build_stack.py`](scripts/build_stack.py) | Builds `train_stack.parquet` (one row per loan) from the 2019–2021 samples: default label within 36 months, origination features, FHFA, BLS and FRED joins, HMDA fetch and fallback tiers, conditional population flag. |
| [`model_2020Q1.py`](scripts/model_2020Q1.py) | Single-quarter pilot on the full 2020 Q1 file: logistic regression, XGBoost A and B, bootstrap, decision rule, SHAP. |
| [`ablate_2020Q1.py`](scripts/ablate_2020Q1.py) | Ablation of each economic source on the 2020 Q1 pilot, plus three extra seeds. |
| [`model_oot.py`](scripts/model_oot.py) | Out-of-time test (train 2019, test 2020–2021), conditional label. |
| [`model_oot_uncond.py`](scripts/model_oot_uncond.py) | Same, unconditional label. |

## Outputs (`outputs/`)

**First phase (scripts and notebooks 01–05)**

| File | Contents |
|---|---|
| [`audit_2020Q1.txt`](outputs/audit_2020Q1.txt) | Full 2020 Q1 file audit: fields per row, positions 111–114, field 102 values by month |
| [`oot_conditional.txt`](outputs/oot_conditional.txt) | Out-of-time results, conditional label |
| [`oot_unconditional.txt`](outputs/oot_unconditional.txt) | Out-of-time results, unconditional label |
| [`sample_manifest.csv`](outputs/sample_manifest.csv) | Per-quarter manifest written by notebook 01 (size, SHA-256, fields, rows, loans, period range) |

**Rules vs model (notebooks 07–09)**

Each release's loans are checked for default in the next 12 months. "Precision" is the share of flagged loans that defaulted; "recall" is the share of all defaults that were flagged.

| File | Written by | Contents |
|---|---|---|
| [`rules_baseline.csv`](outputs/rules_baseline.csv) | Notebook 07 | Each simple rule (R1–R11) across the 2019–2021 releases: share of loans flagged, precision, recall, lift over the base rate |
| [`model_vs_rules.csv`](outputs/model_vs_rules.csv) | Notebook 08 | Model trained on 2019 releases vs each rule on 2021 releases, at the rule's list size: precision and recall for both, for all loans and for loans current at the release |
| [`model_vs_rules_2024.csv`](outputs/model_vs_rules_2024.csv) | Notebook 09 | The same comparison with the model trained on 2021–2022 releases and tested on 2024 |
| [`review_order_2024.csv`](outputs/review_order_2024.csv) | Notebook 09 | Ordering the payment-trouble list: default rate and share of the list's defaults found in the top 5%, 10%, 25% and 50% when ordered by the model, by tiers, or in no order |
| [`no_trouble_loans_2024.csv`](outputs/no_trouble_loans_2024.csv) | Notebook 09 | Loans with clean payment records: loan-detail rules (S1–S4) vs the model at each rule's list size, for the full model (L) and the origination-only model (O) |
| [`no_trouble_simple_scores_2024.csv`](outputs/no_trouble_simple_scores_2024.csv) | Notebook 09 | Loans with clean payment records: the model (with and without payment history) vs lowest credit score first and risk points, at the top 0.5%, 1% and 5% |

## Data (not in Git)

The raw files and samples live outside the repo, in `$LOANSIGHT_DATA` (default `~/fannie_raw`):

- the 24 `*_sample.parquet` files (2019 Q1 – 2024 Q4);
- `train_stack.parquet`;
- `hmda_raw/*.jsonl`;
- the FHFA, BLS and FRED downloads.

In the pipeline, these move to the S3 bronze, silver and gold layers.
