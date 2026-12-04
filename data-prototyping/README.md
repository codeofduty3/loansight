# Data prototyping

The original scripts and saved outputs from the prototyping phase, kept exactly as they were run. The notebooks in [`../notebooks`](../notebooks) re-run most of this work from the saved samples, with explanations and audit checks.

## Scripts (`scripts/`)

| Script | What it does |
|---|---|
| [`sample_quarters.sh`](scripts/sample_quarters.sh) | Ingestion for one or more quarters: OAuth token → signed S3 link → download → layout gate (114 fields) → 20% loan sample with `hash(loan_id) % 5 = 0` in DuckDB → sample-share gate (19–21%) → `{year}{quarter}_sample.parquet`. Credentials come from `FNMA_CLIENT_ID` / `FNMA_CLIENT_SECRET` environment variables. |
| [`build_stack.py`](scripts/build_stack.py) | Builds `train_stack.parquet` (one row per loan) from the 12 samples: default label, origination features, FHFA, BLS and FRED joins, HMDA fetch and fallback tiers, conditional population flag. |
| [`model_2020Q1.py`](scripts/model_2020Q1.py) | Single-quarter pilot on the full 2020 Q1 file: logistic regression, XGBoost A and B, bootstrap, decision rule, SHAP. |
| [`ablate_2020Q1.py`](scripts/ablate_2020Q1.py) | Ablation of each economic source on the 2020 Q1 pilot, plus three extra seeds. |
| [`model_oot.py`](scripts/model_oot.py) | Out-of-time test (train 2019, test 2020–2021), conditional label. |
| [`model_oot_uncond.py`](scripts/model_oot_uncond.py) | Same, unconditional label. |

## Outputs (`outputs/`)

| File | Contents |
|---|---|
| [`audit_2020Q1.txt`](outputs/audit_2020Q1.txt) | Full 2020 Q1 file audit: fields per row, positions 111–114, field 102 values by month |
| [`oot_conditional.txt`](outputs/oot_conditional.txt) | Out-of-time results, conditional label |
| [`oot_unconditional.txt`](outputs/oot_unconditional.txt) | Out-of-time results, unconditional label |
| `sample_manifest.csv` | Per-quarter manifest written by notebook 01 (size, SHA-256, fields, rows, loans, period range) |

## Data (not in Git)

The raw files and samples (about 1.9 GB) live outside the repo, in `$LOANSIGHT_DATA` (default `~/fannie_raw`): the 12 `*_sample.parquet` files, `train_stack.parquet`, `hmda_raw/*.jsonl`, and the FHFA, BLS and FRED downloads. In the pipeline they move to the S3 bronze, silver and gold layers.
