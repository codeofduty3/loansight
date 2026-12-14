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

Hosted, the app runs as a container on the API instance, one per environment, behind Caddy and a password: `https://staging-app.98-91-144-139.sslip.io` from `staging`, `https://app.98-91-144-139.sslip.io` from `main`. [`Dockerfile`](Dockerfile) installs from `requirements.txt`; the `app` job in [`deploy.yml`](../.github/workflows/deploy.yml) builds it when `app/` changes and starts it with a health check (`/_stcore/health`) and rollback. The image holds no secrets: on every start `start.sh` writes `secrets.toml` from Parameter Store and mounts it read-only, with `api_url` set to the environment's API inside the instance (`http://api-<environment>:8000`) and `api_key` to that environment's `LOANSIGHT_API_KEY`. `analyst_email` is never set there, so reviews stay off on the hosted app until Streamlit's own sign-in (`[auth]`, `st.login`) is added ([Environments](../docs/operations.md#environments), [Secrets](../docs/operations.md#secrets)).

```bash
docker build -f app/Dockerfile -t loansight-app .   # from the repo root
```
