# Fixtures

Built by scripts, not by hand, so they can be regenerated when the schema changes. `tests/test_repo.py` keeps the files in Git under 5 MB and fails if any `.duckdb` or `.parquet` file is committed.

- `loansight_fixture.duckdb` and `serving/current.json`: the serving file and its pointer (issue S2), described below. The `.duckdb` holds real Fannie Mae loans, and this repo is public, so it isn't in Git: [DVC](https://dvc.org) keeps it in a private S3 remote, and Git has only `loansight_fixture.duckdb.dvc`, a small file with its MD5 and size. `current.json` holds no loan data and is in Git.
- `inputs/`: what the serving fixture is built from (2.31 GB), also kept by DVC; Git has only `inputs.dvc`. Pulled by `make fixture`, described under [Rebuild it](#rebuild-it)
- `fannie_sample/`: a few made-up loans in the Fannie Mae layout, plus one corrupted file the data-quality checks must stop (issue D3). In Git.

## Serving file fixture

Every table in [`docs/data.md` Serving file](../../docs/data.md#serving-file), built from real loans in the 20% sample, so the API, the agents and the app can be built before the first `export_serving` run. `serving/current.json` points at it the way the real pointer points at `serving/{release}/loansight.duckdb`; its `path` is relative to this folder. It is the default `LOANSIGHT_SERVING_POINTER` of the API (`../tests/fixtures/serving/current.json`, relative to `api/`, where `make api` starts it) and of the AI service; `api/tests/test_fixture_file.py` runs the API on it and `ai/tests/test_fixture.py` the MCP tools and agents.

### Get it

You need AWS credentials that can read `loansight/dvc/` in the `damg7245-codeofduty3` bucket, and the repo tools from `make setup`, which include DVC. Team members get that through the IAM group `loansight-dvc-writers` ([`infra/iam.tf`](../../infra/iam.tf)); put your IAM user's access key in `~/.aws/credentials` or sign in with `aws login`.

```bash
make fixture-pull
```

It downloads the `.duckdb` that `loansight_fixture.duckdb.dvc` names from the DVC remote `s3://damg7245-codeofduty3/loansight/dvc/` (3.7 MB). Run it again after you pull a commit that changes the `.dvc` file. Without the file, `common/tests/test_fixture.py`, `ai/tests/test_fixture.py` and `api/tests/test_fixture_file.py` skip with a message that says to run this target.

In S3 the remote looks like `files/md5/1e/aa7f8b…`: DVC names each file by its MD5, so the folder has no file names. The `.dvc` file in Git is what says which object is the fixture. The remote is private: the bucket's policy makes only `lantern/` public (another project's files), so don't put LoanSight files there. Fannie Mae data isn't ours to publish.

CI pulls the fixture the same way before it runs the `common`, `ai` and `api` tests, and then requires it (`LOANSIGHT_REQUIRE_FIXTURE=1`). It signs in to AWS through GitHub OIDC as the read-only role `loansight-ci-dvc-read`, whose ARN is in the repo variable `AWS_CI_ROLE_ARN`; [`infra/github_oidc.tf`](../../infra/github_oidc.tf) defines the role, and Terraform's `ci_dvc_read_role_arn` output is the ARN to set. Without that variable, CI skips the pull and the fixture tests.

### Rebuild it

Run this after any change to `common/loansight_common/schemas.py`. You need AWS credentials that can read and write the `damg7245-codeofduty3` bucket.

```bash
make fixture
```

It pulls the inputs into `inputs/` with `dvc pull` (2.31 GB the first time; later only files that changed), builds the fixture, then runs `dvc add` and `dvc push` to put the new file in the remote. Commit the changed `loansight_fixture.duckdb.dvc` and `serving/current.json` together; anyone who pulls the commit and runs `make fixture-pull` gets the new file. The Makefile passes your AWS CLI sign-in to DVC with `aws configure export-credentials`, because DVC can't read an `aws login` session by itself.

`inputs.dvc` names the inputs, 26 files and 2.31 GB:

| Input | What it is |
|---|---|
| `{yyyy}Q{q}_sample.parquet` | The 20% sample, one file per acquisition quarter from 2019 Q1 to 2024 Q4, in the raw Fannie Mae layout (columns `f1` … `f114`) |
| `hmda_context/hmda_year={y}/*.parquet` | The pipeline's `gold/hmda_context` partitions for 2024 and 2025 (counts, shares and bands per metro; D6, #18) |

To build from a local copy without S3, run the build script directly (`--sample-dir` defaults to `inputs/`):

```bash
common/.venv/bin/python tests/fixtures/build_fixture.py --sample-dir /path/to/sample
```

[`build_fixture.py`](build_fixture.py) reads the sample with DuckDB (about 5 seconds on a laptop), writes both files, and runs `check_serving`, the same contract check the real file must pass. It stops with an error if the check fails or the file is over 4 MB. `common/tests/test_fixture.py` runs the check again in CI.

### Refresh the inputs

<a id="hmda-context"></a>The HMDA bands come straight from the pipeline's `gold/hmda_context` table (D6, #18), so the fixture and production share one definition — there is nothing to recompute here. To refresh a year (or add a new one), copy its partition out of the lake into `inputs/`:

```bash
aws s3 cp --recursive s3://damg7245-codeofduty3/loansight/gold/hmda_context/hmda_year=2025 \
  tests/fixtures/inputs/hmda_context/hmda_year=2025
```

(Until D6, a stopgap script `pull_hmda.py` pulled the counts from the CFPB API itself — `make fixture-hmda`, removed with it.)

After any change to `inputs/` (new HMDA years, a new sample), push it so the rest of the team gets the same files, then commit the changed `inputs.dvc`:

```bash
make fixture-inputs-push
```

### What's in it

Built on 2026-12-14 from the 20% sample (data through June 2026), with `SCHEMA_VERSION` 5 (one list, with `watchlist.rule_rank_in_tier`, and R4's `design_check` rows). The list, list movement and fairness report come from `risk/loansight_risk/watchlist.py` and `fairness.py`, the code the pipeline runs; the counts below are unchanged from the build of 2026-12-12. The file is 3.94 MB. Rebuilt on 2026-12-17 with `servicer` in `portfolio_summary`'s key (field 6 from `loan_snapshots`, `Not reported` when blank): 8,929 rows across the three releases, and the file is 4.47 MB (SHA-256 `8f80a6d9…`). Only `design_check` (R4's 112 rows) is new since the `rule_rank_in_tier` build of the same day: the other tables have the same rows, with probabilities equal to within 6e-16 (floating-point summation order).

| Release | Outcomes | Active loans | Payment-trouble list | Tier 1 | Tier 2 | Tier 3 | Tier 4 | New to the list |
|---|---|---|---|---|---|---|---|---|
| 2025-06 | `complete` | 4,251 | 1,083 | 110 | 211 | 71 | 691 | 200 |
| 2025-12 | `so_far` (6 months) | 4,075 | 1,118 | 170 | 243 | 71 | 634 | 251 |
| 2026-06 (live) | `so_far` (0 months) | 3,904 | 1,057 | 105 | 237 | 64 | 651 | 189 |

Every tier has at least 50 loans in every release, so each tier's 50-loan review queue can fill. Tier 1 is in the rule order and tiers 2–4 in the model order (`order_source`), so the app and API see both.

`loan_index` has 4,699 loans: the 4,400 active in June 2025, plus 299 that left the book before then (prepaid, defaulted or another exit), for Find a loan. `loan_history` has 73,891 loan-months.

The three releases aren't consecutive quarters. Three consecutive quarters ending at the live release can't include one whose 12-month outcomes are complete. The fixture also computes March 2025, September 2025 and March 2026, so `previous_tier`, `previous_rank`, `change_since_previous` and `list_movement` refer to the quarter before each served release, as they will in the real file.

### Metro codes changed in 2025

Fannie Mae's `msa` (field 32) moved to the 2023 OMB metro delineations during the second half of 2025, one metro at a time: Cleveland 17460 became 17410 in September 2025, and Atlanta 12060 split into 12054 and 31924 in December 2025. 53 old codes changed, and 5 old metros became non-metro (`00000`). HMDA 2024 and 2025 use the new codes. `build_fixture.py` maps old codes to new ones from the loans in the sample (each loan's code in June 2025 and in June 2026), and gives an old code the band of its new metros' counts added together. The 2025-06 release carries old codes; the 2026-06 release carries new ones.

### What's real and what isn't

| Part | Real? | How it's made |
|---|---|---|
| Loans and monthly history | Yes | 20% sample, picked by MD5 of the loan ID, so a rebuild picks the same loans |
| Snapshot features, outcomes, rules R1–R4 and R9, tiers, the rule order within a tier, list movement, portfolio counts | Yes | Computed from the sample with the definitions in `docs/data.md` and proposal 5.4; the rules, tiers, `tier_reason` and the rule order come from [`risk/loansight_risk/rules.py`](../../risk/loansight_risk/rules.py) |
| Which loans | **Not a random sample** | Of the loans active in June 2025, 1,500 that were 30+ days late or in forbearance in some month from June 2024 to June 2026, 400 more that were in forbearance in that time, and 2,500 that never had trouble, plus 300 that left the book before June 2025. Payment trouble is oversampled, and forbearance more, so every tier's review queue can fill |
| `pd_raw`, `pd_calibrated`, `rank_in_tier` by probability, `top_drivers` | **No** | `COEFFICIENTS` in `build_fixture.py`: a fixed formula on standardized inputs of the payment-trouble loans, not the R2 model |
| `order_source` | **No** | Fixed in `ORDER_SOURCE` in `build_fixture.py` (tier 1 rule, tiers 2–4 model), not an order check |
| `model_registry` | **No** | One placeholder row per served release; every metric is made up, and `decision_reason` says so |
| HMDA bands in `fairness_report` | Yes | Read from the pipeline's `gold/hmda_context` for HMDA 2024 (for 2025-06 and 2025-12) and 2025 (for 2026-06): thirds of metros by minority share and by share of applicants over 62. 374 of the 380 fixture metros get a band; of the other 6, five became non-metro in 2025 and San Juan, PR (41980) is outside `hmda_context`, which covers the 50 states and DC (build of 2026-12-12) |
| `design_check` | Yes, but not from the sample | R4's 112 rule-0 rows on the loans **outside** the sample (`L43` and `L_trouble_v2`, 14 releases × 4 tiers each), read from [`risk/analysis/design_check_full/design_check.csv`](../../risk/analysis/design_check_full/design_check.csv) (run 2026-12-14). They don't match the fixture's loans or `model_registry` |
| `code_labels` | Yes | Labels for the codes in the Fannie Mae glossary |

Don't quote numbers from this file as results.
