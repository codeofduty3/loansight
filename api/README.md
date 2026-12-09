# `api/`: FastAPI service

**Owners:** Dany (read endpoints), Kahan (`/ask`, `/explain`) · **Package:** `loansight_api`

The contract is [`docs/api/openapi.yaml`](../docs/api/openapi.yaml), published at [loansight-api-docs-staging.vercel.app](https://loansight-api-docs-staging.vercel.app). **This is the staging spec, the contract we are building against. It switches to the production link after release.** `tests/test_contract.py` fails if the app has a route the spec doesn't, or a different `operationId`. Change the spec and the code in the same PR.

| Issue | What |
|---|---|
| P1 | `/health` dependency checks, reading `serving/current.json` and switching release |
| P2 | Read endpoints, reviews in SQLite with S3 backup and restore |
| P3 | `/ask` and `/explain`, from `ai/` |

Every endpoint except `/health` goes on the `protected` router in `main.py`, so it requires `X-API-Key`.

```bash
cp api/.env.example api/.env
make api                                  # http://localhost:8000/docs
make test-api
docker build -f api/Dockerfile -t loansight-api .
```
