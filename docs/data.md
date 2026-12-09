# Data

**Owner:** Julio · **Written in issues:** D1–D6 · **Status:** stub, filled in as the work lands

Where the data comes from, how it moves through bronze, silver and gold, and the checks that stop a bad run.

> Design reference: [proposal 05-4-data-processing](https://github.com/codeofduty3/loansight/blob/proposal-submission/docs/proposal/05-4-data-processing.md) (frozen at the `proposal-submission` tag). Write this page as built: describe what the code does, and say where and why it differs from the proposal.

## Sources

_TODO_

## Bronze

_TODO_

## Silver

_TODO_

## Gold tables

_TODO_

## Serving file

_TODO_

## Data-quality checks

_TODO_

## Corrections and layout changes

_TODO_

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

