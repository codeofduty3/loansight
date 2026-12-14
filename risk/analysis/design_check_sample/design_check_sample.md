# Decision rule 0, dry run on the 20% sample

**Population:** sample · **Model:** L_trouble_v2 · **Queue:** first 10 per tier · **Run:** 2026-12-14 17:16 UTC · **Commit:** `ba99784`

**Verdict: confirmed.** Over 14 releases, the chosen orders' review queues held 298 defaults against 249 for the r2 rule order (+49, 95% interval +28 to +70). The interval is above zero: the design is confirmed.

## By period and tier

| period | scope | releases | queue_loans | defaults_rule | defaults_chosen | difference | releases_ahead | releases_behind | tier_releases_on_model | 95% interval |
|---|---|---|---|---|---|---|---|---|---|---|
| All releases | Tiers 1–4 | 14 | 560 | 249 | 298 | +49 | 8 | 4 | 34 | +28 to +70 |
| All releases | Tier 1 | 14 | 140 | 127 | 127 | +0 | 0 | 0 | 0 | +0 to +0 |
| All releases | Tier 2 | 14 | 140 | 49 | 78 | +29 | 10 | 2 | 14 | +15 to +43 |
| All releases | Tier 3 | 14 | 140 | 38 | 47 | +9 | 4 | 3 | 9 | -3 to +20 |
| All releases | Tier 4 | 14 | 140 | 35 | 46 | +11 | 6 | 4 | 11 | +0 to +23 |
| 2020 in training | Tiers 1–4 | 8 | 320 | 141 | 144 | +3 | 3 | 3 | 18 | -13 to +20 |
| 2020 in training | Tier 1 | 8 | 80 | 76 | 76 | +0 | 0 | 0 | 0 | +0 to +0 |
| 2020 in training | Tier 2 | 8 | 80 | 27 | 36 | +9 | 5 | 1 | 8 | -2 to +21 |
| 2020 in training | Tier 3 | 8 | 80 | 23 | 23 | +0 | 1 | 1 | 4 | -8 to +8 |
| 2020 in training | Tier 4 | 8 | 80 | 15 | 9 | -6 | 2 | 3 | 6 | -13 to +1 |
| No 2020 in training | Tiers 1–4 | 6 | 240 | 108 | 154 | +46 | 5 | 1 | 16 | +31 to +60 |
| No 2020 in training | Tier 1 | 6 | 60 | 51 | 51 | +0 | 0 | 0 | 0 | +0 to +0 |
| No 2020 in training | Tier 2 | 6 | 60 | 22 | 42 | +20 | 5 | 1 | 6 | +11 to +29 |
| No 2020 in training | Tier 3 | 6 | 60 | 15 | 24 | +9 | 3 | 2 | 5 | +0 to +17 |
| No 2020 in training | Tier 4 | 6 | 60 | 20 | 37 | +17 | 4 | 1 | 5 | +9 to +25 |

## By release

| Release | Model | 2020 in training | Order per tier (1–4) | Chosen, per tier | r2, per tier | Model, per tier | Chosen − r2 |
|---|---|---|---|---|---|---|---|
| 2022-03 | 2022-03_r1 | yes | rule, model, model, rule | 9, 5, 5, 0 | 9, 3, 5, 0 | 5, 5, 5, 2 | +2 |
| 2022-06 | 2022-06_r1 | yes | rule, model, rule, model | 10, 4, 1, 0 | 10, 1, 1, 2 | 1, 4, 8, 0 | +1 |
| 2022-09 | 2022-09_r1 | yes | rule, model, rule, model | 8, 3, 4, 1 | 8, 6, 4, 0 | 6, 3, 2, 1 | -2 |
| 2022-12 | 2022-12_r1 | yes | rule, model, rule, model | 9, 6, 1, 0 | 9, 2, 1, 4 | 5, 6, 3, 0 | +0 |
| 2023-03 | 2023-03_r1 | yes | rule, model, rule, model | 10, 3, 3, 3 | 10, 3, 3, 3 | 7, 3, 3, 3 | +0 |
| 2023-06 | 2023-06_r1 | yes | rule, model, model, model | 10, 4, 1, 2 | 10, 4, 3, 1 | 6, 4, 1, 2 | -1 |
| 2023-09 | 2023-09_r1 | yes | rule, model, model, model | 10, 5, 3, 1 | 10, 4, 3, 3 | 6, 5, 3, 1 | -1 |
| 2023-12 | 2023-12_r1 | yes | rule, model, model, rule | 10, 6, 5, 2 | 10, 4, 3, 2 | 8, 6, 5, 4 | +4 |
| 2024-03 | 2024-03_r1 | no | rule, model, model, rule | 9, 7, 2, 5 | 9, 3, 3, 5 | 8, 7, 2, 5 | +3 |
| 2024-06 | 2024-06_r1 | no | rule, model, model, model | 7, 2, 4, 5 | 7, 6, 5, 2 | 7, 2, 4, 5 | -2 |
| 2024-09 | 2024-09_r1 | no | rule, model, model, model | 8, 7, 5, 5 | 8, 6, 1, 6 | 9, 7, 5, 5 | +4 |
| 2024-12 | 2024-12_r1 | no | rule, model, model, model | 10, 8, 5, 8 | 10, 3, 2, 3 | 9, 8, 5, 8 | +13 |
| 2025-03 | 2025-03_r1 | no | rule, model, model, model | 9, 9, 5, 7 | 9, 4, 1, 3 | 9, 9, 5, 7 | +13 |
| 2025-06 | 2025-06_r1 | no | rule, model, rule, model | 8, 9, 3, 7 | 8, 0, 3, 1 | 9, 9, 4, 7 | +15 |

The interval resamples, within each release and tier, the loans in one queue but not the other (2,000 draws, seed 0).
