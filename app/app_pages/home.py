"""Start page: what LoanSight is, the API's health and links to the pages."""

import httpx
import streamlit as st

from loansight_app import ui
from loansight_app.api_client import APIError

st.title("LoanSight")
st.caption("Mortgage default early warning on Fannie Mae loan performance data")

try:
    health = ui.client().health()
    status = health.get("status", "unknown")
    if status == "ok":
        st.success(f"API status: {status}")
    else:
        st.warning(f"API status: {status}")
except (APIError, httpx.HTTPError, KeyError) as exc:  # the page must still render when the API is down
    st.warning(f"API not reachable yet: {exc}")

st.markdown(
    "Flags and scores are signals for analysts to look at, never credit decisions. "
    "Pick a release and find any loan from the sidebar."
)
st.page_link("app_pages/payment_trouble.py", label="Payment-trouble list", icon=":material/list_alt:")
st.page_link("app_pages/review_queues.py", label="Review queues", icon=":material/fact_check:")
st.page_link("app_pages/confirmed_loans.py", label="Confirmed loans", icon=":material/verified:")
