# `risk/`: rules, model and lists

**Owner:** Dany · **Package:** `loansight_risk`

| Module | Issue | Writes |
|---|---|---|
| `rules.py`: R1–R4, R9, tiers 1–4, `tier_reason` and the order within a tier ([`docs/model.md` 6.1](../docs/model.md#61-payment-trouble-list)); `loan_flags()` and `trouble_ranks()` take a DataFrame or a table name | R1 | `gold/loan_flags`; the trouble list's `rank` |
| `model.py`: the `L_trouble_v2` inputs from gold columns, one fit (C by PR-AUC, Platt calibration), the JSON model file and numpy scoring with drivers ([`docs/model.md` 7.1](../docs/model.md#71-one-fit)) | R2 | `models/{model_version}/model.json` |
| `retrain.py`: walk-forward retraining, champion check, order check (`retrain`), each tier's order (`order_sources`), scoring (`score_trouble_loans`) ([`docs/model.md` 7.2](../docs/model.md#72-retraining-each-release-walk-forward)) | R2 | a `model_registry` row, `gold/loan_scores` |
| `design_check.py`: the 14-release check and decision rule 0 | R3, R4 | `gold/design_check` |
| `watchlist.py`: the payment-trouble list with each tier in its order, list movement (the API builds the review queues) | R5 | `gold/watchlist`, `gold/list_movement` |
| `fairness.py` | R5 | `gold/fairness_report` |
| `analysis/tier_order.py`: evidence for the order within a tier ([`docs/model.md` 6.1.1](../docs/model.md#611-evidence-for-the-tiers-and-their-order)); not part of the package | R1 | `analysis/tier_order_results.txt` |
| `analysis/queue_v2_r2/`: the model (`L_trouble_v2`) against the r2 order at analyst queue sizes, by tier and training period ([README](analysis/queue_v2_r2/README.md)); not part of the package | R1, R3 | `analysis/queue_v2_r2/tier_summary.md` |
| `analysis/retrain_walk_forward.py`: `retrain.py` run release by release on the 20% sample, against `queue_v2_r2/`; `JUDGED_TIERS=1234` runs the tier-3 variant. `analysis/input_shares.py`: each input's share of the contributions ([`docs/model.md` 7.3](../docs/model.md#73-check-on-the-20-sample)); not part of the package | R2 | `analysis/retrain_walk_forward*.csv`, `*_results.txt`, `input_shares_results.txt` |
| `analysis/tier_order_r2.py`: the r2 order in tiers 1 and 2, chosen by a rule fixed before the run ([`docs/model.md` 6.1.2](../docs/model.md#612-r2-months-behind-in-tier-1-late-months-in-tier-2)); not part of the package | R1 | `analysis/tier_order_r2_results.txt` |
| `analysis/lasso_stability/`: which of `L_trouble_v2`'s inputs carry no signal (lasso stability check), and the 43-column model `L43` against `L_trouble_v2` and the r2 order on the review queues ([README](analysis/lasso_stability/README.md)); development evidence for R4, not part of the package | R4 | `analysis/lasso_stability/lasso_stability_results.txt`, `analysis/lasso_stability/queue_l43_results.txt` |

The Airflow tasks in `pipeline/` call these functions (issue D7). Keep them free of Airflow imports, so they run the same way in tests, in notebooks and in the DAG.

Spec: [`docs/model.md`](../docs/model.md). Results go in [`docs/evaluation.md`](../docs/evaluation.md).

```bash
make test-risk
```
