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

_TODO_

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

