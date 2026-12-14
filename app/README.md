# `app/`: Streamlit app

**Owner:** Dany · **Entry point:** `app/Home.py` · **Pages:** `app/app_pages/`

The app reads data only through the API (`loansight_app/api_client.py`), never from S3 or DuckDB directly. Layouts follow the wireframes in [`docs/images/wireframes/`](../docs/images/wireframes/).

| Issue | Pages |
|---|---|
| U1 | Find a loan and release selector on every page, payment-trouble list with each tier's review queue, confirmed loans, loan detail |
| U2 | Portfolio dashboard, fairness view, Ask LoanSight, releases and model |

```bash
cp app/.streamlit/secrets.toml.example app/.streamlit/secrets.toml
make app                                  # http://localhost:8501
make test-app
```

Hosted, the app runs as a container on the API instance, one per environment, behind Caddy and a password: `https://staging-app.98-91-144-139.sslip.io` from `staging`, `https://app.98-91-144-139.sslip.io` from `main`. [`Dockerfile`](Dockerfile) installs from `requirements.txt`; the `app` job in [`deploy.yml`](../.github/workflows/deploy.yml) builds it when `app/` changes and starts it with a health check (`/_stcore/health`) and rollback. The image holds no secrets: on every start `start.sh` writes `secrets.toml` from Parameter Store and mounts it read-only, with `api_url` set to the environment's API inside the instance (`http://api-<environment>:8000`) and `api_key` to that environment's `LOANSIGHT_API_KEY`. `analyst_email` is never set there, so reviews stay off on the hosted app until Streamlit's own sign-in (`[auth]`, `st.login`) is added ([Environments](../docs/operations.md#environments), [Secrets](../docs/operations.md#secrets)).

```bash
docker build -f app/Dockerfile -t loansight-app .   # from the repo root
```

## How it is built

`Home.py` is the router. It registers the pages with `st.navigation` in three sidebar sections after Home: Work the list (payment-trouble list, review queues, confirmed loans, loan detail), The book (portfolio, fairness, Ask LoanSight) and The model (releases and model). It draws the sidebar every page shares, then runs the page picked. The sidebar holds the release selector (from `GET /releases`, the live release by default) and Find a loan, which opens loan detail for any loan ID. The release picked there is the `release` every page sends.

In every loan table the Loan ID is a link, `loan?loan_id=…&release=…`. Streamlit opens table links in a new tab, so the link carries the release: a new tab starts on the release in its address (`?release=`) instead of the live one.

| Page | File | API calls |
|---|---|---|
| Home | `app_pages/home.py` | `GET /health` |
| Payment-trouble list | `app_pages/payment_trouble.py` | `GET /watchlist/summary`, `GET /watchlist/movement`, `GET /watchlist` (one page, or every row as CSV) |
| Review queues | `app_pages/review_queues.py` | `GET /review-queue?tier=`, `POST /watchlist/{loan_id}/review` |
| Confirmed loans | `app_pages/confirmed_loans.py` | `GET /reviews` (one page, or every row as CSV) |
| Loan detail | `app_pages/loan_detail.py` | `GET /loans/{loan_id}`, `POST /watchlist/{loan_id}/review`, `POST /explain` |
| Portfolio | `app_pages/portfolio.py` | `GET /portfolio/summary` (by year, state or metro; at the selected release and at the latest complete one), `GET /releases` |
| Fairness | `app_pages/fairness.py` | `GET /fairness?group_type=` |
| Ask LoanSight | `app_pages/ask.py` | `POST /ask` |
| Releases and model | `app_pages/releases_model.py` | `GET /releases`, `GET /model/registry`, `GET /model/design-check` |

