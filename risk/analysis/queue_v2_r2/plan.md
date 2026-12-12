# Analyst-sized cuts: plan fixed before the run (2026-12-11)

Scores: `L_trouble_v2`, `L_trouble` and `O_all`, the same walk-forward models as round 2, on the 14
releases March 2022 – June 2025, 20% loan sample. Baseline: r2 (`rules.py` `r2-2026-12-11`).
Every R9 loan's scores are saved outside Git (`$LOANSIGHT_SCORES`, default
`~/fannie_raw/analysis/scores_v2_r2_2026-12-11.parquet`): they hold real loan IDs.

## Cut sizes

The queue an analyst reviews per release, N loans on full data. The sample holds 20% of loans, so the
sample's top K = N / 5 stands in for the full data's top N.

| N, full data | 50 | 100 | **250 (main)** | 500 | 1,000 |
|---|---|---|---|---|---|
| K, sample | 10 | 20 | **50** | 100 | 200 |

## Comparisons

- **A (main): early-stage queue.** Tiers 2 and 4 together (30 days late now, or current and late in the
  last 12 months). r2: tier order, then r2 inside each tier. Model: one ranking of tiers 2 and 4 by
  probability.
- **B: each tier on its own** (1, 2, 3, 4): r2 against each model.
- **C (reported): whole list.** r2's tier order against one ranking of every R9 loan by probability.

## Measures

Defaults in the top K, summed over the 14 releases, and per 100 loans. Interval: the loans in one top K
but not the other decide the difference; 95% bootstrap interval of the difference, resampling those
loans within each release (2,000 draws, seed 0).

## Pass rule (main cut only: A, N = 250)

v2 is better for the queue if its top 50 per release holds more defaults than r2's summed over the 14
releases, with the 95% interval above zero, and it is ahead in at least 10 of the 14 releases.
Everything else is reported. This is still the 20% sample, so it is development evidence; the
decision is made on the loans outside the sample.
