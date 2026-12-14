"""Portfolio: how the book looks at the selected release, and its default rates at the latest
release whose 12-month outcomes are complete."""

import altair as alt
import streamlit as st

from loansight_app import fmt, reports, ui

release = ui.require_release()
rel = release["release"]
c = ui.client()
all_releases = ui.releases()
complete = reports.latest_complete(all_releases)
defaulted = reports.defaulted_title(complete)

st.title("Portfolio")
st.caption(
    "How the book looks at the selected release: its size, the payment-trouble list, and default "
    "rates by acquisition year, state and metro. Every loan Fannie Mae acquired from 2019 on that is "
    "active at the release."
)

# The filter choices come from the unfiltered groups.
years = [g["group"] for g in ui.fetch(c.portfolio_summary, rel, "acq_year")["groups"]]
states = sorted(g["group"] for g in ui.fetch(c.portfolio_summary, rel, "state")["groups"])
f1, f2, _ = st.columns([1, 1, 3])
year = f1.selectbox("Acquisition year", [None, *years], format_func=lambda y: "All" if y is None else y)
state = f2.selectbox("State", [None, *states], format_func=lambda s: "All states" if s is None else s)
filters = {"acq_year": int(year) if year else None, "state": state}

now = ui.fetch(c.portfolio_summary, rel, "acq_year", **filters)
totals = now.get("totals") or {}
then = ui.fetch(c.portfolio_summary, complete, "acq_year", **filters) if complete else None
then_totals = (then or {}).get("totals") or {}

k1, k2, k3, k4 = st.columns(4)
with k1.container(border=True):
    st.metric("Active loans", f"{totals.get('active_loans') or 0:,}")
    upb = totals.get("total_upb")
    st.caption(f"${upb / 1e9:,.1f} billion unpaid balance" if upb else "Unpaid balance not available")
with k2.container(border=True):
    on_list = totals.get("trouble_loans") or 0
    st.metric("On the payment-trouble list", f"{on_list:,}")
    st.caption(f"{fmt.pct(reports.share(on_list, totals.get('active_loans')))} of active loans")
with k3.container(border=True):
    if complete:
        st.metric("Defaulted in 12 months", fmt.pct(then_totals.get("default_rate"), 2))
        st.caption(
            f"{defaulted}. {fmt.release_label(complete)} is the newest release whose 12 months are over. "
            f"Loans acquired after {fmt.release_label(complete)} aren't counted."
        )
    else:
        st.metric("12-month default rate", "—")
        st.caption("No served release is 12 months old yet, so no default rate is final.")
with k4.container(border=True):
    median = totals.get("pd_p50")
    st.metric("Median probability", fmt.pct(median, 1))
    st.caption(
        "The model's probability of default in the next 12 months, for the middle loan on the list: "
        "half are above it."
        if median is not None
        else "No model scored this release, so its loans have no probability."
    )

left, right = st.columns(2)
with left.container(border=True):
    st.subheader(f"{defaulted}, by acquisition year")
    if then:
        by_year = ui.fetch(c.portfolio_summary, complete, "acq_year", state=state)["groups"]
        data = [
            {"Year": g["group"], "Default rate": g.get("default_rate"), "Loans": g.get("active_loans")}
            for g in by_year
        ]
        chart = (
            alt.Chart(alt.Data(values=data))
            .mark_bar(color="#1f77b4")
            .encode(
                x=alt.X("Year:N", title=None, sort=None),
                y=alt.Y("Default rate:Q", axis=alt.Axis(format="%"), title="12-month default rate"),
                tooltip=[
                    "Year:N",
                    alt.Tooltip("Default rate:Q", format=".2%"),
                    alt.Tooltip("Loans:Q", format=","),
                ],
            )
        )
        st.altair_chart(chart.properties(height=380), width="stretch")
        st.caption(
            (f"{state} only. " if state else "")
            + f"Loans acquired after {fmt.release_label(complete)} aren't counted."
        )
    else:
        st.info("Shown once a served release has complete 12-month outcomes.")

