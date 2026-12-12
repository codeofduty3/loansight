# Model and the payment-trouble list

**Owner:** Dany · **Written in issues:** R1–R5 · **Status:** design changed on Dec 11, 2026: one list ordered by tier, with the rule or a model ordering each tier, and no hidden-risk list (Section 1). The rules, tiers and r2 order are built (Section 6.1); the model, the order check and the review queue are **planned** (Sections 6.2–8). The serving contract describes the one list: [`data.md`](data.md#serving-file), [`docs/api/openapi.yaml`](api/openapi.yaml) and `schemas.py` (`SCHEMA_VERSION` 2). Update it as built. "README" and "Finding" references point to the [proposal at the `proposal-submission` tag](https://github.com/codeofduty3/loansight/tree/proposal-submission).

This version replaces the earlier draft, which had one watchlist, a training window that kept growing, a replay starting in December 2020, and eight open questions. Notebooks 07–09 settled those points; Section 10 records each decision.

## 1. What this spec covers

LoanSight takes in each new Fannie Mae release and flags active loans that are likely to default in the next 12 months. Each release produces **one list**, the payment-trouble list, and a short review queue in each of its tiers:

| Step | What it does | Section |
|---|---|---|
| **Which loans** | Every loan with payment trouble (rule R9): late now, late in the last 12 months, or in forbearance now or in the last 6 months | 6.1 |
| **Tiers** | Each loan gets a severity tier, 1 (60+ days late) to 4 (current, late in the last 12 months). The list is always in tier order | 6.1 |
| **Order inside a tier** | Either the rule order (r2) or a model's probability of default (`L_trouble_v2`), chosen for each tier at each release by the order check | 6.2, 7 |
| **Review queue** | The 50 highest-ranked loans with no review yet, in each tier | 6.3 |

Loans with a clean payment record are not listed.

| Proposal | As built | Why |
|---|---|---|
| Two lists: payment-trouble loans by rules and tiers; clean-record loans by a model (hidden-risk list, top 0.5%, a review queue of 50) | One list, payment-trouble loans by tier; a model trained on payment-trouble loans can order any tier; a review queue of 50 per tier. No hidden-risk list (decided 2026-12-11) | On clean-record loans the model's top 0.5% defaulted at 0.78–3.57% and beat risk points in only 9 of 14 releases (issue #22 dry run, 20% sample, 2026-12-10), so at least 96 in 100 loans an analyst reviewed there would not default. Inside the tiers a model trained on payment-trouble loans beat the best rule order in tiers 2, 3 and 4 at a queue of 50 (Section 6.2) |
| Design check (rule 0): keep the two lists if the model beats risk points on clean loans and the tiers beat the model at the top of the payment-trouble list | Rule 0 dropped; replaced by the order check each release (rule 2) and the confirmation on loans outside the sample (rule 0) | The design it tested is gone |

## 2. The prediction (dependent variable)

> At each release, for each eligible loan: does it **default in the next 12 months**?

| Term | Definition |
|---|---|
| **Release and data-as-of month _t_** | Fannie Mae publishes quarterly. Each release has monthly records up to some month _t_ (the 2026 Q3 release runs through June 2026). In training and replay, the quarter-end month (March, June, September, December) stands in for a past release. |
| **Eligible loan** | Has a record in month _t_, has not exited (field 44 blank in _t_), and is **not in default** in _t_. |
| **Default** | 90+ days delinquent (field 40 ≥ 3) in a month **not** in forbearance (field 102 ≠ `F`), **or** a default zero-balance code (field 44 ∈ 02, 03, 09, 15). Same definition as notebook 03. |
| **Target `y`** (`default_next_12m`) | 1 if a default occurs in months _t_+1 to _t_+12, else 0. A loan that prepays inside the window without defaulting is 0. |
| **Horizon** | 12 months. A release's outcome is fully known only 12 months after _t_, which decides which releases can be used for training (Section 7). |

**Loans that defaulted earlier and cured** are eligible again once they are out of default.

**Why prepayment is not a problem here.** Over a 12-month window that starts from a known active state, "prepaid without defaulting" is a clean 0, so only one population is needed.

## 3. Data timing rules

1. **Point-in-time inputs.** Every input for month _t_ uses only months ≤ _t_. Notebook 09 checks this: it rebuilds the March 2024 features with every later month blanked and confirms they are identical.
2. **Outcome fields are never inputs.** Fields filled only at or after default or exit are used for the target only (Section 4.4).
3. **External data by publication date.** HMDA is used only for the fairness check, never as a model input. It uses the latest year **published** by month _t_: two years back for January–June, one year back for July–December.
4. **Release delay.** Data is always some months old by the time analysts see it, so every flag shows its data-as-of month.

## 4. Inputs (independent variables)

The model is **`L_trouble_v2`** (issue #22, round 2): the notebook 08–09 model **L** without `units` (Section 4.7), trained only on payment-trouble loans, with six changes (Section 4.2.1). Field numbers refer to the Fannie Mae file layout; the gold column names are in [`common/loansight_common/schemas.py`](../common/loansight_common/schemas.py).

### 4.1 Origination (fixed per loan)

| Model input | Gold column | Source and transform |
|---|---|---|
| `min_score` | `credit_score` | Lower of borrower (24) and co-borrower (25) credit score |
| `has_cob` | `has_co_borrower` | 1 if field 25 is filled |
| `n_borrowers` | `num_borrowers` | 22 |
| `dti` | `dti` | 23 |
| `ltv` | `orig_ltv` | 20 |
| `cltv` | `orig_cltv` | 21 |
| `orig_rate` | `orig_interest_rate` | 8 |
| `log_upb` | `orig_upb` | ln(field 10) |
| `term` | `orig_loan_term` | 13 |
| `mi_pct` | `mi_pct` | 34, blank → 0 |
| `high_balance` | `high_balance` | 1 if field 87 = `Y` |

**Categoricals** (one-hot, using only the levels seen in training; an unseen code becomes all zeros): `purpose` (27), `occ` (30), `ptype` (28), `channel` (4), `fthb` (26), `special` (79, special eligibility program), `state` (31). Gold columns: `loan_purpose`, `occupancy_status`, `property_type`, `channel`, `first_time_homebuyer`, `special_eligibility`, `property_state`.

### 4.2 Behavior as of month _t_ (from months _t_ − 36 to _t_)

| Model input | Gold column | Definition |
|---|---|---|
| `dq1`, `dq2` | `months_delinquent_now` | 1 if field 40 = 1 (30 days late) / = 2 (60 days late) in _t_ |
| `late_6m`, `late_12m` | `late_months_6m`, `late_months_12m` | Number of months with field 40 ≥ 1 in the last 6 / 12 months |
| `ever_late` | `ever_late_3y` | Any month with field 40 ≥ 1 in the last 36 months |
| `months_since_late` | `months_since_last_late` | Months since the last late month, capped at 36 |
| `forb_now` | `in_forbearance_now` | Field 102 = `F` in _t_ |
| `forb_6m` | `forbearance_6m` | Forbearance in the last 6 months |
| `ever_forb` | `ever_forbearance_3y` | Forbearance in the last 36 months |
| `months_since_forb` | `months_since_forbearance` | Months since the last forbearance month, capped at 36 |
| `modified` | `modified` | Field 42 = `Y` in _t_ |
| `age` | `loan_age` | 16 |
| `rate_change` | `rate_change` | Current rate (9) − original rate (8) |

Payment history comes from the monthly field 40 values, not field 41 (the coded 24-month string), which is used only as a cross-check.

#### 4.2.1 The six `L_trouble_v2` changes

As tested in issue #22, round 2 ([`within_tier_v2_r2.py`](../risk/analysis/queue_v2_r2/within_tier_v2_r2.py), the #22 script with the r2 baseline):

| Change | Inputs | Gold column |
|---|---|---|
| 1. Bands in place of straight-line counts | Late months in the last 12 (0, 1, 2, 3, 4+) and last 6 (0, 1, 2, 3+); months since the last late payment (0, 1–3, 4–6, 7–12, 13–35, none in 36), one-hot. They replace `late_6m`, `late_12m` and `months_since_late` | Existing columns |
| 2. The tier | Tier 1–4, one-hot; `t1_forb` (tier 1 × in forbearance now) and `t1_score` (tier 1 × (credit score − 700) / 100), so those two can weigh differently in tier 1 | `loan_flags.tier`, existing columns |
| 3. More from field 40 | Consecutive months late now; worst delinquency in the last 12 months (capped at 6); cures in the last 36 months (a current month right after a late one) | **New:** three `loan_snapshots` columns |
| 4. Forbearance months | Months in forbearance (field 102 = `F`) in the last 12 | **New** `loan_snapshots` column |
| 5. LTV today | Original LTV times the scheduled balance share of a fixed-rate loan at its age (fields 20, 8, 13, 16); no house prices | Computed from existing columns |
| 6. Servicer | Servicer in the release month (field 6), one-hot, only servicers seen in training | **New** `loan_snapshots` column |

The five new columns are in `gold.loan_snapshots` (`consec_late`, `worst_dq_12m`, `cures_36m`, `forb_months_12m`, `servicer`; [`data.md`](data.md#goldloan_snapshots)), point-in-time like the rest of 4.2. [`features.py`](../common/loansight_common/features.py) defines them; the gold job, the serving fixture and this test's SQL give the same values (checked on Dec 11, 2026: 0 differences on 300 loan-releases of the fixture). `servicer` needed field 6 in silver (`servicer_name`), so every quarter's silver is rewritten once before gold is rebuilt with them.

**Preprocessing (scikit-learn pipeline):** median imputation → standardization → logistic regression.

### 4.3 Not used: not available in our files

Checked against the 2020 Q1 sample: credit score at issuance and current (fields 69–72: 0% filled); delinquent accrued interest (85: 0%); classic FICO, Vantage and Fannie scores (glossary positions above 114; the files stop at 114); income (not published); high-LTV refinance indicator (103: every row `N`).

### 4.4 Not used: outcome fields (target only)

Zero-balance code (44) and its dates; foreclosure date (52); disposition date (53); last paid installment date (51); foreclosure costs and proceeds (54–62); principal write-off (80); loss amounts (75–78).

### 4.5 Not used: protected characteristics and proxies

Race, ethnicity, sex and age, and area-level proxies for them (HMDA minority share, HMDA race and age distributions). Fair lending law (ECOA and the Fair Housing Act) applies to servicing, modifications and collections, not just approval. These are used **only in the fairness check** (Section 8).

### 4.6 Not used now: economic features (stretch goal)

Estimated current LTV and change in local unemployment failed their decision rule at origination (notebook 05). They are retested only as a stretch goal, under rule 3 in Section 8.

### 4.7 Not used: kept in gold, left out of the model

These stay in `loan_snapshots` and appear in the API's loan detail, but are not model inputs.

- `num_units` (field 29). About 98% of loans have one unit (2019 Q1 and 2020 Q1 samples). In the origination-only model (train 2019 Q1, test 2020 Q1), its mean absolute SHAP value was the lowest of any input that carried signal: 0.011 log-odds, 0.4% of the total. Its sign also flipped between the conditional and unconditional labels.
- `amortization_type` (35) and `prepayment_penalty` (36). Constant in the sample (every loan fixed-rate with no prepayment penalty), so they carry no information.

## 5. Snapshot table

**One row per eligible loan per release** (`gold.loan_snapshots`), with its target in `gold.loan_outcomes`.

**Data loaded:** every loan Fannie Mae acquired from 2019 Q1 onward, with each new acquisition quarter added as it is published, and their monthly history through the latest release (June 2026 today). The prototype figures below were measured on a 20% sample of the 2019 Q1 – 2024 Q4 quarters (2,930,847 loans); the confirmation (Section 8, rule 0) is run on the loans outside that sample.

**2024 test (notebook 09):** 8,964,520 loan-releases, 66,327 defaults, a 0.74% base rate. Loans with clean payment records are 96.3% of loan-releases and hold 31.2% of defaults, at a 0.24% base rate.

**2019–2021 releases (2019–2021 vintages only)** show how much the mix of defaults shifts between periods:

| Release | Eligible loans | Defaults in next 12 months | Rate | Defaults from loans current at the release |
|---|---|---|---|---|
| 2019-03 | 68,071 | 253 | 0.37% | 84% |
| 2019-06 | 147,754 | 579 | 0.39% | 79% |
| 2019-09 | 274,694 | 1,841 | 0.67% | 86% |
| 2019-12 | 401,285 | 3,580 | 0.89% | 89% |
| 2020-03 | 519,266 | 5,549 | 1.07% | 91% |
| 2020-06 | 729,340 | 7,198 | 0.99% | 24% |
| 2020-09 | 952,457 | 7,237 | 0.76% | 24% |
| 2020-12 | 1,185,821 | 8,300 | 0.70% | 22% |
| 2021-03 | 1,385,446 | 8,497 | 0.61% | 25% |
| 2021-06 | 1,583,812 | 8,610 | 0.54% | 29% |
| 2021-09 | 1,712,899 | 8,385 | 0.49% | 35% |
| 2021-12 | 1,842,431 | 7,519 | 0.41% | 45% |

"Current" means zero payments behind (field 40 = 0) at the release. Releases from 2019 to March 2020 have defaults driven by the pandemic shock, from loans that were current. That is why a model trained on them failed on 2021 (README Finding 2), and why training uses a rolling window of recent releases (Section 7).

## 6. The list

### 6.1 Payment-trouble list

A loan has payment trouble (**rule R9**) if it is 30+ days late now, was late in any of the last 12 months, or is in forbearance now or was in the last 6 months. Each loan gets the first tier it meets:

| Tier | Condition | Share of the list | Default in next 12 months (2024 test) |
|---|---|---|---|
| 1 | 60+ days late now | 8% | 66% |
| 2 | 30 days late now | 22% | 21% |
| 3 | In forbearance now or in the last 6 months | 2% | 14% |
| 4 | Current now, late in the last 12 months | 68% | 6% |

**Order within a tier.** Each tier has its own sort key, from columns already in `gold.loan_snapshots`. The rules, tiers, `tier_reason` text and this order are DuckDB SQL in [`risk/loansight_risk/rules.py`](../risk/loansight_risk/rules.py) (`loan_flags`, `trouble_ranks`; `RULES_VERSION` `r2-2026-12-11`), which the fixture build also uses. Ties after the last key break by `loan_id`, so the order is fixed:

| Tier | Sorted by, in order |
|---|---|
| 1 | Most months behind now (`months_delinquent_now`), then lowest `credit_score` |
| 2 | In forbearance now first (`in_forbearance_now`), then most late months in the last 12 (`late_months_12m`), then lowest `credit_score` |
| 3 | Most recent late payment (`months_since_last_late`), then lowest `credit_score` |
| 4 | Most late months in the last 12, then most recent late payment, then lowest `credit_score` |

The SQL also sorts tiers 1 and 2 by most recent late payment before credit score, but there it changes nothing: a loan late now was last late this month, so `months_since_last_late` is 0 for every loan in those tiers.

| Proposal | As built | Why |
|---|---|---|
| Every tier sorted by most recent late payment, then lowest credit score | r1 (Dec 10): tier 2 puts loans in forbearance first; tier 4 sorts by late months in the last 12 first | Both splits hold in every year from 2021 to 2025. The top 10% of tier 4 then holds 32% more defaults, and the top 10% of tier 2 holds 20% more (Section 6.1.1) |
| | r2 (Dec 11): tier 1 sorts by months behind first; tier 2 sorts by late months in the last 12 after forbearance | In r1, most recent late payment was a constant in tiers 1 and 2, so they were sorted by credit score alone. r2 passed a rule fixed before the run: the top 10% of tier 1 holds 19% more defaults and of tier 2 8% more (Section 6.1.2) |

#### 6.1.1 Evidence for the tiers and their order

**Data:** the 18 quarter-end releases from March 2021 to June 2025, which are every release with a complete 12-month outcome in data through June 2026. Same 20% loan sample and definitions as notebook 09: 36,726,685 loan-releases and 226,514 defaults. Source: [`risk/analysis/tier_order.py`](../risk/analysis/tier_order.py), run on 2026-12-10; full output in [`tier_order_results.txt`](../risk/analysis/tier_order_results.txt). Its 2024 figures match the tier table above.

**What separates risk inside a tier** (default rate in the next 12 months, %):

| Group | 2021 | 2022 | 2023 | 2024 | 2025 | All 18 releases (95% interval) |
|---|---|---|---|---|---|---|
| Tier 2, in forbearance now | 23.4 | 31.6 | 41.1 | 43.3 | 43.7 | 33.1 (32.2–33.9) |
| Tier 2, not in forbearance | 9.6 | 15.0 | 20.2 | 20.8 | 22.9 | 18.8 (18.6–18.9) |
| Tier 4, 1 late month in the last 12 | 0.8 | 1.1 | 1.8 | 2.3 | 2.5 | 1.6 (1.6–1.7) |
| Tier 4, 2 late months | 1.8 | 2.8 | 4.5 | 5.2 | 5.6 | 4.1 (3.9–4.2) |
| Tier 4, 3 late months | 2.4 | 4.5 | 6.6 | 8.1 | 8.6 | 6.2 (6.1–6.4) |
| Tier 4, 4+ late months | 3.7 | 6.9 | 12.8 | 15.1 | 15.7 | 11.7 (11.6–11.9) |

Forbearance does not sort tier 1: loans in forbearance defaulted less often than the rest of tier 1 in 2021–2022 and more often in 2024–2025.

**Defaults caught near the top of each tier**, the proposal's order against the one built, each release ranked on its own and summed over the 18 releases. Running `rules.py` itself on the same snapshots gives the same tiers for every loan-release and the same counts for the built order:

| Where | Proposal's order | Built order | Change | Change by year, 2021 → 2025 |
|---|---|---|---|---|
| Tier 2, top 10% | 5,587 | 6,700 | +20% | +24%, +27%, +19%, +18%, +15% |
| Tier 2, top 25% | 13,628 | 14,817 | +9% | +24%, +12%, +7%, +7%, +5% |
| Tier 4, top 10% | 9,196 | 12,096 | +32% | +19%, +17%, +33%, +36%, +37% |
| Tier 4, top 25% | 17,853 | 21,658 | +21% | +25%, +15%, +20%, +25%, +20% |
| Whole list, top 10% | 69,498 | 70,507 | +1.5% | |
| Whole list, top 50% | 140,166 | 143,706 | +2.5% | |

Tiers 1 and 3 kept their order in r1, so their results did not change. The gain over the whole list is small because the tiers already put the riskiest loans first; the gain is for an analyst working down a tier.

**Payment history R9 leaves out.** Loans with clean payment records can still have older trouble. None of it is risky enough to add to R9 (default rate in the next 12 months, all 18 releases). Since Dec 11 clean-record loans are not listed or scored at all (Section 1); the decisions below were made on Dec 10, when a model still ranked them:

| Clean-record loans with | Loan-releases | Default rate | Decision |
|---|---|---|---|
| A repayment or trial plan now (field 102 = `R` or `T`) | 195 | 14.9% (10.6–20.5) | Not added: 29 defaults out of 226,514, and it needs a new `gold.loan_snapshots` column |
| Modification (field 42 = `Y`) | 33,545 | 2.1% | Left to the model, which uses `modified` |
| A repayment or trial plan 12–36 months ago | 41,105 | 2.3% | Left to the model |
| Forbearance 6–11 months ago | 15,778 | 0.9% | Left to the model; keeps R9's 6-month forbearance window |
| Forbearance 12–36 months ago | 236,988 | 1.4% | Left to the model |
| Late 12–17 months ago | 342,708 | 1.1% | Left to the model |
| None of the above in 3 years | 34,295,517 | 0.18% | 85% of the defaults R9 misses come from these loans |

Sorting loans on a repayment or trial plan first would change the top 10% of any tier by at most about 120 defaults, and lowers tier 1's (`new + plan now first` in the results file), so it is not used either.

#### 6.1.2 r2: months behind in tier 1, late months in tier 2

**Why.** In r1, tiers 1 and 2 were sorted by credit score alone after their first key, because most recent late payment is 0 for every loan late now. Tier 2 ignored late months in the last 12, and tier 1 ignored how far behind a loan is. Both split the default rate more widely than credit score does.

**Data and source:** the same 18 releases, sample and definitions as 6.1.1. Source: [`risk/analysis/tier_order_r2.py`](../risk/analysis/tier_order_r2.py), run on 2026-12-11; full output in [`tier_order_r2_results.txt`](../risk/analysis/tier_order_r2_results.txt). Its r1 counts match 6.1.1's built order.

**What separates risk in tiers 1 and 2** (default rate in the next 12 months, %):

| Group | 2021 | 2022 | 2023 | 2024 | 2025 | All 18 releases (95% interval) |
|---|---|---|---|---|---|---|
| Tier 1, 60 days late, not in forbearance | 47.3 | 56.4 | 62.0 | 61.1 | 62.9 | 60.1 (59.7–60.6) |
| Tier 1, 60 days late, in forbearance | 29.6 | 39.2 | 52.8 | 59.6 | 61.7 | 44.6 (43.7–45.5) |
| Tier 1, 90–150 days late, in forbearance | 35.4 | 47.5 | 62.4 | 72.8 | 72.8 | 52.6 (52.0–53.2) |
| Tier 1, 180+ days late, in forbearance | 49.3 | 53.0 | 65.4 | 85.0 | 88.0 | 55.6 (55.2–56.1) |
| Tier 1, credit score under 660 | 51.8 | 54.5 | 64.3 | 65.5 | 69.1 | 60.0 (59.3–60.7) |
| Tier 1, credit score 760+ | 38.4 | 44.0 | 55.7 | 62.2 | 65.0 | 48.1 (47.4–48.8) |
| Tier 2, 1 late month in the last 12 (this month) | 7.9 | 10.7 | 14.0 | 14.0 | 15.1 | 12.2 (12.0–12.5) |
| Tier 2, 2 late months | 11.4 | 14.3 | 17.8 | 17.4 | 18.6 | 16.4 (16.0–16.8) |
| Tier 2, 3–5 late months | 17.4 | 20.5 | 23.4 | 22.9 | 23.6 | 22.4 (22.0–22.7) |
| Tier 2, 6+ late months | 23.7 | 29.9 | 31.2 | 30.1 | 30.8 | 30.1 (29.8–30.5) |
| Tier 2, credit score under 660 | 18.9 | 22.2 | 25.3 | 24.7 | 26.1 | 24.2 (23.7–24.6) |
| Tier 2, credit score 760+ | 6.3 | 8.1 | 13.8 | 14.4 | 17.0 | 11.8 (11.5–12.1) |

Loans 90+ days late are in tier 1 only if they are in forbearance; otherwise they count as defaulted already (Section 2).

**Rule, fixed before the first run.** Each tier had two to three candidate keys, put in front of r1's tie-breaks: tier 1 by most late months, by most months behind, or not in forbearance first; tier 2 (after forbearance) by most late months, by late months before forbearance, or by late-month band; tier 3 by forbearance now or by most late months; tier 4 by most recent late payment or by late last month. The candidate with the most defaults in a tier's top 10% over the 12 releases from March 2021 to December 2023 replaced r1 for that tier only if it (a) beat r1's top 10% in at least 9 of those 12, (b) did not lower the top 25%, and (c) beat r1's top 10% in at least 5 of the 6 later releases, March 2024 to June 2025.

| Tier | Best candidate on 2021–2023 | Wins, 2021–2023 | Top 25%, 2021–2023 | Wins, 2024–2025 | Result |
|---|---|---|---|---|---|
| 1 | Most months behind first | 9 of 12 | 13,037 vs 12,064 | 6 of 6 | Adopted |
| 2 | Forbearance, then most late months | 9 of 12 | 9,199 vs 7,704 | 6 of 6 | Adopted |
| 3 | Forbearance now first | 5 of 12 | 2,004 vs 1,652 | 4 of 6 | r1 kept |
| 4 | Most recent late payment first | 1 of 12 | 8,196 vs 9,635 | 0 of 6 | r1 kept |

**Defaults caught near the top**, r1 against r2, summed over the 18 releases:

| Where | r1 | r2 | Change | Change by year, 2021 → 2025 |
|---|---|---|---|---|
| Tier 1, top 10% | 7,490 | 8,917 | +19% | +25%, +5%, +3%, +32%, +29% |
| Tier 1, top 25% | 18,416 | 20,668 | +12% | +15%, +1%, +4%, +21%, +19% |
| Tier 2, top 10% | 6,700 | 7,261 | +8% | −4%, +6%, +13%, +8%, +10% |
| Tier 2, top 25% | 14,817 | 17,768 | +20% | +13%, +22%, +20%, +21%, +20% |
| Whole list, top 5% | 40,579 | 41,724 | +2.8% | |
| Whole list, top 10% | 70,507 | 72,425 | +2.7% | |

**Limits.** Months behind helps tier 1 little in 2022–2023 (+3% to +5%), when loans deep in forbearance defaulted no more often than loans 60 days late; its gain comes from 2021 and 2024–2025. r2 was chosen on the same 20% sample as the within-tier model `L_trouble_v2` (issue #22), so the two are compared on loans outside the sample before either is adopted for the list.

**Reported, not adopted.** Tier 4 loans with 4+ late months that were late last month default at 20.0% (19.6–20.5), as often as tier 2 and more than tier 3's 8.4%. Moving them up between tiers 2 and 3 adds 494 defaults to the whole list's top 25% (113,840 against 113,346) and none to its top 10%. It changes the tiers, `tier_reason` and the API's tier values, so it needs its own issue.

### 6.2 Order inside a tier: the rule or the model (planned)

Each tier is ordered either by the r2 rule order (6.1) or by the model's probability of default, highest first (ties by `loan_id`). Any tier can use either. At each release the **order check** picks one per tier (Section 7.2, step 5; Section 8, rule 2), and the list, the API and the app show which one each tier used.

**Evidence: model against the r2 order at a queue of 50 per tier.** Defaults per 100 loans in each tier's first 50 on full data (the sample's first 10), rule / model, with the releases where the model was ahead. Model `L_trouble_v2`, walk-forward retraining, 20% sample, 14 releases from March 2022 to June 2025, run on 2026-12-11. Releases up to December 2023 were scored by models whose training window includes 2020; from March 2024 the windows start in 2021, as every later release's will:

| Tier | Random pick | All 14 releases | 2020 in training (8) | No 2020 in training (6) |
|---|---|---|---|---|
| 1 | 61 | **91** / 67 (2 of 14) | **95** / 55 (0 of 8) | **85** / 83 (2 of 6) |
| 2 | 21 | 35 / **51** (8 of 14) | 34 / **38** (3 of 8) | 37 / **68** (5 of 6) |
| 3 | 11 | 27 / **38** (9 of 14) | 29 / **36** (4 of 8) | 25 / **40** (5 of 6) |
| 4 | 4 | 25 / **40** (9 of 14) | 19 / **23** (4 of 8) | 33 / **63** (5 of 6) |

Source: [`risk/analysis/queue_v2_r2/`](../risk/analysis/queue_v2_r2/README.md); every queue size from 50 to 1,000, the counts behind these rates and their 95% intervals are in [`tier_summary.md`](../risk/analysis/queue_v2_r2/tier_summary.md). Without 2020 in training, the model's gain in tiers 2, 3 and 4 has a 95% interval above zero at every queue size, except tier 3 at 50, where it starts at zero (+9 defaults, +0 to +18); over all 14 releases the rule holds more defaults than the model in tier 1 at every size.

**Limits.** r2 and `L_trouble_v2` were both chosen on this sample and these releases, and the 2020 split was made after the results were seen. The test fixed before that run, a 250-loan queue from tiers 2 and 4 together, failed its consistency bar (the model was ahead in 8 of 14 releases, needing 10), though it caught 342 defaults against 287 (+55, 95% interval +23 to +87). Rule 0 (Section 8) confirms the design on loans outside the sample before it is used.

### 6.3 Review queue (planned)

In each tier, the **50 highest-ranked loans with no review yet**, in the tier's order at that release. An analyst confirms or dismisses each one; a reviewed loan leaves the queue and the next one takes its place. Confirmed loans are tracked on their own page with their tier, rank and probability at the time. A queue of 50 is the size the order check and rule 0 judge.

## 7. How the model is trained (planned)

### 7.1 One fit

1. **Training rows:** every payment-trouble (R9) loan-release in the 8 training releases, with its `y`. No sampling: R9 loans are about 4% of loan-releases.
2. **Fit:** `SimpleImputer(median)` → `StandardScaler` → `LogisticRegression(max_iter=3000)` for each `C` in {0.01, 0.1, 1.0}.
3. **Choose `C`:** the one with the best PR-AUC on the held-out release's loans in tiers 1, 2 and 4, as tested.
4. **Calibrate:** Platt scaling on the model's log-odds, fit on the held-out release's R9 loans. It does not change the order; the app shows the calibrated probability.
5. **Score:** every R9 loan in the release being scored.

| Proposal | As built | Why |
|---|---|---|
| Train on every eligible loan (1-in-8 sample); use only the ranking of clean-record loans | Train on payment-trouble loans only; score them | The model now orders loans inside the tiers. A model trained on every loan with origination inputs (`O_all`) held fewer defaults than the r2 order in the top 10% of every tier (tier 1: 5,846 against 6,210; tier 2: 6,140 against 6,637; tier 4: 6,867 against 11,488; [`within_tier_v2_r2_results.txt`](../risk/analysis/queue_v2_r2/within_tier_v2_r2_results.txt)) |
| Inputs 4.1–4.2 | Plus the six changes in 4.2.1 | Round 2: `L_trouble_v2`'s top 10% held more defaults than `L_trouble`'s (the same model without them) in every tier (tier 2: 8,214 against 6,598) |

### 7.2 Retraining each release (walk-forward)

A release's outcome is complete 12 months after its data-as-of month, so the model for release _R_ can learn only from releases at or before _R_ − 12 months.

At each release _R_:

1. **Held-out release:** the most recent release with a complete outcome (_R_ − 12 months).
2. **Training releases:** the 8 releases (2 years) before the held-out one. Partial outcomes are never used, because defaults appear early while "no default" is confirmed only at the end.
3. **Fit and calibrate** as in 7.1.
4. **Champion and challenger:** the refit replaces the current model only if its top 10% of tiers 1, 2 and 4 on the held-out release holds at least as many defaults as the current model's (Section 8, rule 1), as tested.
5. **Order check:** for each tier, compare the first 50 by the model in use with the first 50 by the rule on the held-out release, and record both counts. The tier uses the model at release _R_ if, summed over the latest 4 order checks (this release's and the 3 before it), the model's first 50 held more defaults than the rule's; otherwise, or on a tie, the rule. Four checks keep a tier from switching on one release's noise (Section 8, rule 2).
6. **Record:** each score with its model version in `loan_scores`; each retrain, its held-out results and each tier's order check in `model_registry`; each tier's order at _R_ (`rule` or `model`) with the list.

| Release _R_ | Held out | Training releases | Outcome status in the app |
|---|---|---|---|
| Mar 2022 (first replay) | Mar 2021 | Mar 2019 – Dec 2020 | Complete |
| Mar 2024 (first without 2020 in training) | Mar 2023 | Mar 2021 – Dec 2022 | Complete |
| Jun 2025 (last complete) | Jun 2024 | Jun 2022 – Mar 2024 | Complete (window ends June 2026) |
| Sep 2025, Dec 2025, Mar 2026 | _R_ − 12 months | the 8 releases before that | So far |
| Jun 2026 (live) | Jun 2025 | Jun 2023 – Mar 2025 | Unknown |

**Why replay starts in March 2022.** Our loans start in 2019, so March 2022 is the first release with eight earlier releases of complete outcomes plus a held-out one. Training windows for releases up to December 2023 include 2020; from March 2024 they do not, and the model did better from then on (Section 6.2).

## 8. Evaluation and decision rules (planned)

Every comparison gives the model and the rule the **same number of loans** from the same tier and reports defaults among them per 100 loans, alongside the tier's own default rate (a random pick).

| Check | Where |
|---|---|
| Out of time, normal period: train 2021–2022, calibrate March 2023, test 2024 | Done (notebook 09) |
| Out of time, unusual training period: train 2019, test 2021 | Done (notebook 08) |
| Order inside a tier, model against the r2 order, at queues of 50 to 1,000, 20% sample, 14 releases | Done (Section 6.2) |
| **Confirmation (rule 0):** the replay March 2022 – June 2025 on loans outside the 20% sample, each tier ordered as the order check would have chosen | Before the live release (issue R4) |
| Order check per tier | Each release |
| Calibration: mean predicted against actual, Brier score, before and after calibration, on R9 loans | Each release |
| Fairness: flag rate of the list and of each queue, and precision of each queue, by state and by HMDA metro band (minority applicant share, and share of applicants 62 or older; thirds of metros); reported, not used as inputs | Each release |

**Decision rules (fixed on 2026-12-11, before the confirmation runs):**

0. **Confirmation on loans outside the sample.** Replay the 14 releases from March 2022 to June 2025 on every loan **not** in the 20% development sample (the sample's loan IDs are known from its files), with walk-forward retraining and the order check as in 7.2. The design is confirmed if the per-tier choice's review queues (the first 50 of each tier, summed over tiers 1–4 and the 14 releases) hold more defaults than the r2 order's, with a 95% bootstrap interval above zero (resampling the loans in one queue but not the other, within each release). The result is reported per tier and for releases with and without 2020 in training. If it fails, every tier uses the rule and the final report says so.
1. A refit replaces the current model only if it does at least as well on the held-out release (7.2, step 4).
2. **Order check:** a tier uses the model only while its first 50 beat the rule's over the latest 4 held-out releases (7.2, step 5). Otherwise the tier uses the rule, and the app says so.
3. **Stretch goals:** XGBoost replaces logistic regression only if better by ≥ 0.005 AUC on every one of three seeds. Economic features are kept only if they improve AUC by ≥ 0.005 on every seed with a bootstrap 95% interval above zero, resampling loans, not rows.

## 9. Pipeline and notebooks

**Pipeline.** Each step above is an Airflow task in the `fannie_release` DAG (README Section 5.3, "Pipeline orchestration"): `build_snapshot` → `update_outcomes` → `dq_gold` → `rules_and_tiers` and `retrain_model` → `champion_check` → `score_trouble_loans` → `order_check` → `build_watchlist` → `fairness_report` → `export_serving`. Each task calls a function in `risk/loansight_risk/`, so the task names can be wired before the functions are finished.

**Shared code.** The target, eligibility, features, R9, tiers and their order, and the model pipeline are in `common/` and `risk/`, used by both the pipeline and the analyses. The pipeline never re-implements them.

| Notebook | Covers |
|---|---|
| 01–03 | Ingestion and sampling, schema and data quality, the default label |
| 04–06 | Context sources, the earlier origination-only model and economic-feature test, EDA |
| 07 | Simple payment rules and loan-detail rules, 2019–2021 |
| 08 | Model vs rules, train 2019 → test 2021 (the unusual-period failure) |
| 09 | Model vs rules, train 2021–2022 → test 2024; loans with clean payment records; risk points; calibration (the earlier two-list design) |
| 10 (planned) | The confirmation (rule 0) and replay, March 2022 – June 2025, and the live June 2026 list |

## 10. Decisions taken (formerly open questions)

| Question | Decision | Basis |
|---|---|---|
| Horizon: 12 or 6 months? | 12 months | Used in every prototype test (notebooks 07–09); 6 months was not tested |
| List size (K)? | Every R9 loan, in tier order; a review queue of the 50 highest-ranked unreviewed loans in each tier | Analysts review a short queue, not tens of thousands of loans; 50 is the size the order check judges (decided 2026-12-11) |
| Hidden-risk list (clean-record loans)? | Dropped | Section 1: at most 3.6% of it defaulted in the #22 dry run (decided 2026-12-11) |
| Which tiers can the model order? | Any tier, chosen per release by the order check | Section 6.2: the rule wins tier 1 today and the model tiers 2–4; the check lets that change (decided 2026-12-11) |
| Cured loans? | Eligible again; their history shows in `ever_late` and `months_since_late` | Section 2 |
| Forbearance as its own flag? | Yes: part of R9, and tier 3 | Finding 1 (R4) and Section 6.1 |
| Order within a tier? | Its own key per tier: tier 1 sorts by months behind first; tier 2 puts loans in forbearance first, then most late months in the last 12; tier 4 sorts by late months in the last 12 first; then most recent late payment and lowest credit score | Section 6.1.1 (decided 2026-12-10) and 6.1.2 (r2, decided 2026-12-11 by a rule fixed before the run) |
| Add repayment and trial plans (field 102 `R`, `T`) or older payment trouble to R9? | No | Section 6.1.1: a plan now is too rare to matter; the older trouble defaults at 0.9–2.3% and the model already uses it |
| Newer vintages? Sample? | Every loan from 2019 Q1 onward, with new acquisition quarters added as published; no sampling | Team decision, December 2026; the 20% sample was a prototype budget choice |
| One model or rules? | Rules choose the loans and tiers; the rule or the model orders each tier | Section 6.2; confirmed by rule 0 on loans outside the sample (decided 2026-12-11) |
| Training window? | Rolling 8 releases, not growing | Finding 2: an unusual period carried into later years |
| Retrain cadence? | Every release | Logistic regression is cheap to refit; the champion check guards against a worse refit |
| Logistic or XGBoost? | Logistic; XGBoost is a stretch goal under rule 3 | Notebook 05; coefficients explain the flags |
| Training-sample hash? | Not needed: the model trains on every payment-trouble loan-release in its 8 releases, with no 1-in-8 sample | Section 7.1; R9 loans are about 4% of loan-releases (decided 2026-12-11) |

**Still open**

1. **Held-out release used four times.** The same held-out release chooses `C`, calibrates, decides the champion check and feeds the order check. Results on it are slightly optimistic; the confirmation (rule 0), on loans outside the sample, is the honest measure.
2. **Review queue across releases.** Whether a loan dismissed in one release comes back to the queue if it moves up a tier or stays on the list a year later.

## 11. Minimum version (if time is short)

The rules engine, tiers and r2 order for every release, with a review queue of 50 per tier, and the live June 2026 release. Then the model and the order check, with rule 0's confirmation. XGBoost and economic features come after.
