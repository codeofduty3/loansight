# R4: decision rule 0 on the loans outside the 20% sample

**Inputs:** In each tier's first 50 by the model, summed over tiers 1–4 and the releases, L43 held 1481 defaults and L_trouble_v2 1468: L43 replaces L_trouble_v2.

**Design (L43): confirmed.** Over 14 releases, the chosen orders' review queues held 1514 defaults against 1174 for the r2 rule order (+340, 95% interval +285 to +396). The interval is above zero: the design is confirmed.

## Rule 0 with L43

**Population:** outside_sample · **Model:** L43 · **Queue:** first 50 per tier · **Run:** 2026-12-14 18:14 UTC · **Commit:** `ba99784`

**Verdict: confirmed.** Over 14 releases, the chosen orders' review queues held 1514 defaults against 1174 for the r2 rule order (+340, 95% interval +285 to +396). The interval is above zero: the design is confirmed.

## By period and tier

| period | scope | releases | queue_loans | defaults_rule | defaults_chosen | difference | releases_ahead | releases_behind | tier_releases_on_model | 95% interval |
|---|---|---|---|---|---|---|---|---|---|---|
| All releases | Tiers 1–4 | 14 | 2800 | 1174 | 1514 | +340 | 14 | 0 | 43 | +285 to +396 |
| All releases | Tier 1 | 14 | 700 | 583 | 582 | -1 | 0 | 1 | 1 | -8 to +6 |
| All releases | Tier 2 | 14 | 700 | 246 | 420 | +174 | 14 | 0 | 14 | +141 to +206 |
| All releases | Tier 3 | 14 | 700 | 164 | 257 | +93 | 14 | 0 | 14 | +60 to +123 |
| All releases | Tier 4 | 14 | 700 | 181 | 255 | +74 | 11 | 2 | 14 | +42 to +104 |
| 2020 in training | Tiers 1–4 | 8 | 1600 | 639 | 798 | +159 | 8 | 0 | 24 | +118 to +198 |
| 2020 in training | Tier 1 | 8 | 400 | 337 | 337 | +0 | 0 | 0 | 0 | +0 to +0 |
| 2020 in training | Tier 2 | 8 | 400 | 125 | 205 | +80 | 8 | 0 | 8 | +54 to +105 |
| 2020 in training | Tier 3 | 8 | 400 | 87 | 135 | +48 | 8 | 0 | 8 | +25 to +71 |
| 2020 in training | Tier 4 | 8 | 400 | 90 | 121 | +31 | 6 | 1 | 8 | +9 to +53 |
| No 2020 in training | Tiers 1–4 | 6 | 1200 | 535 | 716 | +181 | 6 | 0 | 19 | +141 to +218 |
| No 2020 in training | Tier 1 | 6 | 300 | 246 | 245 | -1 | 0 | 1 | 1 | -8 to +6 |
| No 2020 in training | Tier 2 | 6 | 300 | 121 | 215 | +94 | 6 | 0 | 6 | +73 to +114 |
| No 2020 in training | Tier 3 | 6 | 300 | 77 | 122 | +45 | 6 | 0 | 6 | +23 to +67 |
| No 2020 in training | Tier 4 | 6 | 300 | 91 | 134 | +43 | 5 | 1 | 6 | +21 to +64 |

## By release

