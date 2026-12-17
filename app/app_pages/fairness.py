"""Fairness: whether the list, or the review queues, flag some states more than others, and whether
their flags are as accurate there. Aggregates only: no loan carries a borrower's race, ethnicity or age."""

import altair as alt
import streamlit as st

from loansight_app import fmt, reports, ui

release = ui.require_release()
rel = release["release"]
c = ui.client()

st.title("Fairness")
st.caption(
    "Whether the list flags some states more than others, and whether its flags are as accurate in each."
)

with st.container(border=True):
    st.markdown(
        "**What this page shows, and what it does not.** One row per state, and a last row for all loans. "
        "It does not split loans into thirds of metro areas by minority share or by applicants aged 62 or "
        "older: a third names no area, so it cannot say which areas or groups it holds. "
        "Fannie Mae does not publish a borrower's race, ethnicity or age, and LoanSight never infers them. "
        "None of these groups is a model input."
    )

scope = st.selectbox("Flagged by", list(reports.SCOPES), format_func=reports.SCOPES.get, key="fr_scope")

report = ui.fetch(c.fairness, rel, "state")
rows = report.get("rows") or []
frame = reports.fairness_frame(rows, scope)
if frame.empty:
    st.info(f"No fairness rows for {fmt.release_label(rel)}.")
    st.stop()

status = next((r.get("outcome_status") for r in rows), release.get("outcome_status"))
left, right = st.columns([3, 2], gap="large")
with left.container(border=True):
    st.subheader("Flag rate, precision and recall by state")
    st.dataframe(
        frame,
        hide_index=True,
        width="stretch",
        height=min(36 * (len(frame) + 1) + 2, 520),
        column_config=ui.with_help(
            frame,
            reports.fairness_help(scope),
            {
                "Flag rate": st.column_config.NumberColumn(format="percent"),
                "Precision": st.column_config.TextColumn(alignment="right"),
                "Recall": st.column_config.TextColumn(alignment="right"),
                "Gap vs all loans (points)": st.column_config.TextColumn(alignment="right"),
            },
        ),
    )
    note = {
        "unknown": "This is the live release, so precision and recall are not known yet.",
        "so_far": "This release's 12 months are still running, so precision and recall are not known yet.",
        "complete": "Precision and recall use the release's complete 12-month outcomes.",
    }.get(status, "")
    st.caption(
        "Precision: share of flagged loans that defaulted within 12 months (low means false alarms). "
        "Recall: share of the state's defaults that were flagged (low means misses). Gap: the state's flag "
        f"rate minus the all-loans rate, in points. {note}"
    )

with right.container(border=True):
    st.subheader("Flag rate by state")
    states = frame[frame["State"] != reports.ALL_LOANS].head(15)  # the 15 states with the most active loans
    overall = float(frame.loc[frame["State"] == reports.ALL_LOANS, "Flag rate"].iloc[0])
    data = [
        {"State": s, "Flag rate": float(r)} for s, r in zip(states["State"], states["Flag rate"], strict=True)
    ]
    bars = (
        alt.Chart(alt.Data(values=data))
        .mark_bar(color="#1f77b4")
        .encode(
            y=alt.Y("State:N", sort=None, title="State"),
            x=alt.X("Flag rate:Q", axis=alt.Axis(format="%"), title="Flag rate (% of active loans)"),
            tooltip=["State:N", alt.Tooltip("Flag rate:Q", format=".1%")],
        )
    )
    line = (
        alt.Chart(alt.Data(values=[{"All loans": overall}]))
        .mark_rule(color="#d62728", strokeDash=[4, 3])
        .encode(x="All loans:Q", tooltip=[alt.Tooltip("All loans:Q", format=".1%", title="All loans")])
    )
    st.altair_chart((bars + line).properties(height=max(160, 34 * len(data))), width="stretch")
    st.caption(
        f"Dashed red line: the all-loans flag rate, {fmt.pct(overall)}. "
        "The 15 states with the most active loans."
    )
