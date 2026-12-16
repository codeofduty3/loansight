"""Payment-trouble list: tier counts and order, movement since the previous release, groups, loans."""

import streamlit as st

from loansight_app import fmt, ui

release = ui.require_release()
rel = release["release"]
past = release.get("outcome_status") != "unknown"
tier_order = release.get("tier_order") or {}
c = ui.client()

st.title("Payment-trouble list")
st.caption(
    "Loans behind on payments, or late or in forbearance recently, at "
    f"{fmt.release_label(rel)}. Each tier is ordered by the payment rule or by the model, "
    "whichever did better on the held-out release. Pick a group or a filter to see the loans."
)

GROUPS = {
    "state": "State",
    "acq_year": "Acquisition year",
    "channel": "Channel",
    "purpose": "Purpose",
    "msa": "Metro area",
}
group_by = st.session_state.setdefault("pt_group_by", "state")
summary = ui.fetch(c.watchlist_summary, rel, group_by)
counts = fmt.tier_counts(summary)

for col, tier in zip(st.columns(4), fmt.TIERS, strict=True):
    with col.container(border=True):
        source = tier_order.get(str(tier))
        st.metric(f"Tier {tier} · {fmt.TIER_LABELS[tier]}", f"{counts[tier]:,}")
        st.caption(fmt.order_text(tier, source))

with st.container(border=True):
    movement = ui.fetch(c.watchlist_movement, rel)
    previous = fmt.release_label(movement.get("previous_release"))
    since = previous if movement.get("previous_release") else None  # for the column tooltips
    st.subheader(f"What changed since {previous}" if movement.get("cells") else "What changed")
    if movement.get("cells"):
        counts = fmt.movement_summary(movement)
        keys = list(fmt.MOVEMENT_HEADLINES)
        for row in (keys[:3], keys[3:]):
            for col, key in zip(st.columns(4), row, strict=False):
                label, help_text = fmt.MOVEMENT_HEADLINES[key]
                col.metric(label, f"{counts[key]:,}", help=help_text)
        with st.expander(f"Show the full table: where each {previous} group went"):
            st.html(fmt.movement_html(movement))
            st.caption(
                f"Each row is where loans were at {previous}; each column is where they are at "
                f"{fmt.release_label(rel)}. Outlined cells stayed in the same tier; tier 1 is the worst. "
                "Point at a number to see what it means."
            )
    else:
        st.info("No previous release to compare with.")

with st.container(border=True):
    head, pick = st.columns([3, 1])
    head.subheader("Where the trouble is")
    pick.selectbox("Group by", list(GROUPS), format_func=GROUPS.get, key="pt_group_by")
    groups = summary.get("groups", [])
    frame = fmt.group_frame(groups, past)
    if not frame.empty:
        config = ui.with_help(
            frame,
            fmt.group_columns_help(GROUPS[group_by], since, past),
            {
                "Share on the list": st.column_config.NumberColumn(format="percent"),
                "Change in share (points)": st.column_config.TextColumn(alignment="right"),
                "Default rate": st.column_config.TextColumn(alignment="right"),
            },
        )
        st.dataframe(
            frame,
            hide_index=True,
            width="stretch",
            height=min(36 * (len(frame) + 1) + 2, 400),
            key=f"pt_groups_{group_by}",
            column_config=config,
        )
        st.caption("Sorted by share on the list.")
    else:
        st.info("No loans on the list at this release.")

with st.container(border=True):
    st.subheader("Loans")
    f1, f2, f3, f4, f5, f6 = st.columns(6)
    tier = f1.selectbox(
        "Tier", [None, *fmt.TIERS], format_func=lambda t: "Every tier" if t is None else f"Tier {t}"
    )
    # Its own group picker, apart from the table above: changing one leaves the other alone.
    loans_by = f2.selectbox("Filter by", list(GROUPS), format_func=GROUPS.get, key="pt_loans_group_by")
    loans_groups = groups if loans_by == group_by else ui.fetch(c.watchlist_summary, rel, loans_by)["groups"]
    group_options = [None, *sorted(str(g["group"]) for g in loans_groups)]
    group_key = f"pt_group_{loans_by}"
    if st.session_state.get(group_key) not in group_options:
        st.session_state[group_key] = None
    group = f3.selectbox(
        GROUPS[loans_by], group_options, format_func=lambda g: "All" if g is None else g, key=group_key
    )
    change = f4.selectbox(
        "Change since previous release",
        [None, *fmt.CHANGE_LABELS],
        format_func=lambda v: "Any" if v is None else fmt.CHANGE_LABELS[v],
    )
    from_status = f5.selectbox(
        "Status at the previous release",
        [None, *fmt.FROM_LABELS],
        format_func=lambda v: "Any" if v is None else fmt.FROM_LABELS[v],
    )
    loan_filter = f6.text_input("Filter this list", placeholder="Loan ID in this list")

    filters = {
        "tier": tier,
        loans_by: group,
        "change": change,
        "from_status": from_status,
        "loan_id": loan_filter.strip() or None,
    }
    page_no = st.session_state.get("pt_page", 1)
    data = ui.fetch(c.watchlist, rel, page=page_no, **filters)
    total, size = data["total"], data["page_size"]
    pages = max(1, -(-total // size))
    if page_no > pages:  # the filters changed under a later page
        st.session_state["pt_page"] = 1
        st.rerun()

    title_col, csv_col = st.columns([3, 1])
    title_col.markdown(f"**{total:,} loans** · page {data['page']} of {pages}")
    csv_col.download_button(
        "Download all (CSV)",
        data=lambda: c.watchlist_csv(rel, **filters),
        file_name=f"payment-trouble-{rel}.csv",
        mime="text/csv",
        icon=":material/download:",
        disabled=total == 0,
    )
    frame = fmt.watchlist_frame(data["items"], past_release=past, release=rel)
    if frame.empty:
        st.info("No loans match these filters.")
    else:
        st.dataframe(
            frame,
            hide_index=True,
            width="stretch",
            key="pt_loans",
            column_config=ui.with_help(
                frame,
                fmt.loan_columns_help(since),
                {
                    "Loan ID": ui.loan_id_column(),
                    "Probability (12 months)": st.column_config.NumberColumn(format="percent"),
                    "Tier": st.column_config.NumberColumn(format="Tier %d"),
                },
            ),
        )
        st.caption(
            "In list order: by tier, then each tier's own order. Click a loan ID to open the loan. "
            "Probability is blank when no model scored the release."
        )
    if pages > 1:
        st.number_input("Page", min_value=1, max_value=pages, step=1, key="pt_page")
