# Data

**Owner:** Julio · **Written in issues:** D1–D7 · **Status:** sources, bronze, silver, gold and the HMDA context (D6, #18) written; serving file schema written (S2; `design_check` added in U2, Dec 14, `SCHEMA_VERSION` 5; `top_drivers` ranks only terms that vary within the tier, `SCHEMA_VERSION` 7, #172; `typical_values`, `SCHEMA_VERSION` 8; `list_movement.servicer`, `SCHEMA_VERSION` 9; `metro_denials`, `SCHEMA_VERSION` 10) and `export_serving` built (D7, Dec 14 2026) — the first real serving file comes from the risk backfill

Where the data comes from, how it moves through bronze, silver and gold, and the checks that stop a bad run.

> Design reference: [proposal 05-4-data-processing](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-4-data-processing.md) (frozen at the `proposal-submission` tag). Write this page as built: describe what the code does, and say where and why it differs from the proposal.

## Sources

Two sources, each watched by its own Airflow DAG ([`../pipeline/dags/`](../pipeline/dags/)) that compares what the source offers with the manifests in S3 and downloads only what is new. How the watching works is in [pipeline/README.md](../pipeline/README.md#how-as-soon-as-new-data-is-available-works).

| Source | What it is | How we get it | Refresh | Bronze path |
|---|---|---|---|---|
| Fannie Mae Single-Family Loan Performance | One zip per acquisition quarter (2019Q1 → newest): acquisition and monthly performance records, pipe-delimited, no header, 114 fields | `fannie_release` DAG: OAuth client-credentials token, then a fresh signed link per file (links expire in ~1 h); or a drop folder when there are no API credentials | Checked daily; every quarterly file is rewritten at each quarterly release | `bronze/fannie_mae/zip/{release}/{yyyyQq}.zip` |
| HMDA (CFPB Data Browser) | One loan-application (LAR) CSV per state and year, our loan filters applied | `hmda_bronze` DAG: CSV endpoint per state, 4 downloads at a time | Checked hourly for revised 2019–2025 datasets (`HMDA_YEARS`) and newly published years | `bronze/hmda/csv/year={y}/version={v}/state={ST}.csv` |

**Differs from the proposal:**

| Proposal | As built | Why |
|---|---|---|
| Releases identified by a version from the source | A release is labeled `r-{yyyyQq}` after the newest quarter the API offers; HMDA years get a fingerprint of the nationwide aggregation counts | The live Fannie Mae quarter endpoints expose no version field, and HMDA has no "last updated" field (measured in D2, Dec 8 2026) |

## Bronze

Raw files exactly as received, before any typing. A re-released quarter or republished HMDA year lands in a new `{release}` or `version={v}` folder, so every copy ever downloaded stays in S3. A full Fannie Mae release is 30 quarters, 16.7 GB of zips, 752,361,905 rows, downloaded in 11m56s two quarters at a time (D2, Dec 8 2026, release `r-2026Q2`; details in [operations.md](operations.md#processing-instance)).

| Path | Contents | Written by | Format | Checks |
|---|---|---|---|---|
| `bronze/fannie_mae/zip/{release}/{yyyyQq}.zip` | One quarter's raw zip | `fannie_release` (download step) | zip | Size and SHA-256 recorded in `manifests/{release}.json` |
| `bronze/hmda/csv/year={y}/version={v}/state={ST}.csv` | One state-year LAR CSV | `hmda_bronze` (download step) | csv | Size and SHA-256 recorded in `bronze/_manifests/hmda/{y}.json` |
| `bronze/hmda/raw_parquet/year={y}/version={v}/state_code={ST}/` | The same rows as Parquet, with `_source_file`, `_hmda_version`, `_ingested_at` added | [`../pipeline/spark_jobs/bronze_hmda.py`](../pipeline/spark_jobs/bronze_hmda.py) | parquet | Required columns present, rows > 0, every row's `activity_year` matches (see [Data-quality checks](#data-quality-checks)) |
| `bronze/_manifests/hmda/{y}.json` (+ `history/{y}/{v}.json`) | Per state: size, SHA-256 and row count; the year's version fingerprint | `hmda_bronze` (manifest step) | json | — |

## Silver

Typed, checked, still one row per source record. Written by [`../pipeline/spark_jobs/silver_fannie_mae.py`](../pipeline/spark_jobs/silver_fannie_mae.py) (the `spark_to_silver` task of `fannie_release`). Field positions and types come from [`../pipeline/spark_jobs/layouts.yaml`](../pipeline/spark_jobs/layouts.yaml) — no code hard-codes 114 fields. Values that fail their type (for example `XX` in `months_delinquent` in a loan's exit month) become null; category fields keep Fannie Mae's codes, decoded only in the app through `code_labels`. Each quarter is written to a temporary path and swapped in only after every check passes, and on a re-release only the new months are appended (see [Corrections](#corrections-and-layout-changes)).

| Table | One row per | Written by | Partitioned and sorted by | Columns |
|---|---|---|---|---|
| `silver/fannie_origination` | Loan (its earliest reporting month's values) | `fannie_release` (silver step) | `acq_quarter`; sorted by `loan_id` | [below](#silverfannie_origination) |
| `silver/fannie_performance` | Loan × reporting month | `fannie_release` (silver step) | `acq_quarter`; sorted by `loan_id`, `period` | [below](#silverfannie_performance) |
| `silver/_state/fannie_mae/{yyyyQq}.json` | Quarter (not a table): per-month row counts and fingerprints that `reconcile_months` compares against | `fannie_release` (silver step) | — | — |
| `silver/hmda_clean` | Application in the studied universe: conventional (`loan_type` 1) home-purchase or refinance (`loan_purpose` 1, 31, 32) with an outcome (`action_taken` 1–5); keeps `applicant_age_above_62` for [HMDA context](#hmda-context) | [`silver_hmda.py`](../pipeline/spark_jobs/silver_hmda.py) (`spark_silver` in `hmda_bronze`) | `hmda_year`; sorted by `state_code`, `msa` | [below](#silverhmda_clean) |

Field numbers below are positions in Fannie Mae's November 2026 glossary ([model.md section 4](model.md) maps them in full).

### `silver/fannie_origination`

| Column | Type | Meaning |
|---|---|---|
| `loan_id` | string | Fannie Mae loan identifier (field 2) |
| `channel` | code | How the loan was acquired: Retail, Correspondent, Broker (4) |
| `orig_interest_rate` | decimal | Interest rate at origination, % (8) |
| `orig_upb` | decimal | Original unpaid balance, $ (10) |
| `orig_loan_term` | int | Term in months (13) |
| `orig_date` | date | Origination month (14) |
| `first_payment_date` | date | First scheduled payment month (15) |
| `orig_ltv` | int | Loan-to-value at origination, % (20) |
| `orig_cltv` | int | Combined loan-to-value, % (21) |
| `num_borrowers` | int | Number of borrowers (22) |
| `dti` | int | Debt-to-income, % (23) |
| `credit_score_borrower` | int | Borrower credit score at origination (24) |
| `credit_score_coborrower` | int | Co-borrower credit score; null when there is none (25) |
| `first_time_homebuyer` | code | Y/N (26) |
| `loan_purpose` | code | Purchase, cash-out or no-cash-out refinance (27) |
| `property_type` | code | Single-family, condo, … (28) |
| `num_units` | int | 1–4 units (29) |
| `occupancy_status` | code | Principal, second home, investor (30) |
| `property_state` | string | Two-letter state code (31) |
| `msa` | string | Metro area code, 5 digits; `00000` = non-metro (32) |
| `mi_pct` | decimal | Mortgage-insurance coverage, %; null = none (34) |
| `amortization_type` | code | FRM or ARM (35) |
| `prepayment_penalty` | code | Y/N (36) |
| `special_eligibility` | code | Program such as HomeReady; null = none (79) |
| `high_balance` | code | Y/N: high-balance loan (87) |

### `silver/fannie_performance`

| Column | Type | Meaning |
|---|---|---|
| `loan_id` | string | Fannie Mae loan identifier (field 2) |
| `period` | date | Reporting month (3) |
| `servicer_name` | string | Servicer that month; `Other` for small servicers; null when blank (6) |
| `loan_age` | int | Months since origination (16) |
| `remaining_months` | int | Months to maturity (17) |
| `current_interest_rate` | decimal | Rate that month, % (9) |
| `current_upb` | decimal | Unpaid balance that month, $ (12) |
| `months_delinquent` | int | Payments behind, 0 = current; null in the exit month (`XX`) (40) |
| `payment_history` | string | Coded 24-month delinquency string, kept for cross-checks only (41) |
| `modified` | code | Y/N: loan modified (42) |
| `zero_balance_code` | code | Why the loan left the book: `01` prepaid; `02`,`03`,`09`,`15` default; null while active (44) |
| `zero_balance_date` | date | Month the balance went to zero (45) |
| `last_upb` | decimal | Balance at removal, $ (46) |
| `borrower_assistance` | code | `F` = forbearance (102) |

**Differs from the proposal:**

| Proposal | As built | Why |
|---|---|---|
| All 114 fields typed into silver | The 14 performance and 25 origination columns above; the rest stay in bronze | Only these feed the gold tables and the app; bronze keeps everything for reprocessing. `servicer_name` joined on Dec 11, 2026 for `L_trouble_v2`'s servicer input |
| One fixed layout | A layout registry (`layouts.yaml`) keyed by field count; glossary positions 111–114 dropped | The glossary has 118 positions for 114 fields, and 111–114 are empty or sparse in every file checked (D3, against the real 2019Q1 file of `r-2026Q2`) |

### `silver/hmda_clean`

One row per application in the studied universe (the filters in the table above); category columns keep HMDA's codes and labels exactly as published. The bronze download already filters to conventional loans (`loan_types=1` — the CSV endpoint takes at most two filters per request), so the purpose and outcome filters are applied here.

| Column | Type | Meaning |
|---|---|---|
| `hmda_year` | int | Activity year (partition) |
| `state_code` | string | Two-letter state code |
| `county_code` | string | Five-digit county FIPS |
| `msa` | string | Metro code (`derived_msa-md`; `99999` = outside any metro) |
| `action_taken` | code | `1` originated, `2` approved not accepted, `3` denied, `4` withdrawn, `5` closed incomplete |
| `loan_purpose` | code | `1` home purchase, `31` refinance, `32` cash-out refinance |
| `derived_race` | string | HMDA's derived race label, for example `White`, `Joint`, `Race Not Available` |
| `derived_ethnicity` | string | HMDA's derived ethnicity label |
| `applicant_age_above_62` | string | `Yes` / `No`, or `8888` / `NA` when no age was reported — kept exactly as published; what counts as known is decided in [HMDA context](#hmda-context) |
| `_hmda_version` | string | The bronze version fingerprint the row came from |

## Gold tables

What the model trains on and the app reads. The label, eligibility and feature **definitions live in [`../common/loansight_common/`](../common/loansight_common/)** (`labels.py`, `features.py`): plain Python that notebooks, the API and tests import. The Spark job [`../pipeline/spark_jobs/gold_fannie_mae.py`](../pipeline/spark_jobs/gold_fannie_mae.py) mirrors them at scale, and its `dq_gold` step recomputes a sample of written loans with the common functions, reading only months up to the release — so the Spark mirror cannot drift from the definition, and the point-in-time rule (a snapshot uses months ≤ t only) is checked on every run. The rules themselves are [model.md](model.md) sections 2–5; the job runs as `build_gold_auto` in the `fannie_release` DAG (D7, #19).

One run builds release t's snapshot and refreshes `loan_outcomes` for the four releases before t (their 12-month windows grew by a quarter), plus any release named in `--corrected-releases`. Writes go to `gold/_tmp/{t}/` and move into place only after `dq_gold` passes.

| Table | One row per | Written by (task) | Reads | Owner |
|---|---|---|---|---|
| `gold/loan_snapshots/release={t}` | Eligible loan × release: a row exists at t, the loan has not exited (`zero_balance_code` null) and is not in default at t; a cured loan is eligible again | `build_snapshot` in `gold_fannie_mae.py` | `silver/fannie_performance` (months t−35 … t), `silver/fannie_origination` | Julio |
| `gold/loan_outcomes/release={t'}` | Loan snapshotted at t′: what happened in months t′+1 … t′+12, `so_far` until the window closes | `build_outcomes` in `gold_fannie_mae.py` | `silver/fannie_performance`, the t′ snapshot's loan ids | Julio |
| `gold/watchlist`, `gold/list_movement`, `gold/loan_flags`, `gold/loan_scores`, `gold/fairness_report`, `gold/model_registry` | The risk and reporting tables; columns per [Serving file](#serving-file) and proposal 5.4, one parquet file per `release={t}/` partition (`model_registry`: one file per model version). Written by the risk tasks in `fannie_release` (`rules_and_tiers` … `fairness_report`), which call `rules.loan_flags_sql` (R1), `retrain.retrain` and `retrain.score_trouble_loans` (R2), `watchlist.build_watchlist`, `watchlist.build_list_movement` and `fairness.build_fairness_report` (R5) through [`risk_tasks.py`](../pipeline/src/loansight/risk_tasks.py); `risk_backfill` replays them over past releases ([operations.md](operations.md#steps-3-and-4-the-risk-tables-and-the-serving-file)) | risk tasks in `fannie_release` and `risk_backfill` ([model.md Section 9](model.md#9-pipeline-and-notebooks)) | `loan_snapshots`, `loan_outcomes`, the model in `models/{version}/`, `gold/hmda_context` | Dany (functions), Julio (tasks) |
| `gold/design_check` | Population × model × replayed release × tier: decision rule 0 ([model.md 8](model.md#8-evaluation-and-decision-rules-planned)). Each tier's review queue under the order the order check chose against the r2 rule order: the defaults in each queue, and the loans and defaults in one queue but not the other, from which the verdict and its interval are recomputed. `population` is `sample` for the dry run on the 20% development sample, `outside_sample` for the confirmation | `design_check.replay` (R4); a one-off run, not a pipeline task — its 112-row result was uploaded once, Dec 14 2026 ([operations.md](operations.md#steps-3-and-4-the-risk-tables-and-the-serving-file)). `export_serving` (D7) copies it into the serving file as [`design_check`](#design_check) (U2, `SCHEMA_VERSION` 5) | `loan_snapshots`, `loan_outcomes` | Dany |
| `gold/hmda_context/hmda_year={y}` | Metro × HMDA year, see [HMDA context](#hmda-context) | [`gold_hmda.py`](../pipeline/spark_jobs/gold_hmda.py) (`spark_gold` in `hmda_bronze`) | `silver/hmda_clean` | Julio |

### `gold/loan_snapshots`

Everything the model and the app may know about a loan at release t, and nothing later. Column order is `SNAPSHOT_COLUMNS` in [`features.py`](../common/loansight_common/features.py). Behavior windows look back 36 months (t−35 … t, including t); `months_since_*` cap at 36 when the event never happened in the window. The last five columns are inputs of the payment-trouble model `L_trouble_v2` ([model.md 4.2.1](model.md#421-the-six-l_trouble_v2-changes)), added for the one-list design of Dec 11, 2026, with the definitions tested in [`within_tier_v2_r2.py`](../risk/analysis/queue_v2_r2/within_tier_v2_r2.py). One reaches a month further back: `cures_36m` counts a cure in month t−35 when month t−36 was late.

| Column | Type | Meaning |
|---|---|---|
| `loan_id` | string | Fannie Mae loan identifier |
| `release_month` | date | The release t this row describes |
| `acquisition_quarter` | string | Quarter Fannie Mae acquired the loan, e.g. `2019Q1` (lineage, not a model input) |
| `property_state` | string | Two-letter state code |
| `msa` | string | Metro area code; `00000` = non-metro |
| `credit_score` | int | The lower of the borrower and co-borrower scores |
| `has_co_borrower` | bool | A co-borrower score exists |
| `num_borrowers` | int | Number of borrowers |
| `orig_ltv` | int | Loan-to-value at origination, % |
| `orig_cltv` | int | Combined loan-to-value, % |
| `dti` | int | Debt-to-income, % |
| `orig_interest_rate` | decimal | Rate at origination, % |
| `orig_upb` | decimal | Original balance, $ |
| `orig_loan_term` | int | Term in months |
| `loan_purpose` | code | Purchase or refinance type |
| `occupancy_status` | code | Principal, second home, investor |
| `property_type` | code | Single-family, condo, … |
| `num_units` | int | 1–4 units (kept for the app; not a model input, model.md 4.7) |
| `first_time_homebuyer` | code | Y/N |
| `channel` | code | Retail, Correspondent, Broker |
| `special_eligibility` | code | Program such as HomeReady; null = none |
| `mi_pct` | decimal | Mortgage-insurance coverage, %; 0 when blank in the source |
| `high_balance` | bool | High-balance loan |
| `amortization_type` | code | FRM or ARM (kept for the app; not a model input) |
| `prepayment_penalty` | code | Y/N (kept for the app; not a model input) |
| `months_delinquent_now` | int | Payments behind at t (0 = current) |
| `late_months_6m` | int | Months 30+ days late in t−5 … t |
| `late_months_12m` | int | Months 30+ days late in t−11 … t |
| `ever_late_3y` | bool | Any late month in the 36-month window |
| `months_since_last_late` | int | Months since the last late month (0 = late now); 36 = never in the window |
| `in_forbearance_now` | bool | `borrower_assistance = 'F'` at t |
| `forbearance_6m` | bool | In forbearance in any of t−5 … t |
| `ever_forbearance_3y` | bool | In forbearance in the 36-month window |
| `months_since_forbearance` | int | Months since last forbearance month; 36 = never in the window |
| `modified` | bool | Loan modified as of t |
| `loan_age` | int | Months since origination |
| `current_interest_rate` | decimal | Rate at t, % |
| `rate_change` | decimal | `current_interest_rate` − `orig_interest_rate` |
| `current_upb` | decimal | Balance at t, $ |
| `consec_late` | int | Months late in a row at t: months since the last current month (field 40 = 0) when 30+ days late at t, capped at 36; 0 when current |
| `worst_dq_12m` | int | Highest field 40 in t−11 … t, capped at 6; 0 when never late |
| `cures_36m` | int | Months in t−35 … t that are current right after a record 30+ days late (the record before t−35 is t−36) |
| `forb_months_12m` | int | Months with `borrower_assistance = 'F'` in t−11 … t |
| `servicer` | string | `servicer_name` at t (field 6); null when blank |

### `gold/loan_outcomes`

The 12-month outcome of every loan in the t′ snapshot, recomputed at each later release while the window is open. The window closes with the data, not with the loan: an exited loan stops reporting, but its outcome still becomes `complete` when the data horizon passes t′+12.

| Column | Type | Meaning |
|---|---|---|
| `loan_id` | string | Fannie Mae loan identifier |
| `release_month` | date | The snapshot release t′ the outcome belongs to |
| `default_next_12m` | bool | Defaulted in t′+1 … t′+12 (the model's label); false-so-far while the window is open |
| `default_month` | date | First default month in the window; null if none |
| `outcome` | string | `defaulted`, `prepaid`, `other_exit` or `active` |
| `outcome_month` | date | Month of the default or exit; null while `active` |
| `months_observed` | int | Window months visible so far: min(months from t′ to the data horizon, 12) |
| `outcome_status` | string | `so_far` while `months_observed` < 12, `complete` after |
| `updated_release` | date | The release whose run last refreshed this row |

**Differs from the proposal:**

| Proposal | As built | Why |
|---|---|---|
| `num_units` a model input | Kept in `loan_snapshots`, dropped from the model inputs; `amortization_type` and `prepayment_penalty` kept the same way | model.md 4.7 ([#66](https://github.com/codeofduty3/loansight/pull/66)): near-constant fields hurt more than help, but the loan page still shows them |
| Outcomes written once | `loan_outcomes` for t′ is refreshed by the next four releases' runs, with `months_observed`, `outcome_status` and `updated_release` saying how much of the window has been seen | A 12-month window takes four quarterly releases to close; the app and fairness report need honest `so_far` labels in between |

## Serving file

**Schema defined (S2); `export_serving` built (D7, Dec 14 2026) — it runs at the end of each `fannie_release` run and of the risk backfill, and the first real file came from the backfill: `serving/2026-06/loansight.duckdb`, 1.52 GB, 18 releases (2022-03 to 2026-06), written by `risk-backfill-4` on Dec 15 2026.** The tables and columns below are defined in [`common/loansight_common/schemas.py`](../common/loansight_common/schemas.py) (`SERVING_TABLES`), and `check_duckdb` checks a serving file against them: every table and column present with its type, no nulls where a column can't be null, only the allowed values, and unique keys. `check_serving` runs that check on the file `serving/current.json` points to, after checking the pointer and the file's size and SHA-256. The fixture ([`tests/fixtures/`](../tests/fixtures/README.md), built by `make fixture` from real loans and kept in the DVC remote, not Git; `make fixture-pull` downloads it) and the real file go through the same check. `export_serving` writes one DuckDB file, `serving/{release}/loansight.duckdb`, at the end of each release run: it copies or derives the eleven tables from gold and silver with DuckDB reading the parquet straight from S3, checks the file with `check_duckdb`, uploads it, then writes `serving/current.json` last and a record under `bronze/_manifests/serving/`. The SQL that derives the five serving-only tables (`listed_loans`, `loan_history`, `portfolio_summary`, `code_labels`, `loan_index`) is one definition in [`common/loansight_common/serving_sql.py`](../common/loansight_common/serving_sql.py), used by the export. The API instance downloads the file, and every app page reads from it. It holds only what the pages need, for every served release (March 2022 to the live release): the payment-trouble list, the loans on it, and summary tables: 1.52 GB for 18 releases (Dec 15 2026), growing about 85 MB with each release. Every other active loan stays in the gold tables in S3, which the API reads directly when it has to (1–3 seconds). On Dec 17, 2026, `portfolio_summary` gained a `servicer` column in its key, so the file built on Dec 15 lacks it: the Portfolio page's servicer grouping returns an error until the file is rebuilt (the next release run or a risk backfill runs `export_serving`). The design is [proposal 5.4, "Serving tables"](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-4-data-processing.md#gold-table-design) and [5.5](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-5-llm-integration.md#what-data-the-agents-can-see). This section lists every column on its own row, and the changes made since the proposal.

Not in the serving file: `hmda_context` itself (fairness only, never next to a loan row; its per-release metro rates are in `metro_denials`) and review decisions (SQLite on the API instance, which the agents can't read).

Types, and the DuckDB type each is stored as: `string` (`VARCHAR`), `code` (a Fannie Mae code, shown as text through `code_labels`; `VARCHAR`), `int` (`BIGINT`), `decimal` (`DOUBLE`), `bool` (`BOOLEAN`), `date` (a month, stored as its first day; `DATE`) and `timestamp` (UTC; `TIMESTAMP WITH TIME ZONE`). Lists are `DATE[]`, `VARCHAR[]` and `BIGINT[]`; `top_drivers` is `STRUCT(feature VARCHAR, contribution DOUBLE)[]`.

### Tables

| Table | One row per | Built how | App use |
|---|---|---|---|
| `watchlist` | payment-trouble loan × release | Copied from gold | The payment-trouble list and each tier's review queue; the Releases and model page's queue results are built from it in `queue_results` |
| `list_movement` | release × status at the previous release × status now | Copied from gold | Movement table on the payment-trouble page |
| `loan_flags` | loan × release, payment-trouble loans only | Copied from gold (only rows with `payment_trouble` true) | Why a loan is flagged |
| `fairness_report` | release × scope (the list or the review queues) × group | Copied from gold | Fairness page |
| `metro_denials` | release × HMDA metro | Built from `gold/hmda_context` for the HMDA year each release uses (the year before its year, or the fallback): the counts and denial rates per metro, without the loan-level link | Fairness page, the metro table, through `/fairness/metros` |
| `model_registry` | retrain | Copied from gold | Releases and model page |
| `design_check` | population × model × replayed release × tier | Copied from gold | Releases and model page: the rule-0 card, through `/model/design-check` |
| `queue_results` | release × tier | Built from `watchlist` and `listed_loans` by `queue_results_sql` at export | Releases and model page, through `/model/queue-results`: each order's defaults in the tier's first 50, counted once per release instead of per request |
| `listed_loans` | payment-trouble loan × release | Built from gold | Loan detail; `default_next_12m`, which `queue_results` is built from |
| `typical_values` | release × numeric feature of `listed_loans` | Built from `listed_loans` by `typical_values_sql` at export | The Risk Explainer's typical range for each driver: `n` loans with a value, and the 25th, median and 75th percentile (features with at least 2 loans) |
| `loan_history` | loan × month | Built from silver | 36-month payment chart |
| `portfolio_summary` | release × acquisition year × state × metro × servicer | Built from gold | Portfolio dashboard |
| `code_labels` | field × code | Built by `export_serving` | Text for every code |
| `loan_index` | loan (every loan acquired from 2019 Q1 on, about 15 million) | Built from gold | Find a loan; confirmed-loans page |

### Tables copied from gold

Their columns are defined in `schemas.py` (`GOLD_TABLES`), from [proposal 5.4, "Gold table design"](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-4-data-processing.md#gold-table-design); the [Gold tables](#gold-tables) section describes the ones the pipeline writes so far. [`design_check`](#design_check) has its columns below, since no gold section lists them.

### Where it differs from the proposal

Changes to the gold tables the serving file copies, and to the tables built for it. Every column name and type is in `schemas.py`.

| Proposal | As built | Why |
|---|---|---|
| Two lists: `watchlist` keyed by loan × release × `list` (`trouble`, `hidden`); `loan_scores` for loans with a clean payment record, with `scorer`, `risk_points`, `rank_in_clean`, `percentile`; `portfolio_summary.hidden_loans` | One list (`SCHEMA_VERSION` 2). `watchlist` is one row per payment-trouble loan with `rank_in_tier` and `order_source` (`rule` or `model`) for its tier, and `previous_tier` in place of `previous_list`; `change_since_previous` loses `switched_list`. `loan_scores` scores the payment-trouble loans, with `rank_in_tier` by probability. `listed_loans` loses `scorer`. No `hidden_loans`; `pd_p50`–`pd_p99` describe the payment-trouble loans | The design change of Dec 11, 2026 ([model.md Section 1](model.md#1-what-this-spec-covers)): the hidden-risk list is dropped, and a model trained on payment-trouble loans orders a tier when its order check beats the rule order. Kept out: no model means no probability, so `pd_calibrated` is null until a model has scored the release |
| `watchlist` has one rank within the list | Also `rule_rank_in_tier`, the place in the tier under the r2 rule order in every tier (`SCHEMA_VERSION` 4) | A model-ordered tier's rule queue can't be rebuilt from the served data otherwise; the Releases and model page counts the rule's and the model's first 50 in every tier (R4, Dec 14, 2026), through `/model/queue-results`. The model's first 50 are ranked from `pd_calibrated` (ties by `loan_id`, as `loan_scores.rank_in_tier`), so no model rank is served |
| `watchlist` has `in_review_queue` and `queue_rank` | Neither column ([#67](https://github.com/codeofduty3/loansight/pull/67)). The API builds the review queue on each request: in each tier, the 50 loans with the lowest `rank_in_tier` and no review for the release in SQLite | The queue refills as analysts review loans, and the reviews live in SQLite, not in the serving file |
| Paired columns on one row: `watchlist` `previous_list`, `previous_rank` (now `previous_tier`, `previous_rank`); `model_registry` `train_rows`, `train_loans`, `calib_a`, `calib_b`, `calib_mean_pred`, `calib_actual`; `fairness_report` `release_month`, `list` (now `scope`), `active_loans`, `flagged_loans`, `mean_pd`, `actual_rate`; every table's `loan_id`, `release_month` | One column each, with its own type and meaning | A row holding two names read like one column with two values |
| `model_registry` has no uncalibrated mean | Adds `calib_mean_pred_raw`, the mean predicted probability on the held-out release before calibration ([#69](https://github.com/codeofduty3/loansight/pull/69)) | Shows how much calibration moved the predictions |
| `model_registry.decision`: `promoted`, `kept_current` or `fallback_risk_points`, "with the reason" | Two columns: `decision` (`promoted` or `kept_current`) and `decision_reason` | One value per column, as in `ModelVersion` in [`openapi.yaml`](api/openapi.yaml). No risk-points fallback: a tier whose order check doesn't pick the model uses the rule order |
| `model_registry` champion check on the top 0.5% of clean-record loans (`holdout_top_rate_model`, `_current`, `_points`) | `holdout_top_defaults_model` and `holdout_top_defaults_current`: defaults in the top 10% of tiers 1, 2 and 4 on the held-out release; `holdout_top_defaults_current` is null when no model is in use yet. Adds `order_defaults_model` and `order_defaults_rule`, the order check's defaults in the first 50 of each tier | [model.md 7.2](model.md#72-retraining-each-release-walk-forward), steps 4 and 5 |
| `fairness_report` per list | Per `scope`: `list` (every payment-trouble loan) or `queue` (the first 50 of each tier by `rank_in_tier`, before any review); `mean_pd` and `actual_rate` for both | [model.md Section 8](model.md#8-evaluation-and-decision-rules-planned) reports fairness for the list and the queues |
| `portfolio_summary` keyed by release × acquisition year × state × metro | Adds `servicer` to the key and the table (`Not reported` for a blank field 6). The Portfolio page's By group table can group by it, with active loans, list counts and default rates per servicer, and a Servicer filter at the top narrows the cards, charts and table to one servicer (`/portfolio/summary?servicer=`) (Dec 17, 2026) | Servicer was only in `loan_snapshots` and `listed_loans` before, so the Portfolio page could not group by it. The file built Dec 15 has no such column, so it needs a rebuild before this grouping works |
| `list_movement` keyed by release × status at the previous release × status now | Adds `servicer` to the key: the servicer at this release, or at the previous one for a loan that left the book (`Not reported` for a blank field 6). `/watchlist/movement` and the payment-trouble page's movement counts take a `servicer` filter (Dec 17, 2026) | The movement table had no servicer, so the page's servicer filter could not narrow its counts. The served file has to be rebuilt for this, and the Dec 15 file has no such column |
| `fairness_report.group_type` is `state` or `hmda_band`; no recall | `group_type` is `state`, `hmda_minority` or `hmda_age62`; `group_value` for the HMDA groups is `above_median` or `at_or_below_median`; adds `recall`, null until outcomes are complete | Two HMDA groups (minority share and share 62 or older, from D6), split at the median metro share, and recall shows misses as well as false alarms ([`evaluation.md`](evaluation.md)) |
| `loan_snapshots` columns as listed | Adds `amortization_type` and `prepayment_penalty` (codes); origination fields Fannie Mae can leave blank (`credit_score`, `num_borrowers`, `orig_ltv`, `orig_cltv`, `dti`, `first_time_homebuyer`, `special_eligibility`) and `current_upb` can be null | [`docs/model.md` 4.7](model.md#47-not-used-kept-in-gold-left-out-of-the-model) keeps the two codes for loan detail; blanks in the source stay null rather than a made-up value. `loan_snapshots` is gold only; its columns reach the app through `listed_loans` |
| `loan_history` `months_delinquent` and `current_interest_rate` always set | Null in the month the loan leaves the book | Fannie Mae reports no delinquency status (`XX`) or rate in the exit month |
| Not in the proposal: the API counts the queue results on each request, from `watchlist` and `listed_loans` (`SCHEMA_VERSION` 5) | `queue_results`, one row per release and tier, built at export by `queue_results_sql` (`SCHEMA_VERSION` 6). The API reads it, so the page doesn't count every loan on each view | The count over every loan on the list took about 16 seconds on staging, past the app's 15-second timeout, so the page showed the "not responding" banner ([#37](https://github.com/codeofduty3/loansight/issues/37)) |
| The 14-release design check is a result in the docs; the serving file has no table for it | `design_check`, copied from gold (`SCHEMA_VERSION` 5), with the verdict recomputed from the rows by the API (`/model/design-check`) | The Releases and model page shows rule 0's verdict from the served rows, so the number on the page is the one the rows give ([#37](https://github.com/codeofduty3/loansight/issues/37)) |
| `serving/current.json` points at the live serving file and lists the served releases; its fields aren't given | The fields in the serving pointers ([above](#serving-pointers)) below; `served_releases` may have gaps | The API needs the file's hash and releases before it opens it; gaps let the fixture serve a release with complete outcomes |

### `design_check`

Decision rule 0 ([model.md 8](model.md#8-evaluation-and-decision-rules-planned)), copied from `gold/design_check`: one row per population, model specification, replayed release and tier, comparing the tier's review queue under the order the order check chose with its first loans by the r2 rule order. `design_check.replay` (R4) writes the gold rows; `export_serving` (D7, not built yet) copies them, so the real file has none until then. The fixture holds R4's 112 rows on the loans outside the sample (`risk/analysis/design_check_full/design_check.csv`, run 2026-12-14). The API recomputes the verdict and its interval from these rows ([`/model/design-check`](api/openapi.yaml)); no verdict is stored.

| Column | Type | Meaning |
|---|---|---|
| `population` | string | Loans replayed: `sample` (the 20% development sample, the dry run) or `outside_sample` (every loan outside it, the confirmation) |
| `model_name` | string | Model specification replayed, for example `L43` |
| `release_month` | date | The replayed release |
| `tier` | int | Tier 1–4 |
| `model_version` | string | Model in use at the release after its champion check, for example `2022-03_r1` |
| `train_includes_2020` | bool | Whether that model's eight training releases include a 2020 release |
| `order_source` | string | Order the order check chose for the tier at the release: `rule` or `model` |
| `trouble_loans` | int | Payment-trouble loans in the tier |
| `defaults` | int | Of those, defaulted in the next 12 months |
| `queue_size` | int | Loans in each queue compared (50 on full data) |
| `defaults_rule` | int | Defaults in the tier's first `queue_size` by the r2 rule order |
| `defaults_model` | int | Defaults in the tier's first `queue_size` by the model in use |
| `defaults_chosen` | int | Defaults in the tier's first `queue_size` by the chosen order |
| `only_chosen_loans` | int | Loans in the chosen queue but not the rule's (as many are in the rule's only) |
| `only_chosen_defaults` | int | Defaults among the loans in the chosen queue only |
| `only_rule_defaults` | int | Defaults among the loans in the rule's queue only |
| `run_at` | timestamp | When the check ran, UTC |
| `code_commit` | string | Git commit of the check's code |

### `typical_values`

The Risk Explainer's typical value of each numeric column of `listed_loans` at each release: the loans on the list with a value for the feature, and the 25th percentile, median and 75th percentile over them. One row per release and feature; a feature with fewer than 2 loans at a release has no row. Built by `typical_values_sql` ([`serving_sql.py`](../common/loansight_common/serving_sql.py)), one feature per query, so each aggregate stays within the DuckDB memory limit.

| Column | Type | Meaning |
|---|---|---|
| `release_month` | date | The release |
| `feature` | string | A numeric column of `listed_loans`, not `tier` or `pd_calibrated` |
| `n` | int | Loans on the list at the release with a value for the feature (at least 2) |
| `p25` | decimal | 25th percentile over those loans |
| `median` | decimal | Median over those loans |
| `p75` | decimal | 75th percentile over those loans |

Added with a `SCHEMA_VERSION` bump to 8. The API refuses a serving file whose pointer says any other version, so the live file must be rebuilt by `export_serving` with this code before the API serves again.

`list_movement` gained `servicer` (#201, the servicer filter on the payment-trouble page) with a `SCHEMA_VERSION` bump to 9. That change was first merged without the bump, so a pipeline image built before it still wrote version 8 files that passed the check; the bump makes that version mismatch a refusal instead of a 500 on `/watchlist/movement`. The live file must be rebuilt by `export_serving` with this code. CI guards this: `common/tests/serving_schema_fingerprint.json` records a hash of every serving table's columns, types and nullability for the current `SCHEMA_VERSION`, and `test_serving_schema_change_bumps_schema_version` fails when the tables change without a bump, or when the bump is made without re-recording the hash.

### `listed_loans`

One row per loan on the payment-trouble list at each served release: everything the loan-detail page shows, so a page view reads one row instead of joining four gold tables.

| Column | Type | Meaning |
|---|---|---|
| `loan_id` | string | Fannie Mae loan identifier |
| `release_month` | date | Release the row describes |
| _every other `loan_snapshots` column_ | as in `loan_snapshots` | The loan's details and payment behavior at the release, for example `credit_score`, `dti`, `property_state`, `months_delinquent_now` |
| `r1_30dpd` | bool | 30+ days late now (from `loan_flags`) |
| `r2_60dpd` | bool | 60+ days late now |
| `r3_late_12m` | bool | 30+ days late in any of the last 12 months, including now |
| `r4_forbearance_6m` | bool | In forbearance now or in any of the last 6 months |
| `payment_trouble` | bool | Rule R9 fired: true for every row |
| `tier` | int | 1–4 |
| `tier_reason` | string | Why the loan is in its tier, in plain words |
| `pd_calibrated` | decimal | Probability of default in the next 12 months; null when no model scored the release |
| `top_drivers` | list of (feature, contribution) | The three largest coefficient × standardized value terms among those that vary within the loan's tier, so a term the same for every loan in the tier (for example `tier` in tier 1, `since_late` in tiers 1 and 2) is never a driver there; fewer than three when the tier has fewer varying terms. Positive raises the probability. Null when no model scored the release. Ranked this way from `SCHEMA_VERSION` 7 (#172); before, the top three included those terms |
| `default_next_12m` | bool | Defaulted within 12 months of the release; null for the live release |
| `outcome` | string | `defaulted`, `prepaid`, `other_exit` or `active` (from `loan_outcomes`); `active` for the live release, which has no `loan_outcomes` partition |
| `outcome_status` | string | `so_far` while the 12-month window is open, `complete` after; `so_far` for the live release |

### `loan_history`

The monthly payment record behind the loan page's chart, which shows the 36 months before the release being viewed. For every loan on the list at any served release, it holds one row per month, from 36 months before the loan was first listed up to the latest release. A loan listed in several releases keeps one copy of its history, and each release's chart reads its own 36 months from it.

| Column | Type | Meaning |
|---|---|---|
| `loan_id` | string | Fannie Mae loan identifier |
| `month` | date | Reporting month |
| `months_delinquent` | int | Payments behind that month (0 = current), field 40; null in the month the loan leaves the book |
| `in_forbearance` | bool | In forbearance that month (field 102 = `F`); false when field 102 is empty (2019 to early 2020), as gold reads it |
| `modified` | bool | Loan modified as of that month (field 42 = `Y`) |
| `current_upb` | decimal | Unpaid balance that month, $ |
| `current_interest_rate` | decimal | Interest rate that month, %; null in the month the loan leaves the book |

### `portfolio_summary`

Pre-computed counts for the portfolio dashboard, so it never adds up millions of loan rows on a request. One row per release × acquisition year × state × metro × servicer; the app sums rows for any coarser view. Servicer is field 6, the servicer name Fannie Mae reports; a loan with a blank field 6 is in the group `Not reported`.

| Column | Type | Meaning |
|---|---|---|
| `release_month` | date | Release |
| `acquisition_year` | int | Year Fannie Mae acquired the loans |
| `property_state` | string | Two-letter state code |
| `msa` | string | Metro area code (`00000` if none) |
| `servicer` | string | Servicer name in the release month (field 6); `Not reported` when blank |
| `active_loans` | int | Active loans in the group at the release |
| `total_upb` | decimal | Their total unpaid balance, $ |
| `trouble_loans` | int | Loans on the payment-trouble list |
| `loans_by_tier` | list of 4 ints | Payment-trouble loans in tiers 1, 2, 3 and 4, in that order |
| `defaults_next_12m` | int | Loans that defaulted within 12 months of the release; so far for open windows, null for the live release |
| `default_rate` | decimal | `defaults_next_12m` / `active_loans`; null for the live release |
| `outcome_status` | string | `so_far` or `complete`; `so_far` for the live release |
| `pd_p50` | decimal | Median `pd_calibrated` of the group's payment-trouble loans; null when there are none or no model scored the release |
| `pd_p90` | decimal | 90th percentile of the same |
| `pd_p99` | decimal | 99th percentile of the same |

### `code_labels`

| Column | Type | Meaning |
|---|---|---|
| `field` | string | Column the code belongs to, for example `loan_purpose` |
| `code` | string | Fannie Mae code, for example `C` |
| `label` | string | Text the app shows, for example "Cash-out refinance" |

### `loan_index`

Every loan acquired from 2019 Q1 on, about 15 million rows and 0.2 GB. Find a loan uses it to go straight to the right gold partition, or to say the loan has left the book or never existed. The confirmed-loans page (`GET /reviews`) uses `final_outcome` to show whether a confirmed loan went on to default.

| Column | Type | Meaning |
|---|---|---|
| `loan_id` | string | Fannie Mae loan identifier |
| `acquisition_quarter` | string | Quarter Fannie Mae acquired the loan, for example `2019Q1` |
| `first_release` | date | First release where the loan is in `loan_snapshots` |
| `last_release` | date | Last release where the loan is in `loan_snapshots` |
| `final_outcome` | string | `active`, `defaulted`, `prepaid` or `other_exit`, as of the latest data |
| `outcome_month` | date | Month of the default or exit; null while `active` |

### Serving pointers

Each pointer says which serving file is live and is written last, after the file is uploaded, so a failed run leaves its API on the previous release. There are three kinds, all `ServingPointer` in `schemas.py`, and each names a file by a `path` relative to the bucket root:

| Key | Written by | Read by |
|---|---|---|
| `serving/{release}/pointer.json` | `export_serving`, for every build | `promote_serving` (the release's pointer, to copy) |
| `serving/staging.json` | `export_serving`, for every build | Staging's API: it follows the newest build |
| `serving/production.json` | `promote_serving` only | Production's API: it serves only a promoted release |

`serving/current.json` is the pointer before this split. The pipeline no longer writes it; delete it once both environments are on their own pointers. The API reads its pointer every 15 minutes, and right after a write when the matching reload URL is set (`API_RELOAD_URL` for staging, `API_RELOAD_PRODUCTION_URL` for production; `POST /serving/reload`). A pointer that breaks any rule below is rejected.

| Field | Type | Meaning |
|---|---|---|
| `schema_version` | int | `SCHEMA_VERSION` in `schemas.py` when the file was built (now 7: version 2 was the one-list contract, 3 added the five `L_trouble_v2` snapshot columns to `listed_loans`, 4 added `watchlist.rule_rank_in_tier`, 5 added `design_check`, 6 added `queue_results`, built at export (#159), 7 changed what `top_drivers` ranks (#172)); the API refuses any other |
| `live_release` | string | The live release, `YYYY-MM` |
| `served_releases` | list of strings | Every release in the file, oldest first with no repeats, ending with `live_release`. The real file serves every quarter from `2022-03`; gaps are allowed so the fixture can serve three releases that include one with complete outcomes |
| `path` | string | The serving file, relative to the folder that holds `serving/` (the bucket root in S3, `tests/fixtures/` for the fixture), for example `serving/2026-06/loansight.duckdb` |
| `sha256` | string | SHA-256 of the serving file, lowercase hex, so the API can check its download |
| `size_bytes` | int | Size of the serving file in bytes |
| `model_version` | string | Model in use at the live release (`model_registry.model_version`) |
| `built_at` | timestamp | When `export_serving` finished, ISO 8601 with a time zone |

```json
{
  "schema_version": 7,
  "live_release": "2026-06",
  "served_releases": ["2025-12", "2026-03", "2026-06"],
  "path": "serving/2026-06/loansight.duckdb",
  "sha256": "<64 hex characters>",
  "size_bytes": 1500000000,
  "model_version": "2026-06_r1",
  "built_at": "2026-07-02T06:14:00+00:00"
}
```

The values in this example are illustrations, not a real run.

## Data-quality checks

Every check that can stop a run, in the order it runs. A failed check leaves the live tables untouched: silver and gold are written to a temporary path and swapped in only after their checks pass. Each Spark job exits with a distinct code (2 layout, 4 reconcile, 5 data quality) and writes the reason to its metrics file, which the DAG copies into the release manifest.

| Check | Layer | What it tests | Fails the run? | Result written to |
|---|---|---|---|---|
| `gate_layout` | Bronze → silver | Every data row's field count matches a registered layout in `layouts.yaml`, streamed from the zip before anything is extracted | Yes (exit 2) | the quarter's entry in `manifests/{release}.json` |
| `reconcile_months` | Silver | Every already-loaded month still matches silver: per-month row counts and order-independent fingerprints (sum of `xxhash64` over the typed row). Appends only new months; past-row changes ≤ 1% rewrite the quarter; a bigger change, a vanished month, or an active loan disappearing without a `zero_balance_code` stops the run | Yes (exit 4) | `silver/_state/fannie_mae/{yyyyQq}.json` and the manifest |
| `dq_silver` | Silver | Written row count matches the file, one row per loan-month, nulls under their limits (`credit_score_borrower`, `dti` ≤ 1%), values in range (credit score 300–850, LTV 1–200, DTI 0–65, rate 0–15%, UPB > 0; ranges from notebook 02). Exception: Fannie Mae withholds borrower credit score for the newest acquisitions (release 2026Q2: 100% null for 2026Q2 loans, 38% for 2026Q1, under 1% from 2025Q4 back), so the credit-score null limit only applies to quarters at least two quarters older than their release | Yes (exit 5) | the quarter's silver section in the manifest |
| HMDA checks | Bronze | Required LAR columns present (exit 2); rows > 0 and every row's `activity_year` matches the requested year (exit 3) | Yes | `bronze/_manifests/hmda/{y}.json` |
| `hmda_clean` checks | Silver | Required columns present (exit 2); rows remain after the universe filters, every row's year matches, no null `msa` (exit 5); written rows match the kept count (exit 4) | Yes | `bronze/_manifests/hmda_context/{y}.json` |
| `hmda_context` checks | Gold | Metros > 0; per-metro counts add up (`originations` + `denials` ≤ `applications`, metro counts + outside-metro = silver rows) and every share is in [0, 1]; when at least 3 metros have a share, each band (`low` / `middle` / `high`) is non-empty | Yes (exit 5) | `bronze/_manifests/hmda_context/{y}.json` |
| `dq_gold` | Gold | No duplicate `loan_id` in the snapshot; then a deterministic sample of written rows (default 200, `--sample-n`) is recomputed with the `common/` functions from silver months ≤ t and must match every column exactly — one check proving both the point-in-time rule and that the Spark mirror matches the shared definition | Yes (exit 5) | `_gold_{t}.json` metrics, read by `record_gold` / `record_gold_auto` (into the manifest when the rest of #19 wires risk and export) |

## Corrections and layout changes

Fannie Mae rewrites every quarterly file at each release, so the pipeline re-downloads each quarter and must decide what changed. The quiet case (only new months appended) is the normal path; everything else is either handled automatically and recorded, or stops for a person. No production correction has happened yet (first live release watched: `r-2026Q2`); each behavior below is replayed in [`../pipeline/tests/test_silver_fannie.py`](../pipeline/tests/test_silver_fannie.py) and [`test_gold_fannie.py`](../pipeline/tests/test_gold_fannie.py).

| Change | How it's detected | What the pipeline does | Example |
|---|---|---|---|
| Only new months in the file | `reconcile_months` fingerprints match every past month | Appends the new months to `silver/fannie_performance`; origination is untouched | Every normal quarterly release |
| Past months restated, ≤ 1% of past rows | Fingerprint mismatch, changed-row count under the limit | Rewrites that quarter's silver from the new file (temporary path, then swap) and records `mode=rewrite` | `test_small_correction_rewrites_the_quarter` |
| Bigger restatement, a vanished month, or an active loan gone without a `zero_balance_code` | Same comparison | Stops the run (exit 4) with the reason in the manifest; a person decides | `test_too_many_changed_rows_stop_the_run` |
| Restated months change past labels | A person confirms the rewrite was right, then reruns gold | `--corrected-releases 2024-03,2024-06` on `gold_fannie_mae.py` rebuilds those releases' `loan_outcomes` on top of the usual four | — |
| A field added to silver (`layouts.yaml` gains a column, as `servicer_name` did) | The quarter's `_state` file lists different `columns` from the layout's, or none (states written before Dec 11, 2026) | Rewrites the whole quarter from the file and records `mode=relayout`; every past month must still be in the file. Gold refuses to run while any quarter lacks the column, so rebuild every quarter's silver first (the D5 backfill, both steps) | `test_new_layout_column_rewrites_the_quarter` |
| New file layout (field count changes) | `gate_layout` finds rows whose field count matches no registered layout | Stops before anything is extracted, until the new layout is mapped in `layouts.yaml` | The registered `114-glossary-2026-11` layout maps the November 2026 glossary's 118 positions |
| HMDA republishes a year | The year's aggregation fingerprint changes | The year loads again under a new `version={v}`; the old version stays in bronze | — |

## HMDA context

`gold/hmda_context/hmda_year={y}` has one row per metro × HMDA year, for the fairness check only. It is never joined to a loan row and is not in the serving file. [`gold_hmda.py`](../pipeline/spark_jobs/gold_hmda.py) aggregates it from `silver/hmda_clean` (applications outside any metro, `msa` 99999, are left out), and it is THE definition of the fairness context: the serving fixture reads this table instead of recomputing it ([`tests/fixtures/build_fixture.py`](../tests/fixtures/build_fixture.py), which replaced the S2 stopgap `pull_hmda.py` in D6). Coverage is the bronze download's `HMDA_STATES` (default: the 50 states and DC), so territory metros are not in the table and get no band — San Juan, PR (41980) is the one such metro in the fixture, and the stopgap pulled Puerto Rico too, so bands computed before D6 can differ. Each year's checks and band cuts are recorded in `bronze/_manifests/hmda_context/{y}.json`.

**Metro codes changed in 2025 (found in S2, 2026-12-10).** Fannie Mae's `msa` (field 32) moved to the 2023 OMB delineations during the second half of 2025, one metro at a time. Cleveland 17460 became 17410 in September 2025, and Atlanta 12060 split into 12054 and 31924 in December 2025. In the 20% sample, 53 old codes changed and 5 became `00000`. HMDA 2024 and later use the new codes, so a release before the change needs a map from old codes to new ones before it can join `hmda_context`. The fixture builds that map from loans seen under both codes ([`tests/fixtures/README.md`](../tests/fixtures/README.md#metro-codes-changed-in-2025)). `portfolio_summary` and `fairness_report` rows for a metro also change code between releases.

| Column | Type | Meaning |
|---|---|---|
| `msa` | string | Metro code (key, with `hmda_year`) |
| `hmda_year` | int | HMDA activity year (key; partition) |
| `applications` | int | Conventional home-purchase and refinance applications (`action_taken` 1–5) |
| `originations` | int | Of those, originated (`action_taken` 1) |
| `denials` | int | Of those, denied (`action_taken` 3) |
| `denial_rate` | decimal | `denials` / `applications` (shown for context; not a band) |
| `race_known` | int | Applications whose `derived_race` is not `Race Not Available` or `Free Form Text Only` |
| `minority` | int | Of the applications with a known race: `derived_ethnicity` `Hispanic or Latino`, or any race other than `White` (`Joint` counts). Counting only known races keeps `minority_share` within [0, 1] (the S2 stopgap also counted Hispanic applications with no race, which pushed a few heavily Hispanic metros past 1) |
| `minority_share` | decimal | `minority` / `race_known`; null when no application has a known race |
| `minority_band` | string | `low`, `middle` or `high`: thirds of the year's metros by `minority_share`, split at the exact 1/3 and 2/3 percentiles; null when the share is null |
| `age_known` | int | Applications with a known age (`applicant_age_above_62` is `Yes` or `No`; `8888` / `NA` are left out) |
| `age62` | int | Applications with `applicant_age_above_62 = 'Yes'` |
| `age62_share` | decimal | `age62` / `age_known`; null when no application has a known age |
| `age62_band` | string | `low`, `middle` or `high`: thirds of metros by `age62_share` in that year, like `minority_band` |
| `minority_denials` | int | Of the applications from minority applicants (`minority`), those denied (`action_taken` = 3) |
| `minority_denial_rate` | decimal | `minority_denials` / `minority`; null when the metro has no minority application |
| `age62_denials` | int | Of the applications from applicants 62 or older (`age62`), those denied (`action_taken` = 3) |
| `age62_denial_rate` | decimal | `age62_denials` / `age62`; null when the metro has no application from an applicant 62 or older |

The count columns (`race_known`, `minority`, `age_known`, `age62`) stay in the table so a reader can re-derive any share, and so the fixture can band an old Fannie Mae metro code by adding its new metros' counts together ([Metro codes changed in 2025](#hmda-context)).

**Differs from proposal 5.4:** the age columns and the four count columns are new (the proposal's table had only the shares and bands). 62 is the age Regulation B (ECOA) uses for "elderly" applicants, and HMDA records it as its own yes/no field, so `silver/hmda_clean` keeps `applicant_age_above_62`. It comes from the full HMDA application file: the Data Browser aggregations endpoint splits age only into bands (`ageapplicant`: 55–64, 65–74 and so on) that don't break at 62. The CSV endpoint takes at most two filters per request (checked 2026-12-10).
