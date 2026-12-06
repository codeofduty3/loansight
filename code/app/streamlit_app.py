"""LoanSight PoC demo (Streamlit). Runs the whole AI service in-process: no separate API server.

    streamlit run code/app/streamlit_app.py

How it is wired:
* ``code/ai`` is put on ``sys.path`` (and on PYTHONPATH for the MCP subprocess).
* The FastAPI app from ``loansight_ai.api.routes`` is started once per process through Starlette's
  in-process client (lifespan = MCP subprocess + LLM gateway + model), so the UI calls exactly the
  same /score, /ask, /explain and /health code a deployed API would.
* Demo artifacts (serving snapshot, model, guidance index) live in ``code/app/demo`` and are copied
  to a temp dir at startup, so logs and the LLM cache never write into the repo.
* LLM keys: ``st.secrets`` on Streamlit Community Cloud, or ``code/ai/.env`` locally.
"""

from __future__ import annotations

import json
import os
import random
import shutil
import sys
import tempfile
from pathlib import Path

import altair as alt
import duckdb
import pandas as pd
import streamlit as st

APP_DIR = Path(__file__).resolve().parent
AI_DIR = APP_DIR.parent / "ai"
# Artifacts to serve. Override with LOANSIGHT_DEMO_DIR (e.g. real-data artifacts kept out of Git).
DEMO_DIR = Path(os.environ.get("LOANSIGHT_DEMO_DIR") or APP_DIR / "demo").expanduser().resolve()
WORK_DIR = Path(tempfile.gettempdir()) / "loansight_demo"

RISK_UP, RISK_DOWN = "#ec4647", "#257de0"          # diverging pair (red = raises risk, blue = lowers)
SERIES = ["#257de0", "#f47230"]                     # categorical slots 1-2

st.set_page_config(page_title="LoanSight PoC", page_icon="🏠", layout="wide")


# --------------------------------------------------------------------------- backend (once per process)
def _configure_env() -> None:
    try:
        secrets = {k: st.secrets[k] for k in ("GROQ_API_KEY", "OPENROUTER_API_KEY") if k in st.secrets}
    except Exception:  # no secrets.toml locally: code/ai/.env is used instead
        secrets = {}
    for k, v in secrets.items():
        os.environ.setdefault(k, str(v))

    if WORK_DIR.exists():
        shutil.rmtree(WORK_DIR)  # fresh copy: never mix artifacts from a previous run
    shutil.copytree(DEMO_DIR, WORK_DIR)
    os.environ.setdefault("LOANSIGHT_VAR_DIR", str(WORK_DIR))
    os.environ.setdefault("LOANSIGHT_RAG_DIR", str(WORK_DIR / "rag"))
    local_hf = AI_DIR / "var" / "hf_cache"
    os.environ.setdefault("LOANSIGHT_HF_CACHE_DIR", str(local_hf if local_hf.exists() else WORK_DIR / "hf_cache"))
    os.environ["PYTHONPATH"] = os.pathsep.join(filter(None, [str(AI_DIR), os.environ.get("PYTHONPATH")]))
    if str(AI_DIR) not in sys.path:
        sys.path.insert(0, str(AI_DIR))


@st.cache_resource(show_spinner="Starting the AI service (model, MCP server, guidance index)...")
def backend():
    _configure_env()
    from fastapi.testclient import TestClient  # in-process ASGI client with a persistent event loop

    from loansight_ai.api.routes import create_app

    client = TestClient(create_app(), raise_server_exceptions=False)
    client.__enter__()  # runs the lifespan (starts MCP subprocess); kept open for the process lifetime
    return client


def api(method: str, path: str, payload: dict | None = None) -> dict:
    r = backend().request(method, path, json=payload)
    try:
        body = r.json()
    except ValueError:
        body = {"detail": r.text}
    if r.status_code >= 400:
        body = {"status": "error", "answer": f"HTTP {r.status_code}: {body.get('detail', body)}"}
    return body


def pointer() -> dict:
    return json.loads((WORK_DIR / "serving" / "current.json").read_text())


@st.cache_data(show_spinner=False)
def query(sql: str, data_version: str) -> pd.DataFrame:
    path = WORK_DIR / "serving" / pointer()["path"]
    with duckdb.connect(str(path), read_only=True) as con:
        return con.execute(sql).df()


