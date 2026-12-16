# fannie_sample

Synthetic Fannie Mae quarter files for the silver integration test
(`pipeline/tests/test_silver_fannie.py`). Real file shape — 114 pipe-delimited
fields, no header, positions as in `pipeline/spark_jobs/layouts.yaml` — but
every loan is made up; no Fannie Mae data is committed.

Regenerate with `python generate.py` (deterministic; the CSVs are committed so
CI needs no generation step).

| Folder | Scenario | The check that must react |
|---|---|---|
| `r1` | Release 1: 40 loans, 2019-01..06; a prepay, a delinquency, a forbearance, a cure (loan 10), a blank servicer (loan 09) | Initial load succeeds |
| `r2` | Release 2: `r1` plus 2019-07..09; one loan defaults out, one changes servicer (loan 11) | `reconcile_months` appends only the new months; after a layout column is added, the quarter is rewritten (`relayout`) |
| `r2_small_fix` | `r2` with one past balance corrected (<1% of past rows) | The quarter is rewritten |
| `r2_too_many` | `r2` with five past rows changed (>1%) | The run stops, silver untouched |
| `r2_vanished` | `r2` minus an active loan's new months | The run stops: vanished without a zero-balance code |
| `r1_corrupted` | `r1` with three truncated lines (113 fields) | The layout gate stops the load |
| `r1_bad_range` | `r1` with a credit score of 9999 | `dq_silver` stops the load |
| `r1_dup` | `r1` with a duplicated loan-month | `dq_silver` stops the load |