| Release | Model | 2020 in training | Order per tier (1–4) | Chosen, per tier | r2, per tier | Model, per tier | Chosen − r2 |
|---|---|---|---|---|---|---|---|
| 2022-03 | 2022-03_r1 | yes | rule, model, model, model | 44, 30, 21, 13 | 44, 9, 9, 7 | 35, 30, 21, 13 | +39 |
| 2022-06 | 2022-06_r1 | yes | rule, model, model, model | 38, 20, 14, 12 | 38, 8, 8, 5 | 42, 20, 14, 12 | +25 |
| 2022-09 | 2022-09_r1 | yes | rule, model, model, model | 40, 26, 11, 14 | 40, 15, 10, 8 | 36, 26, 11, 14 | +18 |
| 2022-12 | 2022-12_r1 | yes | rule, model, model, model | 38, 21, 17, 8 | 38, 13, 13, 17 | 38, 21, 17, 8 | +3 |
| 2023-03 | 2023-03_r1 | yes | rule, model, model, model | 43, 24, 18, 22 | 43, 18, 6, 10 | 39, 24, 18, 22 | +30 |
| 2023-06 | 2023-06_r1 | yes | rule, model, model, model | 46, 22, 18, 13 | 46, 21, 15, 10 | 40, 22, 18, 13 | +7 |
| 2023-09 | 2023-09_r1 | yes | rule, model, model, model | 46, 34, 20, 18 | 46, 27, 12, 18 | 39, 34, 20, 18 | +15 |
| 2023-12 | 2023-12_r1 | yes | rule, model, model, model | 42, 28, 16, 21 | 42, 14, 14, 15 | 36, 28, 16, 21 | +22 |
| 2024-03 | 2024-03_r1 | no | model, model, model, model | 41, 31, 26, 20 | 42, 18, 11, 14 | 41, 31, 26, 20 | +33 |
| 2024-06 | 2024-06_r1 | no | rule, model, model, model | 46, 38, 16, 21 | 46, 25, 14, 12 | 42, 38, 16, 21 | +24 |
| 2024-09 | 2024-09_r1 | no | rule, model, model, model | 41, 35, 20, 25 | 41, 24, 13, 18 | 40, 35, 20, 25 | +25 |
| 2024-12 | 2024-12_r1 | no | rule, model, model, model | 40, 35, 17, 14 | 40, 15, 11, 17 | 40, 35, 17, 14 | +23 |
| 2025-03 | 2025-03_r1 | no | rule, model, model, model | 42, 37, 25, 27 | 42, 20, 14, 12 | 41, 37, 25, 27 | +43 |
| 2025-06 | 2025-06_r1 | no | rule, model, model, model | 35, 39, 18, 27 | 35, 19, 14, 18 | 40, 39, 18, 27 | +33 |

The interval resamples, within each release and tier, the loans in one queue but not the other (2,000 draws, seed 0).

## The other spec, for comparison

**Population:** outside_sample · **Model:** L_trouble_v2 · **Queue:** first 50 per tier · **Run:** 2026-12-14 18:14 UTC · **Commit:** `ba99784`

**Verdict: confirmed.** Over 14 releases, the chosen orders' review queues held 1512 defaults against 1174 for the r2 rule order (+338, 95% interval +282 to +395). The interval is above zero: the design is confirmed.

## By period and tier

| period | scope | releases | queue_loans | defaults_rule | defaults_chosen | difference | releases_ahead | releases_behind | tier_releases_on_model | 95% interval |
|---|---|---|---|---|---|---|---|---|---|---|
| All releases | Tiers 1–4 | 14 | 2800 | 1174 | 1512 | +338 | 14 | 0 | 42 | +282 to +395 |
| All releases | Tier 1 | 14 | 700 | 583 | 583 | +0 | 0 | 0 | 0 | +0 to +0 |
| All releases | Tier 2 | 14 | 700 | 246 | 405 | +159 | 14 | 0 | 14 | +128 to +192 |
| All releases | Tier 3 | 14 | 700 | 164 | 280 | +116 | 14 | 0 | 14 | +84 to +145 |
| All releases | Tier 4 | 14 | 700 | 181 | 244 | +63 | 11 | 3 | 14 | +31 to +93 |
| 2020 in training | Tiers 1–4 | 8 | 1600 | 639 | 786 | +147 | 8 | 0 | 24 | +106 to +187 |
| 2020 in training | Tier 1 | 8 | 400 | 337 | 337 | +0 | 0 | 0 | 0 | +0 to +0 |
| 2020 in training | Tier 2 | 8 | 400 | 125 | 191 | +66 | 8 | 0 | 8 | +42 to +92 |
| 2020 in training | Tier 3 | 8 | 400 | 87 | 145 | +58 | 8 | 0 | 8 | +35 to +81 |
| 2020 in training | Tier 4 | 8 | 400 | 90 | 113 | +23 | 6 | 2 | 8 | +1 to +45 |
| No 2020 in training | Tiers 1–4 | 6 | 1200 | 535 | 726 | +191 | 6 | 0 | 18 | +153 to +228 |
| No 2020 in training | Tier 1 | 6 | 300 | 246 | 246 | +0 | 0 | 0 | 0 | +0 to +0 |
| No 2020 in training | Tier 2 | 6 | 300 | 121 | 214 | +93 | 6 | 0 | 6 | +72 to +113 |
| No 2020 in training | Tier 3 | 6 | 300 | 77 | 135 | +58 | 6 | 0 | 6 | +37 to +80 |
| No 2020 in training | Tier 4 | 6 | 300 | 91 | 131 | +40 | 5 | 1 | 6 | +19 to +61 |