@st.cache_data(show_spinner=False)
def model_metrics(model_version: str) -> dict:
    return json.loads((WORK_DIR / "models" / model_version / "metrics.json").read_text())


def demo_info() -> dict:
    p = DEMO_DIR / "demo_info.json"
    return json.loads(p.read_text()) if p.exists() else {}


def pct(x) -> str:
    return "n/a" if x is None or pd.isna(x) else f"{100 * x:.2f}%"


# --------------------------------------------------------------------------- shared widgets
def driver_chart(drivers: list[dict]) -> None:
    df = pd.DataFrame(drivers)
    if df.empty:
        return
    df["effect"] = df["direction"].map({"increases_risk": "Raises risk", "decreases_risk": "Lowers risk"})
    df["value_str"] = df["value"].astype(str)
    df = df.drop(columns=["value"])  # mixed str/number column: keep the string copy only
    chart = (
        alt.Chart(df)
        .mark_bar(cornerRadiusEnd=4, height=18)
        .encode(
            x=alt.X("contribution_logodds:Q", title="Contribution to log-odds of default"),
            y=alt.Y("label:N", sort=None, title=None),
            color=alt.Color("effect:N", scale=alt.Scale(domain=["Raises risk", "Lowers risk"],
                                                        range=[RISK_UP, RISK_DOWN]), legend=alt.Legend(title=None)),
            tooltip=[alt.Tooltip("label:N", title="Feature"), alt.Tooltip("value_str:N", title="Value"),
                     alt.Tooltip("reference:Q", title="Training median", format=",.2f"),
                     alt.Tooltip("contribution_logodds:Q", title="Log-odds", format="+.3f")],
        )
        .properties(height=34 * len(df) + 30)
    )
    st.altair_chart(chart, width="stretch")


def score_tiles(score: dict) -> None:
    c1, c2, c3 = st.columns(3)
    c1.metric("Probability of default (36 mo)", pct(score["pd_calibrated"]))
    c2.metric("Risk decile (1 = lowest)", f"{score['risk_decile']} / 10")
    c3.metric("Reference base rate", pct(score["reference_base_rate"]))


def show_explanation(res: dict) -> None:
    ex = res.get("explanation")
    status = res.get("status")
    if not ex:
        (st.warning if status in ("clarify", "fallback") else st.info)(res.get("answer") or "No explanation.")
    else:
        st.markdown(f"**Summary.** {ex['summary']}")
        for d in ex.get("drivers", []):
            cites = ", ".join(f"`{c}`" for c in d.get("citation_ids", []))
            st.markdown(f"- {d['explanation']}" + (f"  \n  <small>sources: {cites}</small>" if cites else ""),
                        unsafe_allow_html=True)
        if ex.get("caveats"):
            st.caption(f"Caveats: {ex['caveats']}")
    if res.get("citations"):
        st.markdown("**Fannie Mae Selling Guide sources**")
        for c in res["citations"]:
            st.markdown(f"- `{c['chunk_id']}` [{c['section_id']} {c['title']}]({c['url']})")
    meta_line(res)


def meta_line(res: dict) -> None:
    u = res.get("usage") or {}
    bits = [f"status **{res.get('status')}**"]
    if res.get("route"):
        bits.append(f"route **{res['route']}**")
    if res.get("grounded") is not None:
        bits.append("grounded ✅" if res["grounded"] else "grounded ❌")
    if res.get("fallback_used"):
        bits.append("deterministic fallback")
    if u:
        bits.append(f"{u.get('llm_calls', 0)} LLM calls, {u.get('prompt_tokens', 0) + u.get('completion_tokens', 0):,} tokens "
                    f"({', '.join(u.get('models') or []) or 'cache'})")
    if res.get("latency_ms") is not None:
        bits.append(f"{res['latency_ms'] / 1000:.1f}s")
    st.caption(" · ".join(bits))
    for w in res.get("warnings") or []:
        st.caption(f"⚠️ {w}")


# --------------------------------------------------------------------------- page
backend()
ptr = pointer()
dv, mv = ptr["data_version"], ptr["model_version"]
info = demo_info()

st.title("LoanSight: mortgage default-risk analytics (PoC)")
src = info.get("source", "unknown")
if src == "synthetic":
    st.warning("Demo data is **synthetic** (simulated with the same schema as Fannie Mae loan-level data). "
               "Numbers illustrate the pipeline, not the real market.", icon="🧪")
