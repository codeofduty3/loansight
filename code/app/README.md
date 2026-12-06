# LoanSight PoC app (`code/app`)

A Streamlit UI over the AI service in `code/ai`. It runs everything in one process: the model,
the MCP data server (as a subprocess), the LangGraph agents and the RAG index. You don't need Docker
or a separate API.

| Tab | What it shows | LLM? |
|---|---|---|
| What-if scorer | PD, risk decile, top drivers for a hypothetical loan; optional AI explanation | only for "Explain" |
| Portfolio dashboard | Default rate vs. predicted PD by vintage, default rate by risk decile and by state, highest-risk loans | no |
| Ask LoanSight | Chat: question → SQL (validated, read-only via MCP) → grounded answer, with the SQL and result table | yes |
| Explain a loan | Score, drivers and a grounded explanation citing the Fannie Mae Selling Guide | yes |
| About | Architecture, service health, model test metrics, agent graph | no |

Without an LLM key the app still works: scoring and the dashboard need no LLM, and the agents return
their deterministic fallbacks.

The app reads the artifacts in `demo/` (serving snapshot, model, guidance index; ~4 MB). They are
currently built from **synthetic** data, and the app shows a banner saying so.

## Run locally

```bash
cd code/ai
uv venv --python 3.11 .venv && uv pip install --python .venv/bin/python -e . streamlit
echo 'GROQ_API_KEY=gsk_...' >> .env           # free key from console.groq.com
cd ../..
code/ai/.venv/bin/streamlit run code/app/streamlit_app.py   # http://localhost:8501
```

## Real Fannie Mae data (what the PoC was tested with)

Julio's ingestion code (`code/ingestion`) downloads each quarter from the Fannie Mae API and keeps a
20% loan sample. Its credentials live in `code/ingestion/.env` (`FANNIE_CLIENT_ID`,
`FANNIE_CLIENT_SECRET`, plus the endpoint settings), the same values as `FNMA_*` in `code/ai/.env`.

```bash
# 1. 20% samples via Julio's sampler (~1 GB download for 2 quarters, about 3 minutes)
cd code/ingestion
set -a && . ./.env && set +a && export SHARED_DIR=$HOME/fannie_work
PYTHONPATH=src ../ai/.venv/bin/python -m loansight.sample_fannie 2019Q1 2020Q1 --out-dir ~/fannie_raw

# 2. gold -> model -> scores -> snapshot (about 30 seconds)
cd ../ai
.venv/bin/python -m loansight_ai.data.build_gold --quarters 2019Q1 2020Q1
.venv/bin/python -m loansight_ai.models.train --train-quarters 2019Q1 --test-quarters 2020Q1
.venv/bin/python -m loansight_ai.models.score_batch
.venv/bin/python -m loansight_ai.data.build_snapshot
.venv/bin/python -m loansight_ai.rag.ingest            # only if var/rag does not exist yet

# 3. package for the app (var/ is gitignored), then run the app on it
.venv/bin/python ../app/package_demo.py --var-dir var --out var/demo_real --source fannie_mae \
    --description "Fannie Mae SF Loan Performance, 20% sample, 2019Q1 + 2020Q1"
cd ../.. && LOANSIGHT_DEMO_DIR=code/ai/var/demo_real code/ai/.venv/bin/streamlit run code/app/streamlit_app.py
```

To ship real data in the hosted app, package it into `code/app/demo` instead (`--out` omitted). The repo
is public, so check the Fannie Mae terms of use before you commit it.

## Deploy on Streamlit Community Cloud (free)

1. Push the branch that contains `code/app/demo/` to GitHub.
2. Go to share.streamlit.io and sign in with GitHub. Click **Create app** → **Deploy a public app from GitHub**.
3. Repository `codeofduty3/loansight`, your branch, main file path `code/app/streamlit_app.py`.
4. **Advanced settings**: Python **3.11**. Secrets: paste the lines from `.streamlit/secrets.toml.example`
   with your real key.
5. Deploy. The first start takes a few minutes: it installs the requirements and downloads the
   67 MB embedding model.
6. Share the app URL with the TA or professor. The app sleeps after a period without visitors;
   opening it wakes it up in about a minute.
