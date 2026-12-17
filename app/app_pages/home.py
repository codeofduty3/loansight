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
    "Pick a release at the top of the page. Find any loan on the Loan detail page."
)
work, book, model = st.columns(3)
with work.container(border=True):
    st.markdown("**Work the list**")
    st.page_link("app_pages/payment_trouble.py", label="Payment-trouble list", icon=":material/list_alt:")
    st.page_link("app_pages/review_queues.py", label="Review queues", icon=":material/fact_check:")
    st.page_link("app_pages/confirmed_loans.py", label="Confirmed loans", icon=":material/verified:")
    st.caption("Loan detail opens on the riskiest loan on the list, and takes any loan ID.")
with book.container(border=True):
    st.markdown("**The book**")
    st.page_link("app_pages/portfolio.py", label="Portfolio", icon=":material/donut_small:")
    st.page_link("app_pages/fairness.py", label="Fairness", icon=":material/balance:")
    st.page_link("app_pages/ask.py", label="Ask LoanSight", icon=":material/forum:")
with model.container(border=True):
    st.markdown("**The model**")
    st.page_link("app_pages/releases_model.py", label="Releases and model", icon=":material/history:")