else:
    st.caption(f"Data: {info.get('description', src)}")
st.caption(f"Snapshot `{dv}` · model `{mv}` · quarters {ptr.get('quarters')} · "
           "Analytics only; not a credit decision.")

tab_score, tab_dash, tab_ask, tab_explain, tab_about = st.tabs(
    ["🎚️ What-if scorer", "📊 Portfolio dashboard", "💬 Ask LoanSight", "🔎 Explain a loan", "ℹ️ About"])

# --------------------------------------------------------------------------- 1. what-if scorer
with tab_score:
    st.subheader("Score a hypothetical loan")
    st.caption("Logistic regression on origination-time features. Runs instantly; no LLM involved.")
    with st.form("whatif"):
        a, b, c = st.columns(3)
        credit = a.slider("Credit score", 300, 850, 740)
        ltv = a.slider("Loan-to-value (%)", 1, 120, 80)
        dti = a.slider("Debt-to-income (%)", 0, 65, 36)
        rate = b.number_input("Interest rate (%)", 0.0, 20.0, 4.5, 0.125)
        upb = b.number_input("Loan amount (USD)", 1_000, 5_000_000, 300_000, 10_000)
        term = b.selectbox("Term (months)", [360, 240, 180, 120], index=0)
        purpose = c.selectbox("Purpose", ["P", "C", "R"],
                              format_func={"P": "Purchase", "C": "Cash-out refinance", "R": "No-cash-out refinance"}.get)
        occ = c.selectbox("Occupancy", ["P", "S", "I"],
                          format_func={"P": "Principal residence", "S": "Second home", "I": "Investor"}.get)
        fthb = c.selectbox("First-time homebuyer", ["N", "Y"])
        submitted = st.form_submit_button("Score", type="primary")
    if submitted or "whatif_profile" not in st.session_state:
        st.session_state.whatif_profile = {
            "credit_score": credit, "orig_ltv": ltv, "dti": dti, "orig_interest_rate": rate, "orig_upb": upb,
            "orig_loan_term": term, "loan_purpose": purpose, "occupancy_status": occ, "first_time_homebuyer": fthb}
        st.session_state.pop("whatif_expl", None)
    profile = st.session_state.whatif_profile
    res = api("POST", "/score", profile)
    if "pd_calibrated" not in res:
        st.error(res.get("answer"))
    else:
        score_tiles(res)
        st.markdown("**Top drivers** (coefficient × standardized value; they sum to the model's logit)")
        driver_chart(res["drivers"])
        filled = {k: v for k, v in (res.get("defaults_applied") or {}).items() if v is not None}
        if filled:
            st.caption("Fields not set were filled with training defaults: "
                       + ", ".join(f"{k}={v}" for k, v in filled.items()))
        if st.button("✨ Explain this profile with AI (Risk Explainer agent + Selling Guide)"):
            with st.spinner("Scoring, retrieving Selling Guide passages, writing a grounded explanation..."):
                st.session_state.whatif_expl = api("POST", "/explain", {"profile": profile})
        if st.session_state.get("whatif_expl"):
            show_explanation(st.session_state.whatif_expl)

