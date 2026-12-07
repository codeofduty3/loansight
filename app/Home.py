"""LoanSight Streamlit app. Run locally with ``make app``.

The API URL and key come from Streamlit secrets (``app/.streamlit/secrets.toml`` locally,
the app's Secrets settings on Streamlit Community Cloud).
"""

import streamlit as st

from loansight_app.api_client import LoanSightClient

st.set_page_config(page_title="LoanSight", layout="wide")
st.title("LoanSight")
st.caption("Mortgage default early warning on Fannie Mae loan performance data")

try:
    client = LoanSightClient(st.secrets["api_url"], st.secrets["api_key"])
    health = client.health()
    st.success(f"API status: {health['status']}")
except Exception as exc:  # the page must still render when the API is down
    st.warning(f"API not reachable yet: {exc}")

st.markdown(
    "Pages arrive in issues U1 and U2: payment-trouble list, hidden-risk list, loan detail, "
    "portfolio, fairness, Ask LoanSight, and releases and model."
)
