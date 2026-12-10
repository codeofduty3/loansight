# Data

**Owner:** Julio · **Written in issues:** D1–D6 · **Status:** stub, filled in as the work lands

Where the data comes from, how it moves through bronze, silver and gold, and the checks that stop a bad run.

> Design reference: [proposal 05-4-data-processing](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-4-data-processing.md) (frozen at the `proposal-submission` tag). Write this page as built: describe what the code does, and say where and why it differs from the proposal.

## Sources

_TODO (D4, #16): Every source the pipeline reads, and how it gets into bronze. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Source | What it is | How we get it | Refresh | Bronze path |
|---|---|---|---|---|
| _[Fannie Mae Single-Family Loan Performance]_ | _[Quarterly acquisition and monthly performance files]_ | _[Data Dynamics API, signed link per file]_ | _[Quarterly]_ | _[`bronze/fannie_mae/zip/{release}/`]_ |

## Bronze

_TODO (D4, #16): What bronze holds: raw files as received, before any typing. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Path | Contents | Written by | Format | Checks |
|---|---|---|---|---|
| _[`bronze/fannie_mae/zip/{release}/{yyyyQq}.zip`]_ | _[One quarter's raw zip]_ | _[`fannie_release` (download step)]_ | _[zip]_ | _[Size and sha256 in the manifest]_ |

## Silver

_TODO (D4, #16): Each silver table: typed, cleaned and sorted, still one row per source record. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Table | One row per | Written by | Partitioned and sorted by | Columns |
|---|---|---|---|---|
| _[`silver/fannie_performance`]_ | _[Loan × month]_ | _[`fannie_release` (silver step)]_ | _[`acquisition_quarter`; `loan_id`, month]_ | _[Link to the column table below]_ |

## Gold tables

_TODO (D4, #16): Each gold table, then one column table per table (Column / Type / Meaning, one column per row). Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Table | One row per | Written by (task) | Reads | Owner |
|---|---|---|---|---|
| _[`gold/loan_snapshots`]_ | _[Active loan not in default × release]_ | _[`build_snapshot`]_ | _[`silver/fannie_performance`]_ | _[Julio]_ |

## Serving file

**Planned (S2 and D7, not built yet).** `export_serving` writes one DuckDB file, `loansight.duckdb`, at the end of each release run. The API instance downloads it, and every app page reads from it. It holds only what the pages need, for every served release (March 2022 to the live release): the lists, the loans on them, and summary tables, an estimated 1–2 GB. Every other active loan stays in the gold tables in S3, which the API reads directly when it has to (1–3 seconds). The design is [proposal 5.4, "Serving tables"](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-4-data-processing.md#gold-table-design) and [5.5](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-5-llm-integration.md#what-data-the-agents-can-see). This section lists every column on its own row, and the changes made since the proposal.

Not in the serving file: `hmda_context` (fairness only, never next to a loan row) and review decisions (SQLite on the API instance, which the agents can't read).

Types: `string`, `int`, `decimal`, `bool`, `date` (a month, stored as its first day) and `code` (a Fannie Mae code, shown as text through `code_labels`).

### Tables

| Table | One row per | Built how | App use |
|---|---|---|---|
| `watchlist` | loan × release × list | Copied from gold | Both lists |
| `list_movement` | release × status at the previous release × status now | Copied from gold | Movement table on the payment-trouble page |
| `loan_flags` | loan × release, payment-trouble loans only | Copied from gold (only rows with `payment_trouble` true) | Why a loan is flagged |
| `fairness_report` | release × list × group | Copied from gold | Fairness page |
| `model_registry` | retrain | Copied from gold | Releases and model page |
| `listed_loans` | loan × release, loans on either list | Built from gold | Loan detail |
| `loan_history` | loan × month | Built from silver | 36-month payment chart |
| `portfolio_summary` | release × acquisition year × state × metro | Built from gold | Portfolio dashboard |
| `code_labels` | field × code | Built by `export_serving` | Text for every code |
| `loan_index` | loan (every loan acquired from 2019 Q1 on, about 15 million) | Built from gold | Find a loan; confirmed-loans page |

### Tables copied from gold

Their columns are defined in [proposal 5.4, "Gold table design"](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-4-data-processing.md#gold-table-design) until the Gold tables section above is written. Changes since the proposal:

- **`watchlist`:** no `in_review_queue` or `queue_rank` columns ([#67](https://github.com/codeofduty3/loansight/pull/67)). The API builds the 50-loan review queue on each request from the hidden-list loans whose `change_since_previous` is `new` or `switched_list`, in `rank` order, minus loans already reviewed in SQLite. `previous_list` and `previous_rank` are two columns.
- **`model_registry`:** adds `calib_mean_pred_raw`, the mean predicted probability on the held-out release before calibration ([#69](https://github.com/codeofduty3/loansight/pull/69)). Paired columns in the proposal (`train_rows` and `train_loans`, `calib_a` and `calib_b`, `calib_mean_pred` and `calib_actual`) are separate columns.
- **`fairness_report`:** `group_type` is `state`, `hmda_minority` or `hmda_age62`, with recall reported alongside precision (S2, R5). `release_month` and `list`, `active_loans` and `flagged_loans`, and `mean_pd` and `actual_rate` are separate columns.

### `listed_loans`

One row per loan on either list at each served release: everything the loan-detail page shows, so a page view reads one row instead of joining four gold tables.

| Column | Type | Meaning |
|---|---|---|
| `loan_id` | string | Fannie Mae loan identifier |
| `release_month` | date | Release the row describes |
| _every other `loan_snapshots` column_ | as in `loan_snapshots` | The loan's details and payment behavior at the release, for example `credit_score`, `dti`, `property_state`, `months_delinquent_now` |
| `r1_30dpd` | bool | 30+ days late now (from `loan_flags`) |
| `r2_60dpd` | bool | 60+ days late now |
| `r3_late_12m` | bool | 30+ days late in any of the last 12 months, including now |
| `r4_forbearance_6m` | bool | In forbearance now or in any of the last 6 months |
| `payment_trouble` | bool | Rule R9 fired: true for the payment-trouble list, false for the hidden-risk list |
| `tier` | int | 1–4 for the payment-trouble list; null for the hidden-risk list |
| `tier_reason` | string | Why the loan is in its tier, in plain words; null for the hidden-risk list |
| `scorer` | string | `model`, or `risk_points` when the model lost the champion check; null for the payment-trouble list |
| `pd_calibrated` | decimal | Probability of default in the next 12 months; null for the payment-trouble list and when `scorer` is `risk_points` |
| `top_drivers` | list of (feature, contribution) | The three largest coefficient × standardized value terms; positive raises the probability. Null for the payment-trouble list |
| `default_next_12m` | bool | Defaulted within 12 months of the release; null for the live release |
| `outcome` | string | `defaulted`, `prepaid`, `other_exit` or `active` (from `loan_outcomes`) |
| `outcome_status` | string | `so_far` while the 12-month window is open, `complete` after |

### `loan_history`

The monthly payment record behind the loan page's chart, which shows the 36 months before the release being viewed. For every loan on either list at any served release, it holds one row per month, from 36 months before the loan was first listed up to the latest release. A loan listed in several releases keeps one copy of its history, and each release's chart reads its own 36 months from it.

| Column | Type | Meaning |
|---|---|---|
| `loan_id` | string | Fannie Mae loan identifier |
| `month` | date | Reporting month |
| `months_delinquent` | int | Payments behind that month (0 = current), field 40 |
| `in_forbearance` | bool | In forbearance that month (field 102 = `F`) |
| `modified` | bool | Loan modified as of that month (field 42 = `Y`) |
| `current_upb` | decimal | Unpaid balance that month, $ |
| `current_interest_rate` | decimal | Interest rate that month, % |

### `portfolio_summary`

Pre-computed counts for the portfolio dashboard, so it never adds up millions of loan rows on a request. One row per release × acquisition year × state × metro; the app sums rows for any coarser view.

| Column | Type | Meaning |
|---|---|---|
| `release_month` | date | Release |
| `acquisition_year` | int | Year Fannie Mae acquired the loans |
| `property_state` | string | Two-letter state code |
| `msa` | string | Metro area code (`00000` if none) |
| `active_loans` | int | Active loans in the group at the release |
| `total_upb` | decimal | Their total unpaid balance, $ |
| `trouble_loans` | int | Loans on the payment-trouble list |
| `hidden_loans` | int | Loans on the hidden-risk list |
| `loans_by_tier` | list of 4 ints | Payment-trouble loans in tiers 1, 2, 3 and 4, in that order |
| `defaults_next_12m` | int | Loans that defaulted within 12 months of the release; so far for open windows, null for the live release |
| `default_rate` | decimal | `defaults_next_12m` / `active_loans`; null for the live release |
| `outcome_status` | string | `so_far` or `complete` |
| `pd_p50` | decimal | Median `pd_calibrated` of the group's loans with clean payment records |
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

## Data-quality checks

_TODO (D4, #16): Every check that can stop a run, and where its result is recorded. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Check | Layer | What it tests | Fails the run? | Result written to |
|---|---|---|---|---|
| _[`gate_layout`]_ | _[Bronze → silver]_ | _[Field count and types match the layout]_ | _[Yes]_ | _[`manifests/latest.json`]_ |

## Corrections and layout changes

_TODO (D4, #16): What happens when Fannie Mae corrects past months or changes the file layout. Replace the example row with real rows. Format: [Writing a docs section](README.md#writing-a-docs-section)._

| Change | How it's detected | What the pipeline does | Example |
|---|---|---|---|
| _[A past month is restated]_ | _[`reconcile_months` row-count diff]_ | _[Rewrites the affected silver months and reruns `update_outcomes`]_ | _[2020Q2 restated in the 2024-12 release]_ |

## HMDA context

**Planned (D6, not built yet).** `gold/hmda_context` has one row per metro × HMDA year, for the fairness check only. It is never joined to a loan row and is not in the serving file.

| Column | Type | Meaning |
|---|---|---|
| `msa`, `hmda_year` | string, int | Keys |
| `applications`, `originations`, `denials` | int | Conventional home-purchase and refinance applications |
| `denial_rate` | decimal | `denials` / `applications` (shown for context; not a band) |
| `minority_share` | decimal | Share of applications from minority applicants |
| `minority_band` | string | `low`, `middle` or `high`: thirds of metros by `minority_share` in that year |
| `age_known` | int | Applications with a known age (`applicant_age_above_62` is `Yes` or `No`; applicant age `8888` is left out) |
| `age62_share` | decimal | Applications with `applicant_age_above_62 = 'Yes'` / `age_known` |
| `age62_band` | string | `low`, `middle` or `high`: thirds of metros by `age62_share` in that year |

**Differs from proposal 5.4:** the three age columns are new. 62 is the age Regulation B (ECOA) uses for "elderly" applicants, and HMDA records it as its own yes/no field, so `silver/hmda_clean` keeps `applicant_age_above_62`. It comes from the full HMDA application file; the Data Browser aggregations endpoint can't split by age.