- **Payment-trouble list.** A card per tier gives its count and whether the rule or the model orders it at this release (`tier_order` from `/releases`). Below is what changed since the previous release: headline counts (new to the list, worse tier, better tier, same tier, recovered, defaulted, paid off or left) from `list_movement`, with the full from/to table in an expander. That table is HTML rather than `st.dataframe` so each cell can carry a tooltip saying what its number means, and each header says what its row or column holds. Then the groups ("Where the trouble is"; a missing change or default rate shows "—") and the loans themselves, 100 per page, with filters for tier, group (its own Filter by picker, apart from the groups table's Group by), change since the previous release, status at the previous release and loan ID. "What happened" appears only for past releases.
- **Review queues.** One queue per tier, with a progress bar for the picked tier: how many of its loans have a review for the release (from the queue's `reviewed` and `tier_loans`) and how many you reviewed in this session. The page shows one loan at a time with an optional note, Confirm, and Dismiss, which asks first in a dialog. "Left to review" counts the tier's loans with no review yet, so it drops with each decision; the queue table always shows the next 50 and refills. Pick the loan from the list on the left, or click any cell of its row in the queue table (single-cell selection, so there is no checkbox column); the table's highlight follows the loan on the left. After a decision the next loan still to review comes up, with a toast naming the decision. The API drops a reviewed loan from its queue, so the page keeps the loans you reviewed in session state and shows them in the table where they were, greyed, with their status (✓ Confirmed, ✗ Dismissed; the rest are Waiting). Click one to see its decision and change it. "Clear reviewed" takes them all out of the table in one click. The session count is kept until you reload the page. There is no status filter: reviewed loans are on Confirmed loans. Open loan detail, or a loan ID in the queue table, shows the whole loan.
- **Confirmed loans.** Every reviewed loan with its decision, reviewer and time, its tier and probability then and at the live release, and its outcome so far, with the count that defaulted. Filters: decision (confirmed by default), release reviewed for, reviewer. CSV download. A loan ID opens the loan at the release it was reviewed for.
- **Loan detail.** Why the loan is flagged (or where it stands when it isn't on the list), its origination details, the 36-month payment chart, its tier across releases, the Risk Explainer and, for past releases, what happened. It says so when the loan is unknown, not active at the release, or not on the list. Confirm and Dismiss show while the loan is in its tier's queue, or to change a decision already made for that release. The loan ID goes in the address (`?loan_id=`), so a loan's page can be shared.
- **Portfolio.** Filters for acquisition year and state. Cards: active loans and their balance, loans on the list, "Defaulted in 12 months": the share of loans active at the newest release whose 12 months are over that defaulted within those 12 months, with both months spelled out in its caption (e.g. "Share of loans active in June 2025 that defaulted by June 2026") (the selected release's own rate is unknown for the live release and partial while its 12 months run), and "Median probability", the median probability of default on the list (`pd_p50`). Charts: default rate by acquisition year and for the 15 states with the most active loans, titled with that same sentence, with a dashed line at the all-states rate (both at the latest complete release), the list by tier and acquisition year, and the share of active loans on the list at every served release, on an axis from 0 to twice its highest value (at most 100%). A table by acquisition year, state or metro. The wireframe's hidden-risk card and histogram are gone with the hidden-risk list.
- **Fairness.** States what the page can and cannot show: HMDA bands describe metro areas, not borrowers. Pick the list or the review queues (`scope`) and the grouping (metro band by minority share, state, or metro band by applicants 62+). The table has active loans, flagged, flag rate, precision, recall and the gap against all loans, with an all-loans row rebuilt from the groups' counts (flagged defaults = precision × flagged; the group's defaults = actual rate × active). Precision and recall read "not yet known" until the release's outcomes are complete. A bar chart of the flag rate per group with a line at the all-loans rate.
- **Ask LoanSight.** A chat. Each answer shows who answered (Portfolio Analyst, Risk Explainer, or refused), the grounding check and the row count, then the answer, the rows with a CSV download, and the SQL in an expander (open when the query failed, with the last SQL tried). The Risk Explainer's answers link to the loan and list their sources. A question that would scan too many rows asks first; Run it anyway sends it again with the `confirm_token`. Three suggested questions, a 500-character limit, and the conversation is kept until you clear it or reload. The wireframe's "Answer looks wrong" button is left out: the API has no endpoint for it.
- **Releases and model.** Every served release with its outcome status, how many of its 12 months the data covers, the model that scored it, the champion check and each tier's order. Every retrain from `/model/registry`: training and held-out releases, C, PR AUC, the champion check's counts, calibration, the decision and why. The order check for a picked retrain: defaults in each tier's first 50 on the held-out release, model order against the rule. The rule-0 card shows the 14-release design check (R4) from `/model/design-check`: Confirmed or Not confirmed, the difference in defaults over the r2 order, and a caption with the releases, the model specification, both counts and the 95% interval. It takes the verdict on the loans outside the development sample; when the rows hold more than one specification, the one whose first 50s by the model held the most defaults (R4's input decision, which kept `L43`). It shows "Not published" when the serving file has no such rows (until `export_serving` copies them, D7) or the API has no endpoint (404).

  ![The rule-0 card on the fixture: Confirmed, +340 defaults over the r2 order](../docs/images/screenshots/releases-and-model-rule0.png)

Every table's column headers have a ? tooltip saying what the column holds (`help=` in its column config, built by `ui.with_help` from the help text in `fmt` and `reports`). "Change since previous" follows the loan's place in the whole list (`rank`), not its tier: Moved up the list, Moved down the list, Same place or New.

When the API does not answer, or answers with a server error, a page shows "LoanSight data service is not responding" and nothing else, never stale data.

**Who is reviewing.** Reviews send the analyst's email in `X-Analyst`. The app takes it from `st.user.email`, then from `analyst_email` in `secrets.toml`; without either, Confirm and Dismiss are turned off. Since Streamlit 1.42, `st.user` holds the viewer only when the app configures its own sign-in (`[auth]` in its secrets, `st.login`). Until Google sign-in is added, reviews work in local runs with `analyst_email` and are turned off on the hosted app.

## Tests

`make test-app` runs the AppTests in `tests/`, one file per page plus `test_home.py` for the sidebar and the API-down banner, and unit tests for `loansight_app/fmt.py` and `loansight_app/reports.py`. The AppTests seed `tests/fake_api.py` in place of the HTTP client. Its `/model/design-check` answer is `tests/recordings/design_check.json`, the API's response on R4's rows; `api/tests/test_design_check.py` fails if the two differ. It answers in the shapes of [`docs/api/openapi.yaml`](../docs/api/openapi.yaml) and keeps the queue rules (backfill after a review, 409 outside the queue, 422 for a note over 1,000 characters), so the pages are tested against the contract rather than a running API.
