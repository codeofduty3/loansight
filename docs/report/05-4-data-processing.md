[LoanSight report](../../README.md) › [Contents](README.md) › 5.4 Data processing and transformation

# 5.4 Data processing and transformation

**Batch, not stream.** Fannie Mae publishes quarterly and HMDA annually. Each Fannie Mae release rewrites every acquisition quarter's file with its full history and adds one new acquisition quarter. A release is labeled `r-{yyyyQq}` after the newest quarter the API offers, because the API reports no version. The `fannie_release` DAG checks for a new release daily and downloads every quarter (30 for `r-2026Q2`), but writes only what is new: `reconcile_months` appends the new months to `silver/fannie_performance`, and a new acquisition quarter becomes a new partition. Silver grows by about three months of data per release.

**Fannie Mae corrections.** Each release re-sends every past month, so for each acquisition quarter `reconcile_months` compares the past months against silver in two ways: the row count per month (catches loans added or dropped) and a fingerprint per month, the sum of `xxhash64` over every typed row (catches changed values with the same row count). It also checks that every past month is still in the file and that no active loan disappears without a zero-balance code. Past-row changes of 1% or less rewrite that quarter in silver (temporary path, then swap) and are recorded as `mode=rewrite`; a bigger change, a vanished month or a vanished loan stops the run (exit 4) for a person to look, because that is more likely a bad file than a correction. No production correction has happened yet (the first live release watched is `r-2026Q2`); each case is replayed in the pipeline's tests ([data.md](../data.md#corrections-and-layout-changes)).

**What a correction changes downstream.** Once a person confirms a rewrite was right, `gold_fannie_mae.py --corrected-releases` rebuilds those releases' `loan_outcomes`, so the What happened column uses the corrected history. Snapshots, flags, scores and the list stay as they were built: each records what the pipeline knew at that release, so a past list can always be shown as it was.

**Data engineering challenges.** The values in the files are mostly clean; the structure is not. The pipeline has to:

