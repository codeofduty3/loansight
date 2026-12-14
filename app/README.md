# `app/`: Streamlit app

**Owner:** Dany · **Entry point:** `app/Home.py` · **Pages:** `app/pages/`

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

On Streamlit Community Cloud: the main file is `app/Home.py`, it installs from `app/requirements.txt`, and the secrets are `api_url` and `api_key`. The `loansight` app tracks `main`; `loansight-staging` tracks `staging`, and each redeploys on every push to its branch. Each app's `api_url` is its environment's API and its `api_key` is that environment's `LOANSIGHT_API_KEY` ([Environments](../docs/operations.md#environments), [Secrets](../docs/operations.md#secrets)).
