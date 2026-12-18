# `api/`: FastAPI service

**Owners:** Dany (read endpoints), Kahan (`/ask`, `/explain`) · **Package:** `loansight_api`

The contract is [`docs/api/openapi.yaml`](../docs/api/openapi.yaml), published at [loansight-api-docs-staging.vercel.app](https://loansight-api-docs-staging.vercel.app). **This is the staging spec, the contract we are building against. It switches to the production link after release.** `tests/test_contract.py` fails if the app has a route the spec doesn't, or a different `operationId`. Change the spec and the code in the same PR.

| Issue | What | State |
|---|---|---|
| P1 | `/health` dependency checks, reading the serving pointer and switching release, `/releases`, `/model/registry` | Built |
| U2 | `/model/design-check`: decision rule 0's rows and verdict, for the app's Releases and model page ([#37](https://github.com/codeofduty3/loansight/issues/37)) | Built; the serving file has rows once `export_serving` (D7) copies them |
| U2 | `/model/queue-results`: defaults in each tier's first 50 by the order used, the r2 rule order and the model, per release with complete outcomes ([#37](https://github.com/codeofduty3/loansight/issues/37)) | Built |
| P2 | Read endpoints, reviews in SQLite with S3 backup and restore | In progress: `/watchlist`, `/watchlist/summary`, `/watchlist/movement`, `/loans/{loan_id}` (loans not on the list read from gold and silver in S3), `/portfolio/summary`, `/fairness`, `/review-queue`, `POST /watchlist/{loan_id}/review` and `/reviews` built (reviews in SQLite): every operation in the spec. The SQLite file is copied to S3 after each review and nightly, and restored at startup ([Backups and restore](../docs/operations.md#backups-and-restore)). Every read endpoint has p95 under 1 s on the fixture ([Latency](#latency)) |
| P3 | `/ask` and `/explain`, from `ai/` | Built: both endpoints run the agents, with the guidance index from S3; a query on the full gold tables waits for confirmation; a low-confidence answer has `needs_review: true`. On AWS once `GROQ_API_KEY` is set in Parameter Store and the pipeline's `rag_refresh` has written `rag/current.json` ([Secrets](../docs/operations.md#secrets)) |

Every endpoint except `/health` goes on the `protected` router in `main.py`, so it requires `X-API-Key`.

`/ask` and `/explain` are `loansight_ai`'s routes ([`ai/loansight_ai/api/routes.py`](../ai/loansight_ai/api/routes.py)), mounted on that router. The API installs `ai/` in the same environment and the same image, as proposal 5.5 has it ("everything runs in one Docker container"); the agents are described in [`docs/agents.md`](../docs/agents.md).

```bash
cp api/.env.example api/.env
make api                                  # http://localhost:8000/docs
make test-api
docker build -f api/Dockerfile -t loansight-api .
```

## Modules

| Module | What it holds |
|---|---|
| `main.py` | The app, its routes, and the startup task that refreshes the serving file |
| `serving.py` | `ServingState`: reads the environment's serving pointer, fetches and checks the file it names, swaps it in |
| `releases.py` | What `/releases` and `/model/registry` return, read from the serving file |
| `design_check.py` | What `/model/design-check` returns: the `design_check` rows and the rule-0 verdicts recomputed from them |
| `queue_results.py` | What `/model/queue-results` returns: each tier's first-50 defaults by three orders, from `watchlist` and `listed_loans` |
| `lists.py` | What `/watchlist`, `/watchlist/summary` and `/watchlist/movement` return, read from the serving file |
| `loans.py` | What `/loans/{loan_id}` returns, read from the serving file |
| `reports.py` | What `/portfolio/summary` and `/fairness` return, read from the serving file |
| `gold.py` | `GoldTables`: one loan's `loan_snapshots` and `loan_outcomes` rows from the gold tables, for a loan not on the list |
| `reviews.py` | `ReviewStore`: the `reviews` table in SQLite; the review queues, computed per request; what `/review-queue` and `/reviews` return |
| `silver.py` | `SilverHistory`: one loan's months from `silver/fannie_performance`, for the payment history of a loan not on the list |
| `health.py` | The four `/health` checks |
| `models.py` | Response bodies, one per schema in the spec |
| `backup.py` | `Backups`: copies the SQLite file to S3 after each review and nightly, and restores the newest copy at startup when there is no file |
| `agents.py` | Builds the agents (`AIService` from `ai/`) from the API's settings: the serving pointer and guidance index they read, the LLM keys, `llm_calls` in the API's SQLite file |
| `guidance.py` | `GuidanceState`: downloads a new guidance index from `rag/` in S3 for the agents |
| `config.py`, `security.py` | Settings from `LOANSIGHT_*` variables; the `X-API-Key` check |

## Release switching

The API always reads one serving file: the one its pointer names. Staging's pointer is `serving/staging.json`, production's `serving/production.json` (set by `LOANSIGHT_SERVING_POINTER`). It switches to a new release without a restart:

1. At startup, and then every `LOANSIGHT_SERVING_REFRESH_SECONDS` (900, so 15 minutes), a background task reads its pointer with `ServingPointer` from `common/`.
2. If `sha256` is the same as the live file's, nothing else happens.
3. Otherwise it gets the file. A local pointer's `path` is resolved against the folder above `serving/`, as `check_serving` does. An `s3://` pointer's file is downloaded once into `LOANSIGHT_SERVING_CACHE_DIR` as `{sha256}.duckdb`; older downloads, other than the live file, are deleted.
4. It checks the file's size and SHA-256 against the pointer, opens it read-only, and checks that `watchlist` holds exactly the `served_releases`. It builds the `/releases` list once, here.
5. Only then does it replace the live file. A request takes the live file once, so a switch during a request can't mix two releases; the old file closes when its last request finishes.

The same steps run on `POST /serving/reload` (`X-API-Key`, operation `reloadServing`), so a new file doesn't wait for the timer: `export_serving` calls staging's API after it writes `staging.json` when the pipeline has `API_RELOAD_URL` set; `promote_serving` calls production's after it writes `production.json` (`API_RELOAD_PRODUCTION_URL`). The response says whether the file changed; a pointer that fails the checks gives 503 and the API keeps its release.

6. With an `s3://` pointer, it writes `current.json` beside the downloaded file (the agents' local pointer, not the S3 one) in `LOANSIGHT_SERVING_CACHE_DIR`, naming that file. The agents' MCP server reads this local pointer, so it moves to the new release on its next tool call and never downloads the file again. With a local pointer the agents read the configured one.

If any step fails, the API keeps the release it had and logs the reason, and tries again at the next refresh. If no file has loaded yet, `/health` returns 503, and so does every endpoint that reads the serving file.

## Guidance index

The agents cite passages from the guidance index ([docs/agents.md](../docs/agents.md#guidance-index-rag)). `LOANSIGHT_RAG_POINTER` names its `rag/current.json`:

- **Local path** (the default, `../ai/var/rag/current.json`, the index `ai/` builds): the agents read the index where it is.
- **`s3://` URI** (on AWS, `s3://…/loansight/rag/current.json`, where the pipeline's `rag_refresh` uploads it): at startup and after each serving refresh, the API reads the pointer. When it names a `corpus_version` not downloaded yet, the API downloads `rag/{dir}/chunks.parquet` and `embeddings.npy` into a `.part` folder, renames it to `ai/rag/{dir}/` beside the SQLite file, writes `ai/rag/current.json` last, and deletes older version folders. The MCP server loads the new index on its next search. If a download fails, the API keeps the index it has and tries again at the next refresh.

## `/health`

| Field | How it's checked | Values |
|---|---|---|
| `serving_file` | A file is loaded and answers `SELECT 1` | `ok`, `missing` |
| `live_release` | `live_release` of the loaded pointer | `YYYY-MM` |
| `s3` | `HeadBucket` on `LOANSIGHT_S3_BUCKET`, else the pointer's bucket; left out with a local pointer and no bucket | `ok`, `unreachable` |
| `sqlite` | The database at `LOANSIGHT_SQLITE_PATH` opens and answers a query; `restored` when the API rebuilt it from S3 at startup; `error` also when that restore failed | `ok`, `restored`, `error` |
| `last_backup_at` | The newest copy in S3: read at startup, then each copy's time; left out with no copy or no `LOANSIGHT_BACKUP_ROOT` | ISO time |
| `llm` | Which provider keys are set; no model is called, so the check costs nothing | `ok` (OpenAI or Groq), `fallback` (OpenRouter only), `unavailable` |
| `status` | `down` (HTTP 503) without a serving file; `degraded` if S3, SQLite or the LLM check fails; else `ok` | |

The image's Docker health check ([`scripts/healthcheck.py`](scripts/healthcheck.py)) passes when `/health` answers 200 or 503, so a container with no serving file yet counts as healthy and a deploy doesn't fail on missing data; `/health` still reports `down`. It fails on any other answer or none.

## `/releases`

One row per served release, newest first, built from the serving file when it loads:

| Field | From |
|---|---|
| `outcome_status` | `unknown` for the live release; otherwise `so_far` if any `portfolio_summary` row of the release is `so_far`, else `complete` |
| `outcome_window_end` | The release plus 12 months |
| `tier_order` | Each tier's `order_source` in the release's `watchlist` rows: `rule`, or `model` when the tier's order check picked it |
| `model_version` | Null when no model scored the release (every `watchlist.pd_calibrated` is null). Otherwise, for the live release, `current.json`'s `model_version`; for earlier releases, the last promoted `model_registry` row trained for that release or before (`model_version` is `{release}_r{n}`) |
| `champion_decision` | `decision` of the last retrain for that release (`promoted` or `kept_current`); null if there was none |
| `active_loans`, `trouble_loans` | Sums over the release's `portfolio_summary` rows |

`/model/registry` returns every `model_registry` row, newest `trained_at` first, with the fields in the spec's `ModelVersion`, including the champion check (`holdout_top_defaults_model`, `holdout_top_defaults_current`) and the order check (`order_defaults_model`, `order_defaults_rule`, defaults in the first 50 of tiers 1–4).

`/model/design-check` returns every `design_check` row (decision rule 0, R4), ordered by population, model specification, release and tier, and one verdict per population and specification, recomputed from the rows with the definitions of `risk/loansight_risk/design_check.py` (`verdict`, `interval`). The API doesn't install `loansight_risk`, so `design_check.py` repeats the interval: chosen minus rule defaults summed over the releases and tiers, 95% bootstrap interval resampling, within each release and tier, the loans in one queue but not the other (2,000 binomial draws, seed 0, numpy 2.3.5 as in `risk/`). `confirmed` is true when the chosen orders hold more defaults and the interval's low end is above zero. On R4's 112 rows, `tests/test_design_check.py` gets R4's report: `L43` on the loans outside the sample, 1,514 defaults against 1,174 (+340, +285 to +396). Both lists are empty until `export_serving` copies the rows.

`/model/queue-results` returns, for each served release whose outcomes are complete, and each tier, the defaults (`listed_loans.default_next_12m`) among the tier's first 50 loans in three orders, all on `watchlist`:

| Field | Order |
|---|---|
| `defaults_chosen` | `rank_in_tier`: the order the tier used at the release |
| `defaults_rule` | `rule_rank_in_tier`: the r2 rule order (`SCHEMA_VERSION` 4) |
| `defaults_model` | `pd_calibrated` highest first, ties by `loan_id`: the order of `loan_scores.rank_in_tier`, which the serving file doesn't carry. Null when any loan in the tier has no `pd_calibrated` (no model scored the release) |

A release is in the response when every `listed_loans` row of the release has `outcome_status` `complete` and a `default_next_12m`, so the live release and releases still in their 12-month window are left out. `model_version` is the release's `/releases` value. The counts take every loan on the list, the 20% development sample included, which the model and r2 were tuned on, so they are not rule 0 (`/model/design-check`, on the loans outside the sample). On the fixture (built 2026-12-14), June 2025 is the only complete release: its first 50s held 80 defaults by the order used, 77 by r2 and 79 by the model, over tiers 1–4 (`tests/test_fixture_file.py`).

## The payment-trouble list

`/watchlist`, `/watchlist/summary` and `/watchlist/movement` read one release: `release` when it is given, the live release otherwise. A release that isn't in `served_releases` returns 404; a value that isn't a quarter-end `YYYY-MM` returns 422.

**`/watchlist`** joins `watchlist` (rank, tier, order) to `listed_loans` (the loan's details) and returns the loans in `rank` order, 100 a page, or every matching loan with `format=csv`.

| Field or filter | From |
|---|---|
| `state`, `acq_year`, `channel`, `purpose`, `msa` | `listed_loans` `property_state`, the year of `acquisition_quarter`, `channel`, `loan_purpose`, `msa`. `channel` and `purpose` take Fannie Mae codes (`R`, `P`), as `/watchlist/summary` returns them |
| `change`, `from_status` | `watchlist.change_since_previous`; `from_status` is `not_listed` when `previous_tier` is null, else `tier_{previous_tier}` |
| `top_drivers` | `listed_loans.top_drivers`, each with a `label` built from the loan's own value, in the agents' wording (`driver_label` in [`ai/loansight_ai/mcp_server/labels.py`](../ai/loansight_ai/mcp_server/labels.py)) |
| `last_late_month` | The release month minus `months_since_last_late`; null when `ever_late_3y` is false |
| `outcome` | `listed_loans` `default_next_12m`, `outcome`, `outcome_status`; left out for the live release, whose 12-month window hasn't started |
| `tier_order` | Each tier's `order_source` in the release's `watchlist` |
| `in_review_queue` | Whether the loan is in its tier's review queue for the release now (see [Reviews](#reviews)) |
| CSV | The same fields, one line per loan; `top_drivers` as their labels joined with `; ` |

**`/watchlist/summary`** counts the release's list per group:

| Field | From |
|---|---|
| `group`, `label` | The group's value; for `channel` and `purpose` the code, with its text from `code_labels` in `label` (null for the other groupings) |
| `on_list`, `by_tier`, `new_this_release` | The group's loans on the list, per tier, and those with `change_since_previous` `new` |
| `active_loans`, `share_on_list` | `portfolio_summary.active_loans` summed over the group, and `on_list` / `active_loans`. Null for `channel` and `purpose`: `portfolio_summary` is broken down only by acquisition year, state, metro and servicer |
| `share_change_points` | (share now − share at the quarter before) × 100; null when the serving file doesn't serve that quarter, or the share is null |
| `default_rate` | Of the group's loans on the list, the share with `default_next_12m` true (so far while the window is open); null for the live release |

Groups are sorted by `share_on_list`, highest first, then by `on_list`; `channel` and `purpose` groups, which have no share, by `on_list`.

**`/watchlist/movement`** returns the release's `list_movement` rows in status order. `previous_release` is the quarter before, which the serving file may not serve: gold computes the movement from every quarter.

## Reviews

An analyst confirms or dismisses a loan's flag with `POST /watchlist/{loan_id}/review`; the Streamlit app sends the analyst's email in `X-Analyst`. Each decision is a row of the `reviews` table in the API's SQLite file (`LOANSIGHT_SQLITE_PATH`, beside the agents' `llm_calls`), so the agents can't read it:

| Column | Type | Meaning |
|---|---|---|
| `id` | integer | Order the decisions were saved in |
| `loan_id` | text | The loan |
| `release` | text | Release the review is for, `YYYY-MM` |
| `decision` | text | `confirm` or `dismiss` |
| `reason` | text | The optional note; null when none was given or it was blank |
| `reviewer` | text | `X-Analyst` |
| `decided_at` | text | UTC time, ISO 8601 |

A loan's current decision for a release is its latest row; a changed decision adds a row, so every earlier one is kept. The queues are not stored. On each request, each tier's queue is its 50 loans (`QUEUE_SIZE`, `review_queue_size`) with the lowest `rank_in_tier` in the release's `watchlist` and no review for that release, so a reviewed loan leaves and the next one fills in. With `servicer`, the same rule runs over that servicer's loans only, so the queue is its own; `/watchlist`'s `in_review_queue` still refers to the unfiltered queues.

| Rule | As built |
|---|---|
| Who can be reviewed | A loan in its tier's queue for the release, or one that already has a review for it (a changed decision); otherwise 409. No such loan in `loan_index`, or a release not served: 404 |
| Request | `release` (`YYYY-MM`), `decision`, and an optional `reason` on either decision, up to 1,000 characters; spaces around it are dropped. A bad body or a missing or malformed `X-Analyst`: 422 |
| `/review-queue` | Every tier, or only `tier`, and `servicer` to keep one servicer's loans (its queues are that servicer's next 50 per tier; the counts cover only its loans), with `tier_loans`, and `reviewed`, `confirmed` and `dismissed` counted from each loan's current decision. Items are `/watchlist` rows with `queue_rank` |
| `/reviews` | Each loan and release's current decision, newest first, 100 a page or every row with `format=csv`; `decision` (`confirm` by default, `dismiss` or `all`), `reviewed_release` and `reviewer` filter on the current decision. A malformed `reviewed_release` or `reviewer`: 422 |

| Issue | As built | Why |
|---|---|---|
| #34: a reason is required to dismiss | Optional note on either decision | `docs/api/openapi.yaml` and the U1 app ([#118](https://github.com/codeofduty3/loansight/pull/118)) made it optional after the issue was written |

Each `/reviews` row has:

| Field | From |
|---|---|
| `review` | The current decision |
| `at_review` | The loan at the release it was reviewed for: `tier`, `rank_in_tier`, `order_source`, `pd_calibrated` from `watchlist`, `top_drivers` labelled as in `/watchlist`. Empty when the serving file no longer serves that release |
| `live` | The live release, and the loan's `tier` and `pd_calibrated` there from `watchlist`; `on_list` false, with nulls, when it isn't on the list |
| `outcome_so_far` | `loan_index` `final_outcome` and `outcome_month` |
| `defaulted` (page) | Matching rows whose `final_outcome` is `defaulted`, over every page |

The CSV has one line per row: `loan_id`, `release`, `decision`, `reason`, `reviewer`, `decided_at`, then `at_review_*` (`at_review_top_drivers` as the labels joined with `; `), `live_*`, `final_outcome` and `outcome_month`.

On the S2 fixture (2026-12-14, laptop, 20 calls each), after 20 reviews `/review-queue` took 14 ms at p95, `/watchlist` 13 ms and `/loans/{loan_id}` 12 ms, and a review took 3 ms; after 600 reviews (every queue of the three served releases), `/reviews` took 12 ms, page 3 of `decision=all` 15 ms, and the full CSV 135 ms. After each review the API copies the SQLite file to S3 ([Backups and restore](../docs/operations.md#backups-and-restore)).

## `/portfolio/summary` and `/fairness`

Both read one release, with the same `release` rule, 404 and 422 as the list. `outcome_status` is the release's, as `/releases` gives it: `unknown` for the live release (the serving file stores `so_far` there), else `so_far` or `complete`.

**`/portfolio/summary`** adds up the release's `portfolio_summary` rows (one per acquisition year × state × metro × servicer) for each group of `group_by` (`acq_year`, `state`, `msa` or `servicer`, the servicer Fannie Mae reports, with `Not reported` for a blank one), and for `totals` (`group` `All`). `acq_year` and `state` filter the rows first. Groups are in ascending order; with no matching rows, `groups` is empty and `totals` counts 0.

| Field | From |
|---|---|
| `active_loans`, `total_upb`, `trouble_loans`, `loans_by_tier`, `defaults_next_12m` | Sums over the group's rows; `defaults_next_12m` is null for the live release |
| `default_rate` | `defaults_next_12m` / `active_loans` |
| `pd_p50`, `pd_p90`, `pd_p99` | Percentiles can't be added up, so they are computed again from the group's loans on the list (`watchlist.pd_calibrated`, with `quantile_cont` as the stored ones are); null when the group has no list loans or no model scored the release. On the S2 fixture this gives the stored values exactly for all 1,813 acquisition year × state × metro rows with list loans (checked 2026-12-14, before `servicer` joined the key; not rechecked since) |

**`/fairness/metros`** returns the release's `metro_denials` rows: one per HMDA metro, by code, with the applications and denials behind each rate (overall, minority applicants and applicants 62+). Rates are null where the metro has no application in that group.

**`/fairness`** returns the release's `fairness_report` rows for one `group_type` (`hmda_minority` by default): the `list` rows, then the `queue` rows, states in code order, and for the HMDA groups `above_median` then `at_or_below_median` (each metro's share against the median share of its HMDA year). `hmda_year` is the HMDA year of the release's band rows; it's left out if the release has none.

## `/loans/{loan_id}`

`loan_index` says whether the loan exists (404 if not) and when it was in `loan_snapshots`. That gives `status` and the release the data describes, `as_of_release` (also `data_as_of`):

| Requested release | `status` | `as_of_release` |
|---|---|---|
| Before `first_release` | `not_yet_acquired` | Left out, with no loan data |
| After `last_release` | `final_outcome`: `defaulted`, `prepaid` or `other_exit` | `last_release` |
| Otherwise | `active` | The requested release |

A loan on the list at `as_of_release` is read from the serving file:

| Field | From |
|---|---|
| `snapshot` | Every `loan_snapshots` column of its `listed_loans` row; each code column also gets `{column}_label` from `code_labels` |
| `flag` | `listed_loans` `r1_30dpd` … `r4_forbearance_6m`, `payment_trouble`, `tier`, `tier_reason` |
| `score` | Only when a model scored the release (`pd_calibrated` not null): `rank_in_tier` from `watchlist`, `tier_loans` the loans in its tier, `top_drivers` labelled as in `/watchlist`, `model_version` as `/releases` gives it for that release |
| `outcome` | `listed_loans` `default_next_12m`, `outcome`, `outcome_status`; left out for the live release |
| `payment_history` | `loan_history`, the 36 months up to `as_of_release`; a field with no value that month (the month the loan leaves the book) is left out |
| `release_history` | Every served release, with the loan's tier and probability from `watchlist` where it is on the list |
| `in_review_queue` | Whether the loan is in its tier's review queue at `as_of_release` now; false for a loan not on the list, left out for one not yet acquired |
| `latest_review` | The loan's most recent review, whichever release it was for; null when it has none. Set for every loan |

A loan not on the list at `as_of_release` is read from the full gold tables, `LOANSIGHT_GOLD_ROOT` (on AWS `s3://…/loansight/gold`, read with DuckDB's `httpfs`, which the image installs, and the instance role's credentials):

| Field | From |
|---|---|
| `snapshot` | Its `loan_snapshots` row at `as_of_release` (`release=YYYY-MM/*.parquet`; partitions are sorted by `loan_id`, so only one row group is read), with `{column}_label` as above |
| `outcome` | Its `loan_outcomes` row, with `outcome_month`; left out for the live release |
| `flag`, `score` | Left out: only payment-trouble loans have a tier and a score, and the list holds every payment-trouble loan |
| `payment_history` | Its months from `silver/fannie_performance` (`LOANSIGHT_SILVER_ROOT`), the 36 up to `as_of_release`, from its acquisition quarter's partition (`acq_quarter=YYYYQn/*.parquet`, sorted by `loan_id` and `period`). The columns map as the serving file's `loan_history` does: `period` → `month`; `in_forbearance` is `borrower_assistance` = `F`, `modified` is `modified` = `Y`; `months_delinquent`, `current_upb`, `current_interest_rate` as they are. A loan acquired less than 36 months before has fewer months |

On 2026-12-14, one such loan from the S2 fixture took 1.0–1.2 s through the API on a laptop against S3 (snapshot, and outcome at a past release). With the payment history added, 7 such loans at the live release took 1.6–2.6 s each (median 1.7 s; snapshot and silver, no outcome), and the silver read alone about 0.55 s. For a loan on the list, the 36 months read from silver this way equal its `loan_history` rows in the serving file. If a read fails (no gold or silver root set, S3 or credentials error, no partition), the loan is returned without what that read gives (`snapshot` and `outcome`, or `payment_history`), and the API logs the reason. The agents don't use these settings: the API gives them no gold root, and they don't read silver.

## Settings

| Setting | Default | Why |
|---|---|---|
| `LOANSIGHT_SERVING_POINTER` | `../tests/fixtures/serving/current.json` | The fixture, relative to `api/`, where `make api` starts. Production uses `s3://…/serving/production.json`; staging uses `s3://…/serving/staging.json` |
| `LOANSIGHT_SERVING_REFRESH_SECONDS` | `900` | 15 minutes, as in the design; a new release is live within one refresh |
| `LOANSIGHT_SERVING_CACHE_DIR` | `data/serving` | Downloaded serving files, named by SHA-256 so a download is never repeated |
| `LOANSIGHT_DUCKDB_MEMORY_LIMIT` | `512MB` | DuckDB's memory cap on the serving file's connection. Unset, DuckDB sizes its cache from the machine, not the container ([API instance memory](../docs/operations.md#api-instance-memory)) |
| `LOANSIGHT_LAKE_DUCKDB_MEMORY_LIMIT` | `256MB` | The same cap for each read of the gold and silver tables in S3 (a loan off the list) |
| `LOANSIGHT_DUCKDB_THREADS` | `2` | DuckDB threads per connection (the API instance has 2 vCPUs) |
| `LOANSIGHT_RAG_POINTER` | `../ai/var/rag/current.json` | The guidance index `ai/` builds locally. On AWS, `s3://…/loansight/rag/current.json`, set in `infra/templates/api-cloud-init.sh.tftpl` |
| `LOANSIGHT_GOLD_ROOT` | unset | The gold tables, for `/loans/{loan_id}` on a loan not on the list. On AWS `s3://…/loansight/gold`, set in `infra/templates/api-cloud-init.sh.tftpl`; locally a folder of `{table}/release=YYYY-MM/*.parquet`. Unset, such a loan has no snapshot or outcome |
| `LOANSIGHT_SILVER_ROOT` | unset | The silver tables, for the payment history of a loan not on the list. On AWS `s3://…/loansight/silver`, set in the same template; locally a folder of `fannie_performance/acq_quarter=YYYYQn/*.parquet`. Unset, such a loan has no `payment_history` |
| `LOANSIGHT_S3_BUCKET` | unset | Bucket `/health` checks when the pointer is local |
| `LOANSIGHT_BACKUP_ROOT` | unset | Where the SQLite file is copied after each review and nightly (03:00 UTC), and restored from at startup when there is no file. On AWS `s3://…/loansight/backups/<environment>`, set in the same template. Unset: no copies and no restore |
| `LOANSIGHT_SQLITE_PATH` | `data/loansight.sqlite` | Reviews (P2), and the agents' `llm_calls` and response cache. Its folder also holds `ai/`: the agents' tool-call log (`ai/logs/tool_calls.jsonl`) and, with an `s3://` `LOANSIGHT_RAG_POINTER`, the downloaded guidance index (`ai/rag/`). If the file can't be opened, the agents log their calls in memory until a restart and `/health` reports `sqlite: error` |
| `LOANSIGHT_API_KEY` | none: required | The key every endpoint but `/health` checks in `X-API-Key` |
| `OPENAI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY` | unset | The same keys as `ai/.env`. The agents use them, and `/health` reports which are set |

On AWS the settings that aren't secret are in `/opt/loansight/<environment>.env`, written by [`infra/templates/api-cloud-init.sh.tftpl`](../infra/templates/api-cloud-init.sh.tftpl). The three keys come from Parameter Store, `/loansight/api/<environment>/<VAR>`, and anyone in `loansight-developers` can set them: [Secrets](../docs/operations.md#secrets). How the image reaches the instance: [Deploy](../docs/operations.md#deploy).

## Latency

Proposal 9.1 and issue P2 set a p95 under 1 second for the read endpoints (3 seconds for a loan not on the list), and issue P3 one under 10 seconds for `/ask` and `/explain`.

**Read endpoints.** `test_fixture_read_endpoints_p95_under_a_second` in [`tests/test_fixture_file.py`](tests/test_fixture_file.py) calls every read endpoint in the spec 20 times on the fixture, one at a time, and fails if any p95 (nearest rank: the 19th slowest of 20) reaches 1 s; it also fails if the spec gains a read endpoint the test doesn't call. It runs in `make test-api` once the fixture is pulled. The same requests, timed on 2026-12-15 01:13 UTC (the API in process on a laptop, S2 fixture with live release 2026-06, after one review):

| Request | p50 (ms) | p95 (ms) | Max (ms) |
|---|---|---|---|
| `/health` | 1 | 1 | 2 |
| `/releases` | 1 | 1 | 1 |
| `/model/registry` | 2 | 2 | 3 |
| `/model/design-check` | 31 | 38 | 48 |
| `/model/queue-results` | 4 | 7 | 7 |
| `/loans/{loan_id}`, a listed loan | 9 | 10 | 12 |
| `/watchlist` | 8 | 9 | 10 |
| `/watchlist?format=csv` | 28 | 33 | 201 |
| `/watchlist/summary?group_by=state` | 4 | 5 | 5 |
| `/watchlist/movement` | 2 | 2 | 2 |
| `/review-queue` | 12 | 13 | 14 |
| `/reviews?decision=all` | 4 | 4 | 5 |
| `/reviews?decision=all&format=csv` | 4 | 4 | 4 |
| `/portfolio/summary?group_by=state` | 7 | 10 | 11 |
| `/fairness?group_type=state` | 2 | 2 | 3 |

A loan not on the list reads gold and silver in S3, so the test leaves it out: 7 such loans took 1.6–2.6 s each from a laptop on 2026-12-14 ([`/loans/{loan_id}`](#loansloan_id)), under its 3-second target. Neither is measured on the staging instance yet.

**Agents.** [`scripts/latency.py`](scripts/latency.py) sends requests to a running API one at a time and paces them under Groq's free-tier tokens a minute, from the `usage` each response reports:

```bash
LOANSIGHT_API_KEY=… api/.venv/bin/python api/scripts/latency.py --url http://localhost:8000 --ask 3 --loan-id <id> --loan-id <id>
```

| Run | Endpoint | Requests | p50 | p95 | Max |
|---|---|---|---|---|---|
| 2026-12-14 00:54 UTC: the API on a laptop, S2 fixture (live release 2026-06), Groq free tier only (no OpenRouter key); 4 min 23 s in all | `/ask` | 3 | 2.68 s | 3.90 s | 3.90 s |
| Same run, 5 listed loans from tiers 1 to 3 | `/explain` | 5 | 1.74 s | 6.77 s | 6.77 s |

- With this few requests, p95 is the slowest request.
- The slowest `/explain` was the first. It loaded the guidance search model, then Groq refused the model's JSON (`json_validate_fail`), so it returned the template explanation (`status: fallback`). The other 7 requests were answered by Groq.
- One `/ask` used about 6,200 tokens (the SQL prompt was 4,902 to 4,907 input tokens on the fixture), so the free tier takes about one a minute.
- Not measured on the staging instance yet.

## Tests

Most tests build a small serving file in a temporary folder (`tests/conftest.py`), so they run without the DVC fixture. `tests/test_serving.py` covers the switch, the background refresh within one interval, bad pointers, and an S3 pointer through a fake client. `tests/test_fixture_file.py` runs the API on the real fixture; it skips until `make fixture-pull` has been run, and CI requires it when it can pull.

`tests/test_guidance.py` covers the index download: at startup, only when the version is new, and an incomplete upload that leaves the index in place.

`tests/test_agents.py` runs `/ask` and `/explain` through the real MCP server subprocess on that file, including after a release switch from an `s3://` pointer. The LLM's replies are recorded: `tests/recorded_llm.py` replays `tests/recordings/*.json`, real `gpt-oss` replies recorded on the test file (made-up loans, no Fannie Mae data), so the tests need no key and make no call. To record them again, run `LOANSIGHT_RECORD_LLM=1 GROQ_API_KEY=… make test-api`; a test that asks twice waits a minute between questions while recording, for Groq's free-tier token limit.
