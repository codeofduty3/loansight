# Proof-of-concept notebooks

Each notebook is saved with its outputs, so you can read it on GitHub without running anything.

| Notebook | Covers |
|---|---|
| [01 · Ingestion and sampling](01_ingestion_and_sampling.ipynb) | Fannie Mae API flow (token → signed link → download), layout and sample-share gates, per-quarter manifest with checksums, sample share by year, sampling-hash reproducibility |
| [02 · Schema and data quality](02_schema_and_data_quality.ipynb) | Field counts, positions 111–114, duplicate loan-months, missing values, out-of-range values, forbearance coding and the field 102 discrepancy |
| [03 · Default label](03_default_label.ipynb) | Label built from monthly records, checked against the modeling table; default rates by vintage; 2020 Q1 outcome mix and strict-definition sensitivity |
| [04 · Context sources](04_context_sources.ipynb) | HMDA, FHFA, BLS and FRED joins: coverage by fallback tier, missing values, HMDA cache. Why only Fannie Mae and HMDA are kept |
| [05 · Models and decision rule](05_models_and_decision_rule.ipynb) | Out-of-time test (train 2019, test 2020–2021), logistic vs XGBoost A and B, three seeds, bootstrap interval, decision rule, SHAP drivers |
| [06 · EDA](06_eda.ipynb) | Origination distributions, loans by state, delinquency by loan age, forbearance spike, refinance wave |
| [07 · Simple rules](07_rules_baseline.ipynb) | Threshold rules checked at each quarterly release (2019–2021): share of loans flagged, precision, recall and lift for defaults in the next 12 months; what the rules miss; point-in-time check |
| [08 · Model vs rules](08_model_vs_rules.ipynb) | Logistic model on payment history and origination features (train 2019 releases, validate March 2020, test 2021) compared with the rules at the same list size, overall and for current loans; calibration; drivers |
| [09 · Model vs rules after the pandemic](09_model_vs_rules_2024.ipynb) | Same comparison with train on the 2021–2022 releases, validate March 2023, test 2024, using all 24 acquisition quarters (2019–2024); results for older and newer loans; rules plus model; which flagged loans to review first (model vs tier order); loans with no payment trouble (model vs loan-detail rules and simple credit-score and risk-point rankings); calibration; drivers |

## Running them

```bash
python3.11 -m venv .venv && .venv/bin/pip install -r research/requirements.txt   # from the repo root
```

```bash
export LOANSIGHT_DATA=~/fannie_raw
```

```bash
cd research/notebooks && ../../.venv/bin/jupyter nbconvert --to notebook --execute --inplace 0*.ipynb
```

`LOANSIGHT_DATA` must contain the 20% samples and cached source files (see [`../data-prototyping/README.md`](../data-prototyping/README.md)). The notebooks never call the Fannie Mae or HMDA APIs. To rebuild a quarter from the API, use [`sample_quarters.sh`](../data-prototyping/scripts/sample_quarters.sh) with credentials in environment variables.

`LOANSIGHT_DATA` now holds 24 quarters (2019 Q1 – 2024 Q4). Notebooks 01–06 read every `*_sample.parquet` file and were run when only the 2019–2021 quarters existed, so re-running them now would include the newer loans. Notebooks 07 and 08 should give the same results either way (not re-run to confirm), since their releases end in 2021 and newer loans have no records before 2022.

`_build_notebooks.py` generates the notebook files. Edit it and re-run it to change them.
