"""LoanSight Streamlit app. Run locally with ``make app``.

The API URL and key come from Streamlit secrets (``app/.streamlit/secrets.toml`` locally;
on the hosted app ``start.sh`` writes it from Parameter Store). This file is the router: it draws
the shared sidebar (reviewer and, on every page but Home, the release) and, on Home, the release
bar at the top of the page, then runs the page picked. First, the
reviewer gate asks who is reviewing, and the app remembers the answer in the browser.
"""

import streamlit as st

from loansight_app import ui

st.set_page_config(page_title="LoanSight", page_icon=":material/home_work:", layout="wide")

# Before any page or the sidebar: who is reviewing. Stops the run until a reviewer is known.
ui.reviewer_gate()

home = st.Page("app_pages/home.py", title="Home", icon=":material/home:", default=True)

# Sections, in the order a servicer works: the list first, then the book, then the model.
sections = (
    {
        "": [home],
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
                help=("Flag rate, precision and recall of the list and the review queues by state."),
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

# The navigation is drawn below, in our own order, so the release selector can sit above the reviewer.
# Streamlit's own sidebar navigation always comes first, so it is hidden here and the links are drawn with page_link.
page = st.navigation(sections, position="hidden")
for section, pages in sections.items():
    if section:
        st.sidebar.caption(section)
    for pg in pages:
        st.sidebar.page_link(pg, label=pg.title, icon=pg.icon, help=pg.help or None)
ui.release_bar(at_top=page is home)  # in the sidebar above the reviewer, except on Home (main area)
ui.sidebar()  # the reviewer, at the bottom
page.run()
