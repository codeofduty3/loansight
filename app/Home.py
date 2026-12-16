"""LoanSight Streamlit app. Run locally with ``make app``.

The API URL and key come from Streamlit secrets (``app/.streamlit/secrets.toml`` locally;
on the hosted app ``start.sh`` writes it from Parameter Store). This file is the router: it draws
the shared sidebar (release selector and Find a loan) and then runs the page picked. First, the
reviewer gate asks who is reviewing, and the app remembers the answer in the browser.
"""

import streamlit as st

from loansight_app import ui

st.set_page_config(page_title="LoanSight", page_icon=":material/home_work:", layout="wide")

# Before any page or the sidebar: who is reviewing. Stops the run until a reviewer is known.
ui.reviewer_gate()

# Sections, in the order a servicer works: the list first, then the book, then the model.
page = st.navigation(
    {
        "": [
            st.Page("app_pages/home.py", title="Home", icon=":material/home:", default=True),
        ],
        "Work the list": [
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
        ],
        "The book": [
            st.Page(
                "app_pages/portfolio.py",
                title="Portfolio",
                icon=":material/donut_small:",
                url_path="portfolio",
                help=(
                    "The book at the selected release: its size, the list, "
                    "and default rates by year and state."
                ),
            ),
            st.Page(
                "app_pages/fairness.py",
                title="Fairness",
                icon=":material/balance:",
                url_path="fairness",
                help=(
                    "Flag rate, precision and recall of the list and the review queues "
                    "by state and metro band."
                ),
            ),
            st.Page(
                "app_pages/ask.py",
                title="Ask LoanSight",
                icon=":material/forum:",
                url_path="ask",
                help="Ask about the portfolio or why a loan was flagged. Shows the SQL behind each answer.",
            ),
        ],
        "The model": [
            st.Page(
                "app_pages/releases_model.py",
                title="Releases and model",
                icon=":material/history:",
                url_path="releases-model",
                help="Every served release and every retrain, with the champion check and the order check.",
            ),
        ],
    }
)
ui.sidebar()
page.run()