# --------------------------------------------------------------------------- 2. dashboard
with tab_dash:
    st.subheader("Portfolio overview")
    totals = query("""SELECT count(*) loans, sum(in_conditional_pop::INT) cond,
                             avg(CASE WHEN in_conditional_pop THEN default_flag::INT END) dr,
                             avg(s.pd_calibrated) mean_pd
                      FROM loan_features f JOIN loan_scores s USING (loan_id)""", dv).iloc[0]
    m = model_metrics(mv)
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Loans in snapshot", f"{int(totals.loans):,}")
    k2.metric("Observed default rate (conditional pop.)", pct(totals.dr))
    k3.metric("Mean predicted PD", pct(totals.mean_pd))
    k4.metric("Out-of-time test AUC", f"{m['test']['roc_auc']:.3f}",
              help=f"Trained on {', '.join(m['train']['quarters'])}; tested on later vintages "
                   f"({m['test']['n']:,} loans). Top-decile recall {m['test']['top_decile_recall']:.0%}.")

    left, right = st.columns(2)
    with left:
        st.markdown("**Observed default rate vs. mean predicted PD, by vintage**")
        vq = query("""SELECT acquisition_quarter,
                             sum(defaults) / nullif(sum(conditional_loans), 0) AS "Observed default rate",
                             sum(mean_pd_calibrated * loans) / sum(loans) AS "Mean predicted PD"
                      FROM vintage_summary GROUP BY 1 ORDER BY 1""", dv)
        long = vq.melt("acquisition_quarter", var_name="measure", value_name="rate")
        st.altair_chart(alt.Chart(long).mark_bar(cornerRadiusEnd=4).encode(
            x=alt.X("acquisition_quarter:N", title="Acquisition quarter"),
            xOffset="measure:N",
            y=alt.Y("rate:Q", axis=alt.Axis(format="%"), title=None),
            color=alt.Color("measure:N", scale=alt.Scale(range=SERIES), legend=alt.Legend(orient="bottom", title=None)),
            tooltip=["acquisition_quarter", "measure", alt.Tooltip("rate:Q", format=".2%")],
        ).properties(height=300), width="stretch")
    with right:
        st.markdown("**Observed default rate by predicted risk decile** (does the model rank risk?)")
        dec = query("""SELECT s.risk_decile, avg(f.default_flag::INT) rate, count(*) n
                       FROM loan_features f JOIN loan_scores s USING (loan_id)
                       WHERE f.in_conditional_pop GROUP BY 1 ORDER BY 1""", dv)
        st.altair_chart(alt.Chart(dec).mark_bar(cornerRadiusEnd=4, color=SERIES[0]).encode(
            x=alt.X("risk_decile:O", title="Risk decile (1 = lowest)"),
            y=alt.Y("rate:Q", axis=alt.Axis(format="%"), title=None),
            tooltip=[alt.Tooltip("risk_decile:O", title="Decile"), alt.Tooltip("rate:Q", format=".2%", title="Default rate"),
                     alt.Tooltip("n:Q", format=",", title="Loans")],
        ).properties(height=300), width="stretch")

    st.markdown("**Default rate by state** (conditional population, all vintages)")
    stt = query("""SELECT property_state, sum(loans) loans,
                          sum(defaults) / nullif(sum(conditional_loans), 0) rate
                   FROM vintage_summary GROUP BY 1 HAVING sum(conditional_loans) >= 30 ORDER BY rate DESC""", dv)
    st.altair_chart(alt.Chart(stt).mark_bar(cornerRadiusEnd=4, color=SERIES[0]).encode(
        x=alt.X("property_state:N", sort="-y", title=None),
        y=alt.Y("rate:Q", axis=alt.Axis(format="%"), title=None),
        tooltip=[alt.Tooltip("property_state:N", title="State"), alt.Tooltip("rate:Q", format=".2%", title="Default rate"),
                 alt.Tooltip("loans:Q", format=",", title="Loans")],
    ).properties(height=260), width="stretch")

    st.markdown("**Highest-risk loans** (copy an id into *Explain a loan*)")
    top = query("""SELECT s.loan_id, f.acquisition_quarter, f.property_state, f.credit_score, f.orig_ltv, f.dti,
                          f.orig_interest_rate, round(s.pd_calibrated, 4) AS pd, s.risk_decile,
                          s.driver_1_feature AS top_driver, f.outcome
                   FROM loan_scores s JOIN loan_features f USING (loan_id)
                   ORDER BY s.pd_calibrated DESC LIMIT 25""", dv)
    st.dataframe(top, hide_index=True, width="stretch",
                 column_config={"pd": st.column_config.NumberColumn("PD", format="percent")})

