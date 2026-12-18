"""Fairness: the HMDA denial rates by metro. Aggregates only: no loan carries a borrower's race,
ethnicity or age."""

import streamlit as st

from loansight_app import fmt, reports, ui

release = ui.require_release()
rel = release["release"]
c = ui.client()

st.title("Fairness")
st.caption("HMDA denial rates by metro, for the release's HMDA year.")
ui.not_by_servicer()

with st.container(border=True):
    st.markdown(
        "**What this page shows, and what it does not.** Denial rates for each HMDA metro, for all "
        "applications and for minority applicants and applicants 62 or older. Fannie Mae does not publish "
        "a borrower's race, ethnicity or age, and LoanSight never infers them. Metro data says how areas "
        "differ; it does not say how any borrower was treated. None of these figures is a model input."
    )

with st.container(border=True):
    st.subheader("Denial rates by metro")
    metros = ui.fetch(c.fairness_metros, rel)
    mframe = reports.metro_frame(metros.get("rows") or [])
    st.caption(
        "HMDA applications in each metro, for the HMDA year behind this release. Each rate is denials over "
        "applications from the same group. The last row adds up every metro in the table."
    )
    if mframe.empty:
        st.info(f"No metro denial rates for {fmt.release_label(rel)}.")
    else:
        percent = st.column_config.NumberColumn(format="percent")
        st.dataframe(
            mframe,
            hide_index=True,
            width="stretch",
            column_config=ui.with_help(
                mframe,
                reports.metro_help(),
                {
                    "Denial rate": percent,
                    "Minority denial rate": percent,
                    "62+ denial rate": percent,
                },
            ),
        )
