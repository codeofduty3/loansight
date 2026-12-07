[LoanSight proposal](../../README.md) › [Contents](README.md) › 5.4 Data processing and transformation

# 5.4 Data processing and transformation

**Batch, not stream.** Fannie Mae publishes quarterly and HMDA annually. Each release re-delivers every acquisition quarter with its full history, plus one new acquisition quarter. The pipeline downloads them all but writes only what is new: the new loan-months in `fannie_performance` and the new loans in `fannie_origination`, so silver grows by about three months of data per release.

**Fannie Mae corrections.** Each release re-sends every past month, so for each acquisition quarter the pipeline compares the past months against silver in two ways: the row count per month (catches loans added or dropped) and a fingerprint per month, a combined hash of every row (catches changed values with the same row count, such as a revised delinquency status or forbearance flags filled in for earlier months). It also checks that the new months are exactly the next quarter, with no gaps, and that every loan active in the last loaded month either continues or exits with a zero-balance code. Small corrections rewrite that quarter in silver and are listed in the manifest; a missing quarter, vanished loans, or more than 1% of past rows changed stops the run for a person to look, because that is more likely a bad file than a correction.

**What a correction changes downstream.** Gold snapshots, flags, scores and lists stay as they were built: each records what the pipeline knew at that release, which is what the replay should show, and they are kept in gold so a past list can always be shown exactly as it was. Outcomes are recalculated from the corrected silver, so the What happened column uses the corrected history. The one exception is the first backfill, which builds every past release from the data as delivered today (Pipeline orchestration, Backfill).

**Data engineering challenges.** The values in the files are clean (Section 5.8); the structure is not. The pipeline has to:

- **Handle layout changes:** files have no header row, and the layout has changed between releases (114 fields in the files, 118 positions in the current glossary). The pipeline keeps a list of known layouts in the repository (`layouts.yaml`): for each version, the field count, the glossary date it comes from, and the mapping from field positions to column names. Today it has one entry, 114 fields from the November 2026 glossary; no code hard-codes 114. Each file's field count picks its layout, and a count with no match stops the load until a person adds the new layout. The Fannie Mae API does not report the layout (it only returns download links), so a weekly `watch_glossary` task downloads Fannie Mae's Glossary and File Layout document and warns the team when its checksum changes, so a new layout can be mapped before the files change. A layout that reorders fields but keeps the same count would pass the field-count check; the value-range checks catch it (for example, credit scores outside 300–850).
- **Type the fields:** blanks that mean "not applicable" in some fields and "unknown" in others, `MMYYYY` dates, and MSA `00000` for non-metro loans. Category fields keep Fannie Mae's codes; the app shows their text from `code_labels`.
- **Turn monthly rows into release snapshots:** hundreds of millions of loan-month rows become one row per active loan per release, with payment-history features as of that release and a 12-month forward label.
- **Keep every feature point-in-time:** no feature may use a month after the release. The prototype checks this by blanking all later months and confirming the features are identical (Section 5.8); `dq_gold` repeats the check on a sample of loans every release.
- **Handle forbearance:** delinquency during an approved forbearance is not a default, and the forbearance field's coverage changes over time (it is blank throughout 2019).
- **Match metros to HMDA by year:** HMDA is never joined to a loan, only summarized by metro and year for the fairness report. Metro definitions change between years, so the match uses each year's metro list, with the state as a fallback.

**Formats and storage**

