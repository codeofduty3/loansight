"""LoanSight Streamlit app. Run locally with ``make app``.

The API URL and key come from Streamlit secrets (``app/.streamlit/secrets.toml`` locally;
on the hosted app ``start.sh`` writes it from Parameter Store). This file is the router: it draws
the shared sidebar (release selector and Find a loan) and then runs the page picked.
"""

import streamlit as st

from loansight_app import ui

st.set_page_config(page_title="LoanSight", page_icon=":material/home_work:", layout="wide")

page = st.navigation(
    [
        st.Page("app_pages/home.py", title="Home", icon=":material/home:", default=True),
        st.Page(
            "app_pages/payment_trouble.py",
            title="Payment-trouble list",
            icon=":material/list_alt:",
            url_path="payment-trouble",
            help=(
                "Loans behind on payments or recently late, by tier: what changed, "
                "where they are, and every loan."
            ),
        ),
        st.Page(
            "app_pages/review_queues.py",
            title="Review queues",
            icon=":material/fact_check:",
            url_path="review-queues",
            help=(
                "Each tier's next 50 unreviewed loans. Confirm or dismiss each flag; "
                "the next loan takes its place."
            ),
        ),
        st.Page(
            "app_pages/confirmed_loans.py",
            title="Confirmed loans",
            icon=":material/verified:",
            url_path="confirmed-loans",
            help=(
                "Every reviewed loan: who decided and when, where it is now, "
                "and whether it has defaulted since."
            ),
        ),
        st.Page(
            "app_pages/loan_detail.py",
            title="Loan detail",
            icon=":material/description:",
            url_path="loan",
            help=(
                "Everything about one loan at the selected release: why it is flagged, "
                "its details and history."
            ),
        ),
    ]
)
ui.sidebar()
page.run()
