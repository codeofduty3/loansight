# Decision rule 0, dry run on the 20% sample: L43

**Population:** sample · **Model:** L43 · **Queue:** first 10 per tier · **Run:** 2026-12-14 17:41 UTC · **Commit:** `ba99784`

**Verdict: confirmed.** Over 14 releases, the chosen orders' review queues held 308 defaults against 249 for the r2 rule order (+59, 95% interval +36 to +81). The interval is above zero: the design is confirmed.

## By period and tier

| period | scope | releases | queue_loans | defaults_rule | defaults_chosen | difference | releases_ahead | releases_behind | tier_releases_on_model | 95% interval |
|---|---|---|---|---|---|---|---|---|---|---|
| All releases | Tiers 1–4 | 14 | 560 | 249 | 308 | +59 | 11 | 3 | 36 | +36 to +81 |
| All releases | Tier 1 | 14 | 140 | 127 | 127 | +0 | 0 | 0 | 0 | +0 to +0 |
| All releases | Tier 2 | 14 | 140 | 49 | 83 | +34 | 10 | 2 | 14 | +20 to +48 |
| All releases | Tier 3 | 14 | 140 | 38 | 50 | +12 | 6 | 3 | 13 | -1 to +26 |
| All releases | Tier 4 | 14 | 140 | 35 | 48 | +13 | 5 | 2 | 9 | +2 to +24 |
| 2020 in training | Tiers 1–4 | 8 | 320 | 141 | 152 | +11 | 5 | 3 | 19 | -5 to +27 |
| 2020 in training | Tier 1 | 8 | 80 | 76 | 76 | +0 | 0 | 0 | 0 | +0 to +0 |
| 2020 in training | Tier 2 | 8 | 80 | 27 | 36 | +9 | 5 | 2 | 8 | -2 to +20 |
| 2020 in training | Tier 3 | 8 | 80 | 23 | 25 | +2 | 2 | 2 | 7 | -8 to +11 |
| 2020 in training | Tier 4 | 8 | 80 | 15 | 15 | +0 | 1 | 2 | 4 | -7 to +7 |
| No 2020 in training | Tiers 1–4 | 6 | 240 | 108 | 156 | +48 | 6 | 0 | 17 | +32 to +63 |
| No 2020 in training | Tier 1 | 6 | 60 | 51 | 51 | +0 | 0 | 0 | 0 | +0 to +0 |
| No 2020 in training | Tier 2 | 6 | 60 | 22 | 47 | +25 | 5 | 0 | 6 | +16 to +34 |
| No 2020 in training | Tier 3 | 6 | 60 | 15 | 25 | +10 | 4 | 1 | 6 | +1 to +19 |
| No 2020 in training | Tier 4 | 6 | 60 | 20 | 33 | +13 | 4 | 0 | 5 | +4 to +22 |

## By release

| Release | Model | 2020 in training | Order per tier (1–4) | Chosen, per tier | r2, per tier | Model, per tier | Chosen − r2 |
|---|---|---|---|---|---|---|---|
| 2022-03 | 2022-03_r1 | yes | rule, model, model, model | 9, 6, 5, 3 | 9, 3, 5, 0 | 7, 6, 5, 3 | +6 |
| 2022-06 | 2022-06_r1 | yes | rule, model, model, model | 10, 5, 5, 0 | 10, 1, 1, 2 | 6, 5, 5, 0 | +6 |
| 2022-09 | 2022-09_r1 | yes | rule, model, rule, rule | 8, 4, 4, 0 | 8, 6, 4, 0 | 7, 4, 2, 1 | -2 |
| 2022-12 | 2022-12_r1 | yes | rule, model, model, rule | 9, 5, 1, 4 | 9, 2, 1, 4 | 8, 5, 1, 0 | +3 |
| 2023-03 | 2023-03_r1 | yes | rule, model, model, model | 10, 3, 2, 3 | 10, 3, 3, 3 | 8, 3, 2, 3 | -1 |
| 2023-06 | 2023-06_r1 | yes | rule, model, model, rule | 10, 2, 1, 1 | 10, 4, 3, 1 | 7, 2, 1, 2 | -4 |
| 2023-09 | 2023-09_r1 | yes | rule, model, model, model | 10, 5, 4, 2 | 10, 4, 3, 3 | 5, 5, 4, 2 | +1 |
| 2023-12 | 2023-12_r1 | yes | rule, model, model, rule | 10, 6, 3, 2 | 10, 4, 3, 2 | 6, 6, 3, 2 | +2 |
| 2024-03 | 2024-03_r1 | no | rule, model, model, rule | 9, 7, 1, 5 | 9, 3, 3, 5 | 7, 7, 1, 3 | +2 |
| 2024-06 | 2024-06_r1 | no | rule, model, model, model | 7, 6, 5, 6 | 7, 6, 5, 2 | 6, 6, 5, 6 | +4 |
| 2024-09 | 2024-09_r1 | no | rule, model, model, model | 8, 9, 5, 6 | 8, 6, 1, 6 | 8, 9, 5, 6 | +7 |
| 2024-12 | 2024-12_r1 | no | rule, model, model, model | 10, 8, 4, 7 | 10, 3, 2, 3 | 9, 8, 4, 7 | +11 |
| 2025-03 | 2025-03_r1 | no | rule, model, model, model | 9, 9, 5, 4 | 9, 4, 1, 3 | 10, 9, 5, 4 | +10 |
| 2025-06 | 2025-06_r1 | no | rule, model, model, model | 8, 8, 5, 5 | 8, 0, 3, 1 | 7, 8, 5, 5 | +14 |

The interval resamples, within each release and tier, the loans in one queue but not the other (2,000 draws, seed 0).