with right.container(border=True):
    st.subheader(f"{defaulted}, 15 biggest states")
    if then:
        by_state = ui.fetch(c.portfolio_summary, complete, "state", acq_year=filters["acq_year"])["groups"]
        biggest = sorted(by_state, key=lambda g: -(g.get("active_loans") or 0))[:15]
        data = [
            {"State": g["group"], "Default rate": g.get("default_rate"), "Loans": g.get("active_loans")}
            for g in biggest
        ]
        overall = reports.weighted_rate(by_state)
        bars = alt.Chart(alt.Data(values=data)).encode(
            y=alt.Y("State:N", sort="-x", title=None),
            x=alt.X("Default rate:Q", axis=alt.Axis(format="%"), title="12-month default rate"),
            tooltip=[
                "State:N",
                alt.Tooltip("Default rate:Q", format=".2%"),
                alt.Tooltip("Loans:Q", format=",", title="Active loans"),
            ],
        )
        chart = bars.mark_bar(color="#1f77b4") + bars.mark_text(align="left", dx=3, fontSize=11).encode(
            text=alt.Text("Default rate:Q", format=".2%")
        )
        if overall is not None:
            chart += (
                alt.Chart(alt.Data(values=[{"All states": overall}]))
                .mark_rule(color="#d62728", strokeDash=[4, 4])
                .encode(x="All states:Q", tooltip=[alt.Tooltip("All states:Q", format=".2%")])
            )
        st.altair_chart(chart.properties(height=380), width="stretch")
        st.caption(
            (f"Loans acquired in {year} only. " if year else "")
            + f"Loans acquired after {fmt.release_label(complete)} aren't counted. "
            + (f"Red dashed line: all states, {fmt.pct(overall, 2)}. " if overall is not None else "")
            + "For the other states, pick State under By group below."
        )
    else:
        st.info("Shown once a served release has complete 12-month outcomes.")

left, right = st.columns(2)
with left.container(border=True):
    st.subheader("The list by tier and acquisition year")
    by_year_now = ui.fetch(c.portfolio_summary, rel, "acq_year", state=state)["groups"]
    data = [
        {"Year": g["group"], "Tier": f"Tier {t}", "Loans": (g.get("loans_by_tier") or {}).get(str(t)) or 0}
        for g in by_year_now
        for t in fmt.TIERS
    ]
    chart = (
        alt.Chart(alt.Data(values=data))
        .mark_bar()
        .encode(
            x=alt.X("Year:N", title=None, sort=None),
            y=alt.Y("Loans:Q", title="Loans on the list"),
            color=alt.Color(
                "Tier:N",
                scale=alt.Scale(range=["#08306b", "#2171b5", "#6baed6", "#c6dbef"]),
                legend=alt.Legend(orient="bottom", title=None),
            ),
            order=alt.Order("Tier:N"),
            tooltip=["Year:N", "Tier:N", alt.Tooltip("Loans:Q", format=",")],
        )
    )
    st.altair_chart(chart.properties(height=260), width="stretch")
    st.caption(
        f"At {fmt.release_label(rel)}" + (f", {state} only" if state else "") + ". Tier 1 is the worst."
    )

with right.container(border=True):
    st.subheader("The list over time")
    data = [
        {
            "Release": r["release"],
            "Share on the list": reports.share(r.get("trouble_loans"), r.get("active_loans")),
            "On the list": r.get("trouble_loans"),
        }
        for r in sorted(all_releases, key=lambda r: r["release"])
        if r.get("active_loans")
    ]
    if data:
        top = reports.axis_top(d["Share on the list"] for d in data)
        chart = (
            alt.Chart(alt.Data(values=data))
            .mark_line(point=True)
            .encode(
                x=alt.X("Release:O", title=None),
                y=alt.Y(
                    "Share on the list:Q",
                    axis=alt.Axis(format="%"),
                    scale=alt.Scale(domain=[0, top], nice=False),
                    title="Share of active loans",
                ),
                tooltip=[
                    "Release:O",
                    alt.Tooltip("Share on the list:Q", format=".1%"),
                    alt.Tooltip("On the list:Q", format=","),
                ],
            )
        )
        st.altair_chart(chart.properties(height=260), width="stretch")
        st.caption(
            "Share of active loans on the list at every served release. The filters above don't apply."
        )
    else:
        st.info("The releases carry no loan counts.")

with st.container(border=True):
    head, pick = st.columns([3, 1])
    head.subheader("By group")
    group_by = pick.selectbox(
        "Group by",
        list(reports.PORTFOLIO_GROUPS),
        format_func=reports.PORTFOLIO_GROUPS.get,
        key="pf_group_by",
    )
    label = reports.PORTFOLIO_GROUPS[group_by]
    groups = ui.fetch(c.portfolio_summary, rel, group_by, **filters)["groups"]
    frame = reports.portfolio_frame(groups, label)
    if frame.empty:
        st.info("No active loans match these filters.")
    else:
        st.dataframe(
            frame.sort_values("Active loans", ascending=False),
            hide_index=True,
            width="stretch",
            column_config=ui.with_help(
                frame,
                reports.portfolio_help(label),
                {
                    "Share on the list": st.column_config.NumberColumn(format="percent"),
                    "Default rate": st.column_config.NumberColumn(format="percent"),
                    "Median probability (list)": st.column_config.NumberColumn(format="percent"),
                },
            ),
        )
        st.caption(f"At {fmt.release_label(rel)}, with the filters above. Largest groups first.")