## By release

| Release | Model | 2020 in training | Order per tier (1–4) | Chosen, per tier | r2, per tier | Model, per tier | Chosen − r2 |
|---|---|---|---|---|---|---|---|
| 2022-03 | 2022-03_r1 | yes | rule, model, model, model | 44, 27, 24, 17 | 44, 9, 9, 7 | 38, 27, 24, 17 | +43 |
| 2022-06 | 2022-06_r1 | yes | rule, model, model, model | 38, 18, 13, 11 | 38, 8, 8, 5 | 34, 18, 13, 11 | +21 |
| 2022-09 | 2022-09_r1 | yes | rule, model, model, model | 40, 26, 13, 11 | 40, 15, 10, 8 | 39, 26, 13, 11 | +17 |
| 2022-12 | 2022-12_r1 | yes | rule, model, model, model | 38, 17, 21, 7 | 38, 13, 13, 17 | 33, 17, 21, 7 | +2 |
| 2023-03 | 2023-03_r1 | yes | rule, model, model, model | 43, 20, 16, 19 | 43, 18, 6, 10 | 41, 20, 16, 19 | +21 |
| 2023-06 | 2023-06_r1 | yes | rule, model, model, model | 46, 28, 19, 12 | 46, 21, 15, 10 | 36, 28, 19, 12 | +13 |
| 2023-09 | 2023-09_r1 | yes | rule, model, model, model | 46, 32, 22, 17 | 46, 27, 12, 18 | 37, 32, 22, 17 | +14 |
| 2023-12 | 2023-12_r1 | yes | rule, model, model, model | 42, 23, 17, 19 | 42, 14, 14, 15 | 31, 23, 17, 19 | +16 |
| 2024-03 | 2024-03_r1 | no | rule, model, model, model | 42, 35, 22, 15 | 42, 18, 11, 14 | 40, 35, 22, 15 | +29 |
| 2024-06 | 2024-06_r1 | no | rule, model, model, model | 46, 32, 21, 20 | 46, 25, 14, 12 | 37, 32, 21, 20 | +22 |
| 2024-09 | 2024-09_r1 | no | rule, model, model, model | 41, 37, 26, 22 | 41, 24, 13, 18 | 38, 37, 26, 22 | +30 |
| 2024-12 | 2024-12_r1 | no | rule, model, model, model | 40, 35, 19, 16 | 40, 15, 11, 17 | 45, 35, 19, 16 | +27 |
| 2025-03 | 2025-03_r1 | no | rule, model, model, model | 42, 36, 25, 27 | 42, 20, 14, 12 | 44, 36, 25, 27 | +42 |
| 2025-06 | 2025-06_r1 | no | rule, model, model, model | 35, 39, 22, 31 | 35, 19, 14, 18 | 46, 39, 22, 31 | +41 |

The interval resamples, within each release and tier, the loans in one queue but not the other (2,000 draws, seed 0).