| Layer | Format | Key tables |
|---|---|---|
| **Bronze** (S3) | Original zip and CSV, as downloaded; Fannie Mae zips kept only for the latest release (lifecycle rule, about 100 days) | `bronze/fannie_mae/zip/{release}/{yyyyQq}.zip`, `bronze/hmda/{year}.csv` |
| **Silver** (S3 Parquet, partitioned by acquisition year and quarter, sorted by loan ID) | Typed and cleaned, all loans, category fields kept as Fannie Mae's codes; one copy that grows by appending each release's new rows | `fannie_origination` (1 row per loan), `fannie_performance` (1 row per loan-month), `hmda_clean` |
| **Gold** (S3 Parquet, partitioned by release, sorted by loan ID; every column below, in Gold table design) | Analysis-ready; one snapshot per quarter-end, built once and not changed afterwards (outcomes are kept in their own table because they become known later) | `loan_snapshots` (1 row per active loan per release: features as of that release), `loan_outcomes` (1 row per loan per release: whether it defaulted in the next 12 months, marked `so_far` until the window closes and `complete` after), `loan_flags` (payment-trouble flag and tier per loan per release), `loan_scores` (model probability per loan per release, with model version), `watchlist` (both lists and the review queue; analysts' review decisions are stored by the API in SQLite, not here), `list_movement` (how payment-trouble loans moved since the previous release), `model_registry` (one row per retrain: training releases, calibration result, whether it replaced the current model), `hmda_context` (metro × year), `fairness_report` (per release) |

Every release has a manifest (`manifests/{release}.json`) recording, for each quarter, its file name, size, checksum, row count and check results, plus the months changed by corrections and the model version.

**Retention.** Silver and gold both grow each release: silver by the new loan-months, gold by one new partition per table (about 11 million `loan_snapshots` rows per release with every loan). Gold holds the history the app shows. The latest bronze zips are enough to re-run the latest processing if something breaks; older zips and raw Parquet copies would only be near-duplicates of silver.

**Embedding generation.** Only the guidance text is embedded; loan data is queried with SQL, never embedded. The `rag_refresh` task hashes the Selling Guide, Servicing Guide and glossary, splits changed sections into passages of about 220 words with 40 words of overlap, and embeds them with `BAAI/bge-small-en-v1.5` (fastembed, on CPU) in a batch job. Unchanged passages reuse their stored embeddings, keyed by content hash. The output is `chunks.parquet` and `embeddings.npy` under `rag/{corpus_version}/` in S3, and `rag/current.json` points to the latest version. Questions are embedded with the same model at query time. Retrieval is covered in [Section 5.5](05-5-llm-integration.md#55-llm-integration-strategy).

## Gold table design

**Shared rules for every gold table**

- **Grain.** Loan tables have one row per `loan_id` × `release_month`. `release_month` is the last month of data in a release, always a quarter-end (stored as the first day of that month, shown as `YYYY-MM`). Every loan table is partitioned by `release_month` (`gold/{table}/release=YYYY-MM/`).
- **Point in time.** A row for release month *t* uses only data from months up to *t* (see the point-in-time rule below). Only `loan_outcomes` looks past *t*.
- **Written once.** Each release's partition is written once and not changed, except `loan_outcomes`, which is updated as 12-month windows close or Fannie Mae corrects past months.
- **Sorted by loan ID.** Inside each partition, rows are sorted by `loan_id` (silver `fannie_performance` by `loan_id`, then month). Parquet keeps the smallest and largest value of each chunk of rows, so a lookup of one loan reads only the chunk that can hold it instead of the whole partition. This is what makes Find a loan fast for loans that are not on a list.
- **Codes, not labels.** Categorical columns keep Fannie Mae's codes (for example `loan_purpose = 'C'`). The model uses the codes; the app shows text from the `code_labels` table in the serving file. One shared module under `code/` holds the label and feature logic, so the pipeline and the notebooks cannot drift apart.
- **No people data.** Fannie Mae publishes no names or addresses. HMDA data stays in `hmda_context` and `fairness_report` and is never joined to a loan row.

| Table | One row per | Written by (task) | Owner |
|---|---|---|---|
| `loan_snapshots` | active loan not in default × release | `build_snapshot` | Julio |
| `loan_outcomes` | `loan_snapshots` row | `update_outcomes` | Julio |
| `loan_flags` | `loan_snapshots` row | `rules_and_tiers` | Julio |
| `loan_scores` | loan with a clean payment record × release | `score_clean_loans` | Kahan |
| `watchlist` | loan on either list × release | `build_watchlist` | Kahan |
| `list_movement` | release × tier at previous release × status now | `build_watchlist` | Kahan |
| `model_registry` | retrain | `retrain_model`, `champion_check` | Kahan |
| `hmda_context` | metro × HMDA year | `hmda_annual` | Julio |
| `fairness_report` | release × list × group | `fairness_report` | Kahan |

**`loan_snapshots`**: every loan that is active (no zero-balance code) and not in default at month *t*, described as of *t*. Field numbers and model input names are in the [behavioral model spec](../behavioral_model_spec.md), Section 4.

| Group | Column | Type | Meaning |
|---|---|---|---|
| Keys | `loan_id` | string | Fannie Mae loan identifier |
| | `release_month` | date | Release the row belongs to (partition) |
| | `acquisition_quarter` | string | Quarter Fannie Mae acquired the loan, for example `2019Q1` |
| | `property_state` | string | Two-letter state code |
| | `msa` | string | Metropolitan statistical area code (`00000` if none) |
| Origination (same at every release) | `credit_score` | int | Lower of borrower and co-borrower credit score |
| | `has_co_borrower` | bool | Co-borrower credit score is filled |
| | `num_borrowers` | int | Number of borrowers |
| | `orig_ltv` | int | Loan-to-value at origination, % |
| | `orig_cltv` | int | Combined loan-to-value at origination, % |
| | `dti` | int | Debt-to-income at origination, % |
| | `orig_interest_rate` | decimal | Interest rate at origination, % |
| | `orig_upb` | decimal | Loan amount at origination, $ |
| | `orig_loan_term` | int | Term in months |
| | `loan_purpose` | code | Purchase, cash-out refinance, other refinance |
| | `occupancy_status` | code | Principal residence, second home, investor |
| | `property_type` | code | Single-family, condo, co-op, manufactured, PUD |
| | `num_units` | int | Units in the property (1–4) |
| | `first_time_homebuyer` | code | Y or N |
| | `channel` | code | Retail, broker, correspondent |
| | `special_eligibility` | code | Special eligibility program (for example HomeReady) |
| | `mi_pct` | decimal | Mortgage insurance coverage, %; blank stored as 0 |
| | `high_balance` | bool | High-balance loan indicator |
| Payment behavior (months up to *t*) | `months_delinquent_now` | int | Payments behind in month *t* (0 = current) |
| | `late_months_6m` | int | Months 30+ days late in the last 6 months |
| | `late_months_12m` | int | Months 30+ days late in the last 12 months |
| | `ever_late_3y` | bool | Any month 30+ days late in the last 36 months |
| | `months_since_last_late` | int | Months since the last late month, capped at 36 |
| Assistance and changes | `in_forbearance_now` | bool | In forbearance in month *t* |
| | `forbearance_6m` | bool | In forbearance in any of the last 6 months |
| | `ever_forbearance_3y` | bool | In forbearance in any of the last 36 months |
| | `months_since_forbearance` | int | Months since the last forbearance month, capped at 36 |
| | `modified` | bool | Loan has been modified |
| Status at *t* | `loan_age` | int | Months since the first payment |
| | `current_interest_rate` | decimal | Interest rate in month *t*, % |
| | `rate_change` | decimal | Current minus original rate, percentage points |
| | `current_upb` | decimal | Unpaid balance in month *t*, $ (shown in the app and summed in `portfolio_summary`; not a model input) |

**`loan_outcomes`**: what happened in the 12 months after each snapshot. This is the label, kept apart from the snapshot because it becomes known later.

| Column | Type | Meaning |
|---|---|---|
| `loan_id`, `release_month` | string, date | Same keys as the snapshot row |
| `default_next_12m` | bool | Defaulted in months *t*+1 to *t*+12 (definition below). While the window is open, true only if it has already defaulted |
| `default_month` | date | First month of default in the window; null if none |
| `outcome` | string | `defaulted`, `prepaid` (zero-balance code 01), `other_exit` (any other zero-balance code that is not a default), or `active` |
| `outcome_month` | date | Month of default or exit; null if `active` |
| `months_observed` | int | Months of the window with data so far (0–12) |
| `outcome_status` | string | `so_far` while `months_observed` < 12, `complete` after |
| `updated_release` | date | Release whose data last changed this row |

**`loan_flags`**: the payment-trouble rules for every snapshot row (rules R1 to R4 and R9 from [notebook 07](../../notebooks/07_rules_baseline.ipynb)).

| Column | Type | Meaning |
|---|---|---|
| `loan_id`, `release_month` | string, date | Keys |
| `r1_30dpd` | bool | 30+ days late now |
| `r2_60dpd` | bool | 60+ days late now |
| `r3_late_12m` | bool | 30+ days late in any of the last 12 months, including now |
| `r4_forbearance_6m` | bool | In forbearance now or in any of the last 6 months |
| `payment_trouble` | bool | R9 = R1 or R3 or R4. True puts the loan on the payment-trouble list; false makes it a loan with a clean payment record, which the model scores |
| `tier` | int | 1–4 (table below); null when `payment_trouble` is false |
| `tier_reason` | string | Plain words for the app, for example "30 days late now; late 3 of the last 12 months" |
| `rules_version` | string | Version of the rule definitions |

**`loan_scores`**: the hidden-risk score for every loan with a clean payment record (`payment_trouble` = false).

| Column | Type | Meaning |
|---|---|---|
| `loan_id`, `release_month` | string, date | Keys |
| `model_version` | string | Model that scored the row (matches `model_registry`) |
| `scorer` | string | `model`, or `risk_points` when the model lost the champion check and the fallback ranks the list |
| `pd_raw` | decimal | Model probability before calibration |
| `pd_calibrated` | decimal | Probability of default in the next 12 months after calibration |
| `risk_points` | int | 0–3: one point each for credit score under 660, DTI over 45%, LTV over 95% |
| `rank_in_clean` | int | Rank among this release's loans with clean payment records (1 = riskiest), by the active `scorer` |
| `percentile` | decimal | `rank_in_clean` as a share of those loans |
| `top_drivers` | list of (feature, contribution) | The three largest coefficient × standardized value terms for this loan |

**`watchlist`**: the two lists the analysts see. Review decisions are not stored here: the API keeps them in SQLite (Section 5.3).

| Column | Type | Meaning |
|---|---|---|
| `loan_id`, `release_month` | string, date | Keys |
| `list` | string | `trouble` (every loan with `payment_trouble`) or `hidden` (top 0.5% of `rank_in_clean`) |
| `rank` | int | Order in the list: trouble by tier, most recent late payment, then lowest credit score; hidden by `rank_in_clean` |
| `tier` | int | Trouble list only |
| `pd_calibrated` | decimal | Hidden list only, when `scorer` = `model` |
| `reason` | string | `tier_reason` for the trouble list; the top driver in plain words for the hidden list |
| `previous_list`, `previous_rank` | string, int | Where the loan was at the previous release; null if it was on neither list |
| `change_since_previous` | string | `new`, `moved_up`, `moved_down`, `same`, or `switched_list` |
| `in_review_queue` | bool | Hidden list only: one of the `review_queue_size` (50) highest-ranked loans new to the list this release |
| `queue_rank` | int | 1–50 within the review queue; null otherwise |

**`list_movement`**: how payment-trouble loans moved since the previous release, for the movement table on the payment-trouble page. Built from this release's and the previous release's `loan_flags`, plus why a loan is no longer in the snapshot.

| Column | Type | Meaning |
|---|---|---|
| `release_month` | date | Release *t* |
| `from_status` | string | At the previous release: `not_listed`, `tier_1` … `tier_4` |
| `to_status` | string | At *t*: `tier_1` … `tier_4`, `off_list` (still active, clean payment record), `defaulted` (in default, so not in the snapshot), or `exited` (paid off or other zero-balance code) |
| `loans` | int | Number of loans |
| `upb` | decimal | Their unpaid balance at the previous release, $ |

**`model_registry`**: one row per retrain, whether or not the new model was promoted.

| Column | Type | Meaning |
|---|---|---|
| `model_version` | string | For example `2026-06_r1` |
| `trained_at` | timestamp | When the fit ran |
| `train_releases` | list of dates | The eight training releases |
| `holdout_release` | date | Release used for calibration and the champion check |
| `train_rows`, `train_loans` | int | Size of the 1-in-8 training sample |
| `c_value` | decimal | Regularization strength chosen |
| `feature_list` | list of strings | Inputs used, including the category levels seen in training |
| `calib_a`, `calib_b` | decimal | Platt calibration parameters |
| `holdout_top_rate_model` | decimal | Default rate in the top 0.5% by this model on the held-out release |
| `holdout_top_rate_current` | decimal | The same for the model in use |
| `holdout_top_rate_points` | decimal | The same for the risk-points ranking |
| `holdout_pr_auc` | decimal | PR-AUC on the held-out release |
| `calib_mean_pred`, `calib_actual` | decimal | Mean predicted probability and actual default rate on the held-out release |
| `promoted` | bool | Replaced the model in use |
| `decision` | string | `promoted`, `kept_current`, or `fallback_risk_points`, with the reason |
| `artifact_path` | string | `s3://…/models/{model_version}/` |
| `code_commit` | string | Git commit of the training code |

**`hmda_context`**: HMDA applications per metro and year, for the fairness view only.

| Column | Type | Meaning |
|---|---|---|
| `msa`, `hmda_year` | string, int | Keys |
| `applications`, `originations`, `denials` | int | Counts of conventional home-purchase and refinance applications |
| `denial_rate` | decimal | `denials` / `applications` |
| `minority_share` | decimal | Share of applications from minority applicants |
| `minority_band` | string | `low`, `middle` or `high` (thirds of metros by `minority_share` in that year) |

**`fairness_report`**: how the lists fall across states and metro groups. Aggregates only; never a model input.

| Column | Type | Meaning |
|---|---|---|
| `release_month`, `list` | date, string | Keys |
| `group_type` | string | `state` or `hmda_band` |
| `group_value` | string | State code, or `low` / `middle` / `high` |
| `hmda_year` | int | HMDA year used for the band (latest available at the release) |
| `active_loans`, `flagged_loans` | int | Loans in the group, and loans on the list |
| `flag_rate` | decimal | `flagged_loans` / `active_loans` |
| `precision` | decimal | Share of flagged loans that defaulted in the next 12 months; null until outcomes are complete |
| `mean_pd`, `actual_rate` | decimal | Hidden list only: mean predicted probability and actual default rate, for calibration by group |
| `outcome_status` | string | `so_far` or `complete` |

**Serving tables** (built by `export_serving` into `loansight.duckdb`; Section 5.5). `watchlist`, `list_movement`, `fairness_report`, `model_registry` and the `loan_flags` rows for the payment-trouble list are copied as they are. Five more are built from gold and silver:

| Table | One row per | Columns |
|---|---|---|
| `listed_loans` | loan × release, loans on either list | All `loan_snapshots` columns, the `loan_flags` columns, `pd_calibrated`, `scorer` and `top_drivers` from `loan_scores`, and `default_next_12m`, `outcome`, `outcome_status` from `loan_outcomes` |
| `loan_history` | loan × month, stored once per month (not repeated for each release), for every loan on either list at any served release, from 36 months before its first listing | `loan_id`, `month`, `months_delinquent`, `in_forbearance`, `modified`, `current_upb`, `current_interest_rate` (from silver) |
| `portfolio_summary` | release × acquisition year × state × metro | `active_loans`, `total_upb`, `trouble_loans`, `hidden_loans`, `loans_by_tier` (1–4), `defaults_next_12m`, `default_rate`, `outcome_status`, `pd_p50`, `pd_p90`, `pd_p99` |
| `code_labels` | field × code | `field`, `code`, `label` (text the app shows for each code) |
| `loan_index` | loan (every loan acquired from 2019 Q1 onward, about 15 million) | `loan_id`, `acquisition_quarter`, `first_release`, `last_release` (last release where the loan is in `loan_snapshots`), `final_outcome` (`active`, `defaulted`, `prepaid`, `other_exit`), `outcome_month`. About 0.2 GB. Lets Find a loan go straight to the right partition, or report a loan that has left the book or never existed |


## Labels, rules and the model

**Default and label.** A loan is in **default** when it is 90 or more days delinquent (field 40 ≥ 3) in a month not under forbearance (field 102 ≠ F), or ends with a default zero-balance code (02, 03, 09, 15). Each release has data up to some month *t*; in training, a snapshot at each quarter-end month stands in for a past release. For each loan that is active and **not already in default** in month *t*, the label is 1 if it defaults in months *t*+1 to *t*+12, else 0. A loan that prepays inside the window without defaulting is 0. Loans that defaulted earlier and cured are eligible again.

**Point-in-time rule.** Every input for release month *t* must have been known by month *t*. Fields that are only filled at or after a default or exit (zero-balance code and dates, foreclosure and disposition dates, last paid installment date, losses and write-offs) are used for labels, never as inputs.

**The payment-trouble rule and tiers.** A loan has payment trouble (rule R9) if it is 30+ days late now, was late in any of the last 12 months, or is in forbearance now or was in the last 6 months. Each loan gets the first tier whose condition it meets. Within a tier, loans are ordered by most recent late payment, then by lowest credit score. The shares and default rates below are from the 2024 test (notebook 09, 20% sample):

| Tier | Condition | Share of the list | Default in next 12 months (2024 test) |
|---|---|---|---|
| 1 | 60+ days late now | 8% | 66% |
| 2 | 30 days late now | 22% | 21% |
| 3 | In forbearance now or in the last 6 months | 2% | 14% |
| 4 | Current now, late in the last 12 months | 68% | 6% |

**The hidden-risk model.** A logistic regression on origination features, payment history, loan age and rate change (full list in the [behavioral model spec](../behavioral_model_spec.md), Section 4). It is fit on every eligible loan in the training releases, with or without payment trouble, but only its ranking of loans with a clean payment record is used; for those loans the payment-history inputs are mostly zero. To keep each refit fast, the fit uses a fixed 1-in-8 sample of loans (chosen by an MD5 hash of the loan ID, so a loan's rows stay together and the default rate is unchanged), as in notebook 09; calibration, the champion check and scoring use every loan.

**Retraining each release.**

1. **Training window:** the 8 most recent releases (2 years) whose 12-month outcomes are complete, excluding the most recent complete release, which is held out. This is the design tested on 2024 (train on 2021–2022 releases, hold out March 2023).
2. **Fit and calibrate:** fit with C = 0.01, 0.1 and 1.0, keep the C with the best PR-AUC on the held-out release, then calibrate its probabilities on the held-out release (Platt scaling).
3. **Champion and challenger:** the refit replaces the current model only if it does at least as well on the held-out release (default rate in the top 0.5% of loans with clean payment records), and only if it beats the risk-points ranking there (Section 5.7). Otherwise the current model keeps scoring, as long as it still beats risk points on the held-out release. If neither does, the hidden-risk list for that release is ranked by risk points, and the app says so.
4. **Score and record** every loan with a clean payment record, storing the model version with each score.

For the live June 2026 release, the latest release with a complete outcome is June 2025, so it is the held-out release and training uses the eight releases from June 2023 to March 2025. Every served release (March 2022 to the live release) is scored by the model that would have been in use at the time. March 2022 is the first release with eight earlier releases of complete outcomes in our data, since our loans start in 2019. Training for a release uses the releases from 15 to 36 months before it, so every release up to March 2023 trains on 2019 and early 2020 releases, whose outcome windows include the 2020 shock (Finding 2).

---

← [5.3 Architecture](05-3-architecture.md) · [Contents](README.md) · [5.5 LLM integration strategy](05-5-llm-integration.md) →
