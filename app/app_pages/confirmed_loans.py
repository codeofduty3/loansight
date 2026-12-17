"""Confirmed loans: every reviewed loan, when and by whom, where it is now and whether it defaulted."""

import streamlit as st

from loansight_app import fmt, ui
from loansight_app.api_client import APIError

ui.require_release()
c = ui.client()

st.title("Confirmed loans")
st.caption(
    "Every loan an analyst reviewed: the decision, who made it and when, the loan's tier and "
    "probability then and at the live release, and whether it has defaulted since."
)
ui.not_by_servicer()

DECISIONS = {"confirm": "Confirmed", "dismiss": "Dismissed", "all": "All decisions"}
releases = list((st.session_state.get("_release_rows") or {}).keys())

f1, f2, f3 = st.columns(3)
decision = f1.selectbox("Decision", list(DECISIONS), format_func=DECISIONS.get, key="cl_decision")
reviewed_release = f2.selectbox(
    "Reviewed for release",
    [None, *releases],
    format_func=lambda r: "Every release" if r is None else fmt.release_label(r),
    key="cl_release",
)
reviewer = f3.text_input("Reviewer", placeholder="analyst@example.com", key="cl_reviewer").strip()

filters = {"decision": decision, "reviewed_release": reviewed_release, "reviewer": reviewer or None}
page_no = st.session_state.get("cl_page", 1)
try:
    data = ui.fetch(c.reviews, page=page_no, **filters)
except APIError as exc:
    st.error(f"Can't list reviews with these filters: {exc.detail}")
    st.stop()

total, size = data["total"], data["page_size"]
pages = max(1, -(-total // size))
if page_no > pages:
    st.session_state["cl_page"] = 1
    st.rerun()

defaulted = data.get("defaulted") or 0
m1, m2, m3 = st.columns(3)
m1.metric("Reviewed loans", f"{total:,}")
m2.metric("Defaulted since", f"{defaulted:,}")
m3.metric("Share defaulted", fmt.pct(defaulted / total) if total else "—")

title_col, csv_col = st.columns([3, 1])
title_col.markdown(f"**{DECISIONS[decision]}** · page {data['page']} of {pages}, newest decision first")
csv_col.download_button(
    "Download all (CSV)",
    data=lambda: c.reviews_csv(**filters),
    file_name="reviewed-loans.csv",
    mime="text/csv",
    icon=":material/download:",
    disabled=total == 0,
)

frame = fmt.reviews_frame(data["items"])
if frame.empty:
    st.info("No reviewed loans match these filters.")
else:
    st.dataframe(
        frame,
        hide_index=True,
        width="stretch",
        key="cl_table",
        column_config=ui.with_help(
            frame,
            fmt.REVIEW_COLUMNS_HELP,
            {
                "Loan ID": ui.loan_id_column(),
                "Probability then": st.column_config.NumberColumn(format="percent"),
                "Probability now": st.column_config.NumberColumn(format="percent"),
            },
        ),
    )
    st.caption(
        "Click a loan ID to open the loan at the release it was reviewed for, "
        "where its decision can be changed."
    )
if pages > 1:
    st.number_input("Page", min_value=1, max_value=pages, step=1, key="cl_page")
