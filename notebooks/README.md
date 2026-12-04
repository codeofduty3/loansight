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

## Running them

```bash
python3.11 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

```bash
export LOANSIGHT_DATA=~/fannie_raw
```

```bash
cd notebooks && ../.venv/bin/jupyter nbconvert --to notebook --execute --inplace 0*.ipynb
```

`LOANSIGHT_DATA` must contain the 20% samples and cached source files (see [`../data-prototyping/README.md`](../data-prototyping/README.md)). The notebooks never call the Fannie Mae or HMDA APIs. To rebuild a quarter from the API, use [`sample_quarters.sh`](../data-prototyping/scripts/sample_quarters.sh) with credentials in environment variables.

`_build_notebooks.py` generates the notebook files. Edit it and re-run it to change them.