# --------------------------------------------------------------------------- 3. ask
EXAMPLES = [
    "What is the default rate by acquisition quarter?",
    "Which 5 states have the highest default rate in 2019Q1?",
    "Compare average credit score and DTI for defaulted vs non-defaulted loans",
    "How many loans are in each risk decile and what is the observed default rate?",
]
with tab_ask:
    st.subheader("Ask a question about the portfolio")
    st.caption("Portfolio Analyst agent: the LLM writes SQL, the MCP server validates and runs it read-only, "
               "and the answer is checked so every number comes from the result.")
    st.session_state.setdefault("chat", [])
    cols = st.columns(len(EXAMPLES))
    clicked = next((q for col, q in zip(cols, EXAMPLES, strict=True) if col.button(q, width="stretch")), None)
    for turn in st.session_state.chat:
        with st.chat_message("user"):
            st.write(turn["q"])
        with st.chat_message("assistant"):
            r = turn["r"]
            st.markdown(r.get("answer") or "")
            if r.get("sql"):
                with st.expander("SQL that ran"):
                    st.code(r["sql"], language="sql")
            if r.get("rows"):
                with st.expander(f"Result ({r.get('row_count', len(r['rows']))} rows)"):
                    st.dataframe(pd.DataFrame(r["rows"], columns=r["columns"]), hide_index=True)
            meta_line(r)
    q = st.chat_input("e.g. What share of cash-out refinances defaulted?") or clicked
    if q:
        with st.spinner("Routing, writing SQL, running it through MCP, checking the answer..."):
            r = api("POST", "/ask", {"question": q})
        st.session_state.chat.append({"q": q, "r": r})
        st.rerun()

# --------------------------------------------------------------------------- 4. explain a loan
with tab_explain:
    st.subheader("Explain one loan's risk score")
    st.caption("Risk Explainer agent: looks the loan up through MCP, scores it, retrieves relevant Fannie Mae "
               "Selling Guide passages and writes a grounded explanation with citations.")
    if "loan_id" not in st.session_state:
        ids = query("SELECT loan_id FROM loan_scores ORDER BY pd_calibrated DESC LIMIT 50", dv).loan_id.tolist()
        st.session_state.loan_id = random.choice(ids)
    loan_id = st.text_input("Loan id", key="loan_id")
    if st.button("Explain", type="primary"):
        with st.spinner("Explaining..."):
            st.session_state.loan_expl = api("POST", "/explain", {"loan_id": loan_id.strip()})
    res = st.session_state.get("loan_expl")
    if res:
        if res.get("score"):
            score_tiles(res["score"])
        if res.get("loan"):
            with st.expander("Loan record", expanded=False):
                st.json(res["loan"])
        if res.get("score"):
            driver_chart(res["score"]["drivers"])
        show_explanation(res)

# --------------------------------------------------------------------------- 5. about
with tab_about:
    st.subheader("How it works")
    st.markdown("""
- **Data**: Fannie Mae Single-Family Loan Performance data (20% loan-level sample) → gold table `loan_features`
  with a 36-month default label (90+ days delinquent outside forbearance, or a default zero-balance code).
- **Model**: L2 logistic regression on 16 origination features, out-of-time validation (train 2019Q1, test
  later vintages), Platt calibration, risk deciles. Drivers = coefficient × standardized value.
- **Serving snapshot**: one versioned, read-only DuckDB file (`loan_features`, `loan_scores`, `vintage_summary`, data dictionary).
- **MCP server** `loansight-data`: the only way agents touch data (`run_sql`, `get_loan`, `score_loan`,
  `search_guidance`, schema tools). SQL is checked by a sqlglot validator and runs on a locked-down read-only connection.
- **Agents** (LangGraph): router → Portfolio Analyst (text-to-SQL) or Risk Explainer (score + RAG).
  The LLM proposes, code decides; numbers in answers must appear in the evidence; fallback when the LLM is unavailable.
- **RAG**: 11 Fannie Mae Selling Guide sections, local embeddings (bge-small), exact cosine search.
- **LLM**: free tier (Groq `gpt-oss`, OpenRouter fallback). Nothing paid.
""")
    health = api("GET", "/health")
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**Service health**")
        st.json(health)
        if not health.get("llm_providers"):
            st.error("No LLM key configured: the chat and explanations use their deterministic fallbacks. "
                     "Add GROQ_API_KEY to the app's secrets.")
    with c2:
        st.markdown("**Model test metrics (out-of-time)**")
        t = m["test"]
        st.dataframe(pd.DataFrame({
            "metric": ["test loans", "defaults", "ROC AUC", "PR AUC", "Brier (calibrated)", "Top-decile recall"],
            "value": [f"{t['n']:,}", f"{t['defaults']:,}", f"{t['roc_auc']:.3f}", f"{t['pr_auc']:.3f}",
                      f"{t['brier_calibrated']:.4f}", f"{t['top_decile_recall']:.1%}"]}), hide_index=True)
    with st.expander("Agent graph (Mermaid, generated from the code)"):
        st.code(backend().get("/ai/graph").text, language="text")
