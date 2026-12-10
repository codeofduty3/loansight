# `common/`: shared contracts and logic

**Owners:** Dany, Julio · **Package:** `loansight_common`

Code that two or more components must agree on. If the pipeline writes it and the API, risk jobs or agents read it, its definition belongs here, with tests.

| Module | What it holds | Status |
|---|---|---|
| `releases.py` | Release months (`YYYY-MM`, quarter-end): parse, format, previous release | done |
| `schemas.py` | Column names and types for every gold and serving table, plus the `serving/current.json` format | issue S2 |
| `labels.py` | Default definition, eligibility and the 12-month outcome (`outcome_for_loan`) | done (D4) |
| `features.py` | Point-in-time behavior features and origination transforms; `SNAPSHOT_COLUMNS` and `OUTCOME_COLUMNS` name the gold columns until `schemas.py` lands | done (D4) |

The spec for these tables is the gold table design in proposal Section 5.4, at the [`proposal-submission`](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-4-data-processing.md) tag, and [`docs/model.md`](../docs/model.md).

```bash
make test-common      # or: scripts/ci/test_component.sh common
```

Keep this package light: no Spark, Airflow or LLM imports, so every component can install it.
