# Research

The proof-of-concept work that led to LoanSight's design. It uses a 20% sample of loans and is kept as it was run. The production code lives in the component folders at the repo root.

| Folder | What's in it |
|---|---|
| [`notebooks/`](notebooks/README.md) | Notebooks 01–09: ingestion and sampling, data quality, the default label, context sources, the first models, EDA, and the rules-vs-model comparisons (07–09) behind the two-list design |
| [`data-prototyping/`](data-prototyping/README.md) | The original prototyping scripts and the result tables the notebooks write |
| [`requirements.txt`](requirements.txt) | Pinned packages for running the notebooks (Python 3.11) |

The submitted proposal, including the full write-up of these findings, is frozen at the [`proposal-submission`](https://github.com/codeofduty3/loansight/tree/proposal-submission) tag.

These folders are not linted or tested in CI. When production code needs logic from a notebook, such as the label or the point-in-time features, move it into `common/` with tests rather than importing from here.