- **Handle layout changes:** files have no header row, and the files have 114 fields while the November 2026 glossary has 118 positions (positions 111–114 are empty or sparse in every file checked, so they are dropped). The pipeline keeps a list of known layouts in the repository (`layouts.yaml`): today one entry, `114-glossary-2026-11`, with the field positions, names and types. No code hard-codes 114. `gate_layout` streams each zip before anything is extracted, and a field count with no matching layout stops the load (exit 2) until a person adds the new layout. A layout that reorders fields but keeps the count would pass that check; the value-range checks in `dq_silver` catch it (for example, credit scores outside 300–850). No task watches the glossary for a new edition: its site answers scripts with HTTP 403, so a new edition is saved to S3 by hand.
- **Type the fields:** values that fail their type become null (for example `XX` in `months_delinquent` in a loan's exit month), `MMYYYY` dates become months, and `msa` `00000` marks a non-metro loan. Origination fields Fannie Mae leaves blank stay null; only `mi_pct` stores a blank as 0. Category fields keep Fannie Mae's codes; the app shows their text from `code_labels`. Silver keeps the 25 origination and 14 performance columns gold and the app use; bronze keeps everything.
- **Turn monthly rows into release snapshots:** 752,361,905 loan-month rows become one row per eligible loan per release (11,682,161 rows for June 2026), with payment-history features over the 36 months up to the release and a 12-month forward label.
- **Keep every feature point-in-time:** no feature may use a month after the release. The definitions live once in `common/loansight_common/` (`labels.py`, `features.py`); the Spark job mirrors them at scale, and on every run `dq_gold` recomputes a sample of 200 written rows with the `common/` functions from silver months up to the release, and every column must match exactly.
- **Handle forbearance:** delinquency during an approved forbearance (field 102 = `F`) is not a default. The field is blank from 2019 to early 2020, and gold reads a blank as not in forbearance.
- **Handle withheld credit scores:** Fannie Mae withholds the borrower credit score for the newest acquisitions (in release `r-2026Q2`, missing for 100% of 2026Q2 loans and 38% of 2026Q1 loans, under 1% from 2025Q4 back), so the credit-score null limit applies only to quarters at least two quarters older than their release.
- **Match metros to HMDA by year:** HMDA is never joined to a loan, only summarized by metro and year for the fairness report. Fannie Mae moved `msa` to the 2023 OMB delineations during 2025 (in the 20% sample, 53 old codes changed and 5 became `00000`), so a release before the change maps old codes to new ones before it reads `hmda_context` bands.

**Formats and storage**

| Layer | Format | Key tables |
|---|---|---|
| **Bronze** (S3) | Original zip and CSV, as downloaded; Fannie Mae zips deleted 100 days after upload by a lifecycle rule; HMDA files also kept as raw Parquet | `bronze/fannie_mae/zip/{release}/{yyyyQq}.zip`, `bronze/hmda/csv/year={y}/version={v}/state={ST}.csv`, `bronze/hmda/raw_parquet/…` |
| **Silver** (S3 Parquet; Fannie Mae partitioned by acquisition quarter, sorted by loan ID) | Typed and checked, every loan, category fields kept as Fannie Mae's codes; one copy that grows by appending each release's new months | `fannie_origination` (1 row per loan), `fannie_performance` (1 row per loan-month), `hmda_clean` (1 row per application in the studied universe, partitioned by HMDA year) |
| **Gold** (S3 Parquet, partitioned by release; every column below, in Gold table design) | Analysis-ready; one partition per quarter-end release, written to `gold/_tmp/` and moved into place only after its checks pass (outcomes are kept in their own table because they become known later) | `loan_snapshots` (1 row per eligible loan per release: features as of that release), `loan_outcomes` (1 row per loan per release: whether it defaulted in the next 12 months, `so_far` until the window closes and `complete` after), `loan_flags` (payment-trouble rules and tier), `loan_scores` (model probability for every payment-trouble loan, with model version), `watchlist` (the payment-trouble list in tier order; analysts' review decisions are kept by the API in SQLite, not here), `list_movement` (how payment-trouble loans moved since the previous release), `model_registry` (one row per retrain), `hmda_context` (metro × year), `fairness_report` (per release), `design_check` (the 14-release confirmation's rows) |
| **Serving** (one DuckDB file per release) | Read-only; only what the app pages need, for every served release | `serving/{release}/loansight.duckdb`, named by the pointers `serving/staging.json` and `serving/production.json` |

Every release has a manifest (`manifests/{release}.json`) recording, for each quarter, its file, size, SHA-256, row count, silver check results and how it was written (`initial`, `append`, `rewrite` or `relayout`); each Spark job writes its reason for failing there too.

**Retention.** Silver and gold both grow each release: silver by the new loan-months, gold by one new partition per table. After the Dec 13, 2026 backfill, S3 held 5.45 GB of `silver/fannie_performance`, 0.29 GB of `silver/fannie_origination`, 6.11 GB of `gold/loan_snapshots` (30 releases) and 1.31 GB of `gold/loan_outcomes` ([backfill run report](../backfill-aws-report.md#disk-and-storage-after-the-run)). The serving file was 1.52 GB for 18 releases on Dec 15, 2026, growing about 85 MB with each release. Gold holds the history the app shows. The latest bronze zips are enough to re-run the latest processing if something breaks; older zips would only be near-duplicates of silver.

**Embedding generation.** Only the guidance text is embedded; loan data is queried with SQL, never embedded. The `rag_refresh` task (in `daily_run`) downloads the Selling Guide and Servicing Guide pages again, reads the glossary from the copy saved in `rag/raw/glossary.pdf`, splits each section into passages of 220 words with 40 words of overlap (one per glossary field), and embeds them with `BAAI/bge-small-en-v1.5` (fastembed, on CPU). Unchanged passages reuse their stored vectors, keyed by the SHA-256 of their text; if no passage changed, nothing is written. The output is `chunks.parquet` and `embeddings.npy` under `rag/{corpus_version}/` in S3, and `rag/current.json` points to the latest version: 307 passages on 2026-12-12. Questions are embedded with the same model at query time. Retrieval is covered in [Section 5.5](05-5-llm-integration.md) and [agents.md](../agents.md#guidance-index-rag).

## Gold table design

**Shared rules for every gold table**

- **Grain.** Loan tables have one row per `loan_id` × `release_month`. `release_month` is the last month of data in a release, always a quarter-end (stored as the first day of that month, shown as `YYYY-MM`). Every loan table is partitioned by release (`gold/{table}/release=YYYY-MM/`).
- **Point in time.** A row for release month *t* uses only data from months up to *t* (see the point-in-time rule below). Only `loan_outcomes` looks past *t*.
- **Written once.** Each release's partition is written once and not changed, except `loan_outcomes`, which the next four releases' runs refresh as the 12-month window closes (and `--corrected-releases` rebuilds after a correction), and `fairness_report`, whose precision, recall and actual rate fill in as those outcomes complete.
- **Sorted by loan ID.** Silver is sorted by `loan_id` (`fannie_performance` by `loan_id`, then month), and `loan_snapshots` is written sorted by loan ID. Find a loan reads `loan_index` first to go straight to the right partition; a loan not on the list is read from gold in 1–3 seconds.
- **Codes, not labels.** Categorical columns keep Fannie Mae's codes (for example `loan_purpose = 'C'`). The model uses the codes; the app shows text from the `code_labels` table in the serving file. One shared package, `common/loansight_common/`, holds the label and feature logic and every table's columns (`schemas.py`), so the pipeline, the risk code, the API and the agents cannot drift apart.
- **No people data.** Fannie Mae publishes no names or addresses. HMDA data stays in `hmda_context` and `fairness_report` and is never joined to a loan row.

| Table | One row per | Written by (task) | Owner |
|---|---|---|---|
| `loan_snapshots` | active loan not in default × release | `build_gold_auto` (`build_snapshot` in `gold_fannie_mae.py`) | Julio |
| `loan_outcomes` | `loan_snapshots` row | `build_gold_auto` (`build_outcomes` in `gold_fannie_mae.py`) | Julio |
| `loan_flags` | `loan_snapshots` row | `rules_and_tiers` | Dany (functions), Julio (tasks) |
| `loan_scores` | payment-trouble loan × release | `score_trouble_loans` | Dany (functions), Julio (tasks) |
| `watchlist` | payment-trouble loan × release | `build_watchlist` | Dany (functions), Julio (tasks) |
| `list_movement` | release × status at the previous release × status now × servicer | `build_watchlist` | Dany (functions), Julio (tasks) |
| `model_registry` | retrain | `retrain_model` (fit, champion check and order check in one call) | Dany (functions), Julio (tasks) |
| `hmda_context` | metro × HMDA year | `spark_gold` in `hmda_bronze` | Julio |
| `fairness_report` | release × scope × group | `fairness_report` | Dany (functions), Julio (tasks) |
| `design_check` | population × model × replayed release × tier | `design_check.replay`, a one-off run (Dec 14, 2026), not a pipeline task | Dany |

**`loan_snapshots`**: every loan that is active (no zero-balance code) and not in default at month *t*, described as of *t*. A cured loan is eligible again. Column order is `SNAPSHOT_COLUMNS` in `features.py`; field numbers and model input names are in [model.md, Section 4](../model.md#4-inputs-independent-variables).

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
| | `num_units` | int | Units in the property (1–4); shown in the app, not a model input |
| | `first_time_homebuyer` | code | Y or N |
| | `channel` | code | Retail, broker, correspondent |
| | `special_eligibility` | code | Special eligibility program (for example HomeReady); null if none |
| | `mi_pct` | decimal | Mortgage insurance coverage, %; blank stored as 0 |
| | `high_balance` | bool | High-balance loan indicator |
| | `amortization_type` | code | FRM or ARM; shown in the app, not a model input |
| | `prepayment_penalty` | code | Y or N; shown in the app, not a model input |
| Payment behavior (months up to *t*) | `months_delinquent_now` | int | Payments behind in month *t* (0 = current) |
| | `late_months_6m` | int | Months 30+ days late in the last 6 months |
| | `late_months_12m` | int | Months 30+ days late in the last 12 months |
| | `ever_late_3y` | bool | Any month 30+ days late in the last 36 months |
| | `months_since_last_late` | int | Months since the last late month (0 = late now), 36 if none in the window |
| | `consec_late` | int | Months late in a row at *t*, capped at 36; 0 when current |
| | `worst_dq_12m` | int | Most payments behind in the last 12 months, capped at 6 |
| | `cures_36m` | int | Months in the last 36 that are current right after a late month |
| Assistance and changes | `in_forbearance_now` | bool | In forbearance in month *t* |
| | `forbearance_6m` | bool | In forbearance in any of the last 6 months |
| | `ever_forbearance_3y` | bool | In forbearance in any of the last 36 months |
| | `months_since_forbearance` | int | Months since the last forbearance month, 36 if none in the window |
| | `forb_months_12m` | int | Months in forbearance in the last 12 |
| | `modified` | bool | Loan has been modified as of *t* |
| Status at *t* | `loan_age` | int | Months since origination |
| | `current_interest_rate` | decimal | Interest rate in month *t*, % |
| | `rate_change` | decimal | Current minus original rate, percentage points |
| | `current_upb` | decimal | Unpaid balance in month *t*, $ (shown in the app and summed in `portfolio_summary`; not a model input) |
| | `servicer` | string | Servicer in month *t* (field 6); null when blank |

**`loan_outcomes`**: what happened in the 12 months after each snapshot. This is the label, kept apart from the snapshot because it becomes known later. The window closes with the data, not with the loan.

| Column | Type | Meaning |
|---|---|---|
| `loan_id` | string | Same key as the snapshot row |
| `release_month` | date | Same key as the snapshot row |
| `default_next_12m` | bool | Defaulted in months *t*+1 to *t*+12 (definition below). While the window is open, true only if it has already defaulted |
| `default_month` | date | First month of default in the window; null if none |
| `outcome` | string | `defaulted`, `prepaid`, `other_exit` or `active` |
| `outcome_month` | date | Month of default or exit; null if `active` |
| `months_observed` | int | Months of the window with data so far (0–12) |
| `outcome_status` | string | `so_far` while `months_observed` < 12, `complete` after |
| `updated_release` | date | Release whose run last refreshed this row |

**`loan_flags`**: the payment-trouble rules for every snapshot row (`rules.py`, `RULES_VERSION` `r2-2026-12-11`).

| Column | Type | Meaning |
|---|---|---|
| `loan_id` | string | Key |
| `release_month` | date | Key |
| `r1_30dpd` | bool | 30+ days late now |
| `r2_60dpd` | bool | 60+ days late now |
| `r3_late_12m` | bool | 30+ days late in any of the last 12 months, including now |
| `r4_forbearance_6m` | bool | In forbearance now or in any of the last 6 months |
| `payment_trouble` | bool | R9 = R1 or R3 or R4. True puts the loan on the payment-trouble list |
| `tier` | int | 1–4 (table below); null when `payment_trouble` is false |
| `tier_reason` | string | Why the loan is in its tier, in plain words; null when `payment_trouble` is false |
| `rules_version` | string | Version of the rule definitions |

**`loan_scores`**: the model's probability for every payment-trouble loan. It orders a tier only when that tier's order check picks the model.

| Column | Type | Meaning |
|---|---|---|
| `loan_id` | string | Key |
| `release_month` | date | Key |
| `model_version` | string | Model that scored the row (matches `model_registry`) |
| `pd_raw` | decimal | Model probability before calibration |
| `pd_calibrated` | decimal | Probability of default in the next 12 months after calibration |
| `rank_in_tier` | int | Rank by `pd_calibrated` within the loan's tier (1 = riskiest; ties by `loan_id`) |
| `top_drivers` | list of (feature, contribution) | The three largest coefficient × standardized value terms among those that vary within the loan's tier; positive raises the probability |

**`watchlist`**: the payment-trouble list the analysts see. The review queue is not stored: the API builds it on each request, in each tier the 50 loans (`review_queue_size`) with the lowest `rank_in_tier` and no review for the release in SQLite.

| Column | Type | Meaning |
|---|---|---|
| `loan_id` | string | Key |
| `release_month` | date | Key |
| `rank` | int | Order in the list: by tier, then by `rank_in_tier` |
| `tier` | int | 1–4 |
| `rank_in_tier` | int | Order within the tier: the r2 rule order when `order_source` is `rule`, `pd_calibrated` highest first when it is `model` |
| `order_source` | string | What ordered the loan's tier at this release: `rule` or `model` |
| `rule_rank_in_tier` | int | Place in the tier under the r2 rule order, whichever order the tier used |
| `pd_calibrated` | decimal | Probability of default in the next 12 months; null when no model scored the release |
| `reason` | string | `tier_reason`, in plain words |
| `previous_tier` | int | Tier at the previous release; null if not on the list |
| `previous_rank` | int | Rank at the previous release; null if not on the list |
| `change_since_previous` | string | `new`, `moved_up`, `moved_down` or `same` |

**`list_movement`**: how payment-trouble loans moved since the previous release, for the movement table on the payment-trouble page. Built from this release's and the previous release's lists, plus why a loan is no longer in the snapshot.

| Column | Type | Meaning |
|---|---|---|
| `release_month` | date | Release *t* |
| `from_status` | string | At the previous release: `not_listed`, `tier_1` … `tier_4` |
| `to_status` | string | At *t*: `tier_1` … `tier_4`, `off_list` (still active, no payment trouble), `defaulted` (in default, so not in the snapshot), or `exited` (paid off or other zero-balance code) |
| `servicer` | string | Servicer at *t*, or at the previous release for a loan that left the book; `Not reported` when blank |
| `loans` | int | Number of loans |
| `upb` | decimal | Their unpaid balance at the previous release, $ |

**`model_registry`**: one row per retrain, whether or not the new model was promoted.

| Column | Type | Meaning |
|---|---|---|
| `model_version` | string | For example `2026-06_r1` |
| `trained_at` | timestamp | When the fit ran, UTC |
| `train_releases` | list of dates | The eight training releases |
| `holdout_release` | date | Release used for calibration and the champion and order checks |
| `train_rows` | int | Payment-trouble loan-releases in the eight training releases |
| `train_loans` | int | Distinct loans among those rows |
| `c_value` | decimal | Regularization strength chosen |
| `feature_list` | list of strings | Inputs used, including the category levels seen in training |
| `calib_a` | decimal | Platt calibration slope |
| `calib_b` | decimal | Platt calibration intercept |
| `holdout_top_defaults_model` | int | Defaults in this model's top 10% of each of tiers 1, 2 and 4 on the held-out release, summed |
| `holdout_top_defaults_current` | int | The same for the model in use; null when there is none yet |
| `holdout_pr_auc` | decimal | PR-AUC on the held-out release's loans in tiers 1, 2 and 4 |
| `calib_mean_pred_raw` | decimal | Mean predicted probability on the held-out release before calibration |
| `calib_mean_pred` | decimal | The same after calibration |
| `calib_actual` | decimal | Actual default rate on the held-out release |
| `order_defaults_model` | list of ints | Order check: defaults in the first 50 of tiers 1–4 by the model in use on the held-out release |
| `order_defaults_rule` | list of ints | The same for the r2 rule order |
| `promoted` | bool | Replaced the model in use |
| `decision` | string | `promoted` or `kept_current` |
| `decision_reason` | string | Why, in plain words |
| `artifact_path` | string | `s3://…/models/{model_version}/` |
| `code_commit` | string | Git commit of the training code |

**`hmda_context`**: HMDA applications per metro and year, for the fairness check only (`gold_hmda.py`).

| Column | Type | Meaning |
|---|---|---|
| `msa` | string | Key |
| `hmda_year` | int | Key (partition) |
| `applications` | int | Conventional home-purchase and refinance applications with an outcome |
| `originations` | int | Of those, originated |
| `denials` | int | Of those, denied |
| `denial_rate` | decimal | `denials` / `applications` (context only, not a band) |
| `race_known` | int | Applications with a known race |
| `minority` | int | Of those, Hispanic or Latino, or any race other than White |
| `minority_share` | decimal | `minority` / `race_known` |
| `minority_band` | string | `low`, `middle` or `high` (thirds of metros by `minority_share` in that year) |
| `age_known` | int | Applications with a known age (62 or older: yes or no) |
| `age62` | int | Applications from someone 62 or older |
| `age62_share` | decimal | `age62` / `age_known` |
| `age62_band` | string | `low`, `middle` or `high` (thirds of metros by `age62_share` in that year) |

**`fairness_report`**: how the list and the review queues fall across states and HMDA metro bands. Aggregates only; never a model input.

| Column | Type | Meaning |
|---|---|---|
| `release_month` | date | Key |
| `scope` | string | `list` (every payment-trouble loan) or `queue` (the first 50 of each tier, before any review) |
| `group_type` | string | `state`, `hmda_minority` or `hmda_age62` |
| `group_value` | string | State code, or `low` / `middle` / `high` |
| `hmda_year` | int | HMDA year used for the band (the latest loaded, up to the year before the release); null for `state` |
| `active_loans` | int | Loans in the group |
| `flagged_loans` | int | Loans in the group in the scope |
| `flag_rate` | decimal | `flagged_loans` / `active_loans` |
| `precision` | decimal | Share of flagged loans that defaulted in the next 12 months; null until outcomes are complete |
| `recall` | decimal | Share of the group's defaults that were flagged; null until outcomes are complete |
| `mean_pd` | decimal | Mean `pd_calibrated` of the flagged loans; null when no model scored the release |
| `actual_rate` | decimal | Actual default rate of the flagged loans, to compare with `mean_pd` |
| `outcome_status` | string | `so_far` or `complete` |

`design_check` holds the rows of the 14-release confirmation (decision rule 0): for each population, model, replayed release and tier, the defaults in the tier's first 50 under the chosen order and under the r2 rule order. Its columns are in [data.md](../data.md#design_check).

**Serving tables** (built by `export_serving` into `serving/{release}/loansight.duckdb`, checked against `SERVING_TABLES` before upload; `SCHEMA_VERSION` 9). `watchlist`, `list_movement`, `fairness_report`, `model_registry`, `design_check` and the `loan_flags` rows for the payment-trouble list are copied as they are. Seven more are built from gold, silver and each other:

| Table | One row per | Columns |
|---|---|---|
| `listed_loans` | loan × release, payment-trouble loans | All `loan_snapshots` columns, the `loan_flags` columns, `pd_calibrated` and `top_drivers` from `loan_scores`, and `default_next_12m`, `outcome`, `outcome_status` from `loan_outcomes` |
| `loan_history` | loan × month, stored once per month (not repeated for each release), for every loan on the list at any served release, from 36 months before its first listing | `loan_id`, `month`, `months_delinquent`, `in_forbearance`, `modified`, `current_upb`, `current_interest_rate` (from silver) |
| `portfolio_summary` | release × acquisition year × state × metro × servicer | `active_loans`, `total_upb`, `trouble_loans`, `loans_by_tier` (1–4), `defaults_next_12m`, `default_rate`, `outcome_status`, `pd_p50`, `pd_p90`, `pd_p99` |
| `code_labels` | field × code | `field`, `code`, `label` (text the app shows for each code) |
| `loan_index` | loan (every loan acquired from 2019 Q1 onward, about 15 million) | `loan_id`, `acquisition_quarter`, `first_release`, `last_release`, `final_outcome` (`active`, `defaulted`, `prepaid`, `other_exit`), `outcome_month`. About 0.2 GB. Lets Find a loan go straight to the right partition, or report a loan that has left the book or never existed |
| `queue_results` | release × tier | `order_source`, `trouble_loans`, `defaults`, `defaults_chosen`, `defaults_rule`, `defaults_model`, `complete`: each order's defaults in the tier's first 50, for the Releases and model page |
| `typical_values` | release × numeric feature of `listed_loans` | `feature`, `n`, `p25`, `median`, `p75`: the typical range the Risk Explainer compares each driver with |

The first real serving file was built by `risk-backfill-4` on Dec 15, 2026: 1.52 GB, 18 releases (March 2022 to June 2026), model `2026-06_r1`. Full column lists: [data.md, Serving file](../data.md#serving-file).

## Labels, rules and the model

**Default and label.** A loan is in **default** when it is 90 or more days delinquent (field 40 ≥ 3) in a month not under forbearance (field 102 ≠ `F`), or ends with a default zero-balance code (02, 03, 09, 15). Each release has data up to some month *t*; in training and replay, the quarter-end month stands in for a past release. For each loan that is active and **not already in default** in month *t*, the label is 1 if it defaults in months *t*+1 to *t*+12, else 0. A loan that prepays inside the window without defaulting is 0. Loans that defaulted earlier and cured are eligible again. The definition is `labels.py` in `common/` ([model.md 2](../model.md#2-the-prediction-dependent-variable)).

**Point-in-time rule.** Every input for release month *t* must have been known by month *t*. Fields that are only filled at or after a default or exit (zero-balance code and dates, foreclosure and disposition dates, last paid installment date, losses and write-offs) are used for labels, never as inputs.

**The payment-trouble rule and tiers.** A loan has payment trouble (rule R9) if it is 30+ days late now, was late in any of the last 12 months, or is in forbearance now or was in the last 6 months. Each loan gets the first tier whose condition it meets, and the list is always in tier order. Loans with a clean payment record are not listed. The shares and default rates below are from the 2024 test (notebook 09, 20% sample):

| Tier | Condition | Share of the list | Default in next 12 months (2024 test) |
|---|---|---|---|
| 1 | 60+ days late now | 8% | 66% |
| 2 | 30 days late now | 22% | 21% |
| 3 | In forbearance now or in the last 6 months | 2% | 14% |
| 4 | Current now, late in the last 12 months | 68% | 6% |

**Order inside a tier.** Each tier has its own rule order (r2), from columns in `loan_snapshots`, with ties broken by `loan_id`: tier 1 by most months behind, then lowest credit score; tier 2 in forbearance first, then most late months in the last 12, then lowest credit score; tier 3 by most recent late payment, then lowest credit score; tier 4 by most late months in the last 12, then most recent late payment, then lowest credit score ([model.md 6.1](../model.md#61-payment-trouble-list)). At each release the **order check** chooses, for each tier, either this rule order or the model's probability, highest first; the choice is `watchlist.order_source`.

**The model.** `L43`: a logistic regression trained only on payment-trouble loans, on origination features, payment history, forbearance, loan age, rate change, the tier and the servicer, cut to the 43 design columns that a lasso stability check kept ([model.md 4.2.2](../model.md#422-l43-the-43-columns-kept)). Preprocessing is median imputation, then standardization. There is no sampling: payment-trouble loans are about 4% of loan-releases, so the fit uses every one in its training releases. The model file is plain JSON (`models/{model_version}/model.json`) and is scored with numpy.

**Retraining each release.**

1. **Held-out release:** the most recent release whose 12-month outcomes are complete (*R* − 12 months).
2. **Training window:** the 8 releases (2 years) before the held-out one. Partial outcomes are never used: `retrain` stops if a training or held-out row is not `complete`.
3. **Fit and calibrate:** fit with C = 0.01, 0.1 and 1.0, keep the C with the best PR-AUC on the held-out release's loans in tiers 1, 2 and 4, then calibrate its probabilities on every payment-trouble loan of the held-out release (Platt scaling).
4. **Champion and challenger:** the refit replaces the current model only if its top 10% of tiers 1, 2 and 4 on the held-out release holds at least as many defaults as the current model's, or if no model is in use yet.
5. **Order check:** for each tier, compare the defaults in the first 50 by the model in use with the first 50 by the rule order on the held-out release. A tier uses the model at release *R* only if, summed over the latest 4 order checks, the model's first 50 held more defaults; otherwise, or on a tie, the rule.
6. **Score and record** every payment-trouble loan in `loan_scores` with its model version, each retrain in `model_registry`, and each tier's order with the list.

For the live June 2026 release, the latest release with a complete outcome is June 2025, so it is the held-out release and training uses the eight releases from June 2023 to March 2025. Every served release (March 2022 to June 2026, 18 releases) is scored by its own model, `{release}_r1`, when that model was promoted, or else by the newest promoted model trained at or before it. March 2022 is the first release with eight earlier releases of complete outcomes plus a held-out one, since our loans start in 2019. Training windows for releases up to December 2023 include 2020; from March 2024 they do not.

**Confirmation.** The design was checked on every payment-trouble loan outside the 20% development sample, over the 14 releases from March 2022 to June 2025 (run on 2026-12-14). Each tier's first 50 under the order the check chose held 1,514 defaults against 1,174 for the r2 rule order (+340, 95% interval +285 to +396), ahead in all 14 releases. The check chose the rule for tier 1 in 13 of 14 releases and the model for tiers 2, 3 and 4 in all 14 ([evaluation.md](../evaluation.md#design-check-14-releases)).

---

← [5.3 Architecture](05-3-architecture.md) · [Contents](README.md) · [5.5 LLM integration strategy](05-5-llm-integration.md) →
