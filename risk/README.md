# `risk/`: rules, model and lists

**Owner:** Dany · **Package:** `loansight_risk`

| Module | Issue | Writes |
|---|---|---|
| `rules.py`: R1–R4, R9 and tiers 1–4 | R1 | `gold/loan_flags` |
| `model.py`, `retrain.py`: logistic regression, calibration, champion check, scoring | R2 | `models/{version}/`, `model_registry`, `gold/loan_scores` |
| `design_check.py`: the 14-release check and decision rule 0 | R3, R4 | `gold/design_check` |
| `watchlist.py`: both lists, the review queue, list movement | R5 | `gold/watchlist`, `gold/list_movement` |
| `fairness.py` | R5 | `gold/fairness_report` |

The Airflow tasks in `pipeline/` call these functions (issue D7). Keep them free of Airflow imports, so they run the same way in tests, in notebooks and in the DAG.

Spec: [`docs/model.md`](../docs/model.md). Results go in [`docs/evaluation.md`](../docs/evaluation.md).

```bash
make test-risk
```
