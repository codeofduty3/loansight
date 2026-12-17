"""Review queues: each tier's next unreviewed loans, confirmed or dismissed one at a time.

The page shows progress as you work. After a decision the next loan comes up, the decided loan
stays in the table, greyed, with its status until "Clear reviewed" takes them all out, and a bar
per tier counts the reviews.
"""

import streamlit as st

from loansight_app import fmt, ui

release = ui.require_release()
rel = release["release"]
c = ui.client()

st.title("Review queues")
st.caption(
    "Each tier has its own queue: the highest-ranked loans in the tier with no review for "
    f"{fmt.release_label(rel)}, in the tier's order. A reviewed loan leaves the queue and the next "
    "one in the tier takes its place."
)
if ui.servicer():
    st.caption(f"Showing {ui.servicer()}'s loans only: the next 50 per tier of that servicer.")
ui.flash()
if toast := st.session_state.pop("rq_toast", None):
    st.toast(toast[0], icon=toast[1])

tier = st.radio(
    "Tier",
    fmt.TIERS,
    format_func=lambda t: f"Tier {t} · {fmt.TIER_LABELS[t]}",
    horizontal=True,
    key="rq_tier",
)
queue = ui.fetch(c.review_queue, rel, tier=tier, servicer=ui.servicer())
tq = next((q for q in queue.get("tiers", []) if q["tier"] == tier), None)
if tq is None:
    st.info(f"No queue for tier {tier} at this release.")
    st.stop()

items = tq["items"]
# Loans reviewed on this page since it was opened, oldest first: loan ID → its queue row and review.
# The API drops a reviewed loan from the queue; the page keeps it so the work done stays in view.
done: dict[str, dict] = st.session_state.setdefault(f"rq_done_{rel}_{tier}", {})
# The ones still shown in the table: "Clear reviewed" marks them all cleared in one click.
shown = {lid: entry for lid, entry in done.items() if not entry.get("cleared")}

reviewed, tier_loans = tq.get("reviewed", 0), tq.get("tier_loans", 0)
st.progress(
    min(reviewed / tier_loans, 1.0) if tier_loans else 0.0,
    text=f"**Tier {tier}: {reviewed:,} of {tier_loans:,} reviewed** for {fmt.release_label(rel)} · "
    f"{len(done)} by you this session",
)
m1, m2, m3 = st.columns(3)
m1.metric(
    "Left to review",
    f"{max(tier_loans - reviewed, 0):,}",
    help=f"Loans in tier {tier} with no review for {fmt.release_label(rel)} yet. The queue table shows "
    f"the next {queue.get('size', len(items))} of them and refills as you review.",
)
m2.metric("Confirmed", f"{tq.get('confirmed', 0):,}")
m3.metric("Dismissed", f"{tq.get('dismissed', 0):,}")
st.caption(fmt.order_text(tier, tq.get("order_source")))

if not items:
    st.success(f"Every loan in tier {tier} has a review for {fmt.release_label(rel)}.")
    if not shown:
        st.stop()

queued = {item["loan_id"]: item for item in items}
rows = [item for lid, item in queued.items() if lid not in done]
rows += [entry["item"] for entry in shown.values()]
rows.sort(key=lambda item: item["rank_in_tier"])  # reviewed loans stay where they were
by_id = {item["loan_id"]: item for item in rows}
order = list(by_id)


def next_unreviewed(after_rank: int) -> str | None:
    """The next loan still to review after ``after_rank`` in the tier's order, else the first one left."""
    waiting = sorted(
        (i for i in queued.values() if i["loan_id"] not in done), key=lambda i: i["rank_in_tier"]
    )
    later = [i for i in waiting if i["rank_in_tier"] > after_rank]
    return (later or waiting or [{"loan_id": None}])[0]["loan_id"]


pick_key = f"rq_pick_{rel}_{tier}"
# After a first decision, the rank of the loan decided: the next run, with the refilled queue,
# shows the next loan still to review after it.
after_key = f"rq_after_{rel}_{tier}"
if (after := st.session_state.pop(after_key, None)) is not None:
    upcoming = next_unreviewed(after)
    if upcoming:
        st.session_state[pick_key] = upcoming
if st.session_state.get(pick_key) not in by_id:
    st.session_state[pick_key] = next((lid for lid in order if lid not in done), order[0])


# Clicking any cell in the queue table picks its row's loan (single-cell selection: no checkbox
# column). The table's highlight follows the loan on the left, however it was picked.
table_key = f"rq_table_{rel}_{tier}"


def picked_row() -> int | None:
    state = st.session_state.get(table_key)
    cells = state["selection"].get("cells") if state else None
    return cells[0][0] if cells else None


def pick_from_table() -> None:
    row = picked_row()
    if row is not None and row < len(order):
        st.session_state[pick_key] = order[row]


def sync_table() -> None:
    row = order.index(st.session_state[pick_key])
    if picked_row() != row:
        st.session_state[table_key] = {"selection": {"cells": [(row, "#")]}}


def go_to(loan_id: str | None) -> None:
    if loan_id:
        st.session_state[pick_key] = loan_id


def clear_reviewed() -> None:
    for entry in shown.values():
        entry["cleared"] = True


def label(lid: str) -> str:
    if lid in shown:
        return f"{'✓' if shown[lid]['decision'] == 'confirm' else '✗'} {lid} · reviewed"
    return f"#{by_id[lid]['queue_rank']} · {lid}"


left, right = st.columns([2, 3], gap="large")
with left, st.container(border=True):
    loan_id = st.selectbox("Loan to review", order, format_func=label, key=pick_key)
    item = by_id[loan_id]
    st.markdown(f"#### Loan `{loan_id}`")
    st.markdown(f"**Why it is on the list:** {item.get('reason') or fmt.TIER_LABELS[tier]}")
    d1, d2, d3 = st.columns(3)
    d1.metric("Probability (12 months)", fmt.pct(item.get("pd_calibrated")))
    d2.metric("Months late now", item.get("months_delinquent_now", "—"))
    d3.metric("Credit score", item.get("credit_score", "—"))
    if item.get("top_drivers"):
        st.markdown(f"**Top drivers:** {fmt.driver_text(item['top_drivers'])}")
    st.caption(
        f"Rank {item['rank_in_tier']:,} in tier {tier} · {item.get('state', '—')} · "
        f"loan age {item.get('loan_age', '—')} months · "
        f"last late {fmt.month_label(item.get('last_late_month'))}"
    )
    if st.button("Open loan detail", icon=":material/open_in_new:", key="rq_open"):
        ui.open_loan(loan_id)
    st.divider()

    changing_key = f"rq_changing_{rel}_{loan_id}"
    entry = shown.get(loan_id)
    if entry and not st.session_state.get(changing_key):
        # The decision just made stays on screen until the reviewer moves on.
        text = fmt.review_result(entry["review"])
        if entry["decision"] == "confirm":
            st.success(text, icon=":material/check_circle:")
        else:
            st.warning(text, icon=":material/cancel:")
        upcoming = next_unreviewed(item["rank_in_tier"])
        b1, b2 = st.columns(2)
        b1.button(
            "Next loan",
            key=f"rq_next_{rel}_{tier}",
            type="primary",
            icon=":material/arrow_forward:",
            disabled=upcoming is None,
            on_click=go_to,
            args=(upcoming,),
            width="stretch",
        )
        if b2.button("Change decision", key=f"rq_change_{rel}_{loan_id}", width="stretch"):
            st.session_state[changing_key] = True
            st.rerun()
        if upcoming is None:
            st.caption(f"No loans left to review in the tier {tier} queue.")
    else:
        st.markdown(ui.REVIEW_HELP)

        def record(
            saved: dict, loan_id: str = loan_id, item: dict = item, changed: bool = bool(entry)
        ) -> None:
            """Keep the decided loan for the table, and move on unless the decision was changed."""
            done.pop(loan_id, None)  # a changed decision moves to the end, as the latest
            done[loan_id] = {"item": item, "decision": saved["decision"], "review": saved}
            st.session_state.pop(f"rq_changing_{rel}_{loan_id}", None)
            confirmed = saved["decision"] == "confirm"
            st.session_state["rq_toast"] = (
                f"{fmt.DECISION_LABELS[saved['decision']]} loan {loan_id}.",
                ":material/check_circle:" if confirmed else ":material/cancel:",
            )
            if not changed:  # a first decision moves on; a changed one stays to show the new result
                st.session_state[after_key] = item["rank_in_tier"]

        saved = ui.review_controls(loan_id, rel, key=f"rq_{rel}_{loan_id}", announce=False, on_saved=record)
        if entry and st.button("Keep my decision", key=f"rq_keep_{rel}_{loan_id}"):
            st.session_state.pop(changing_key, None)
            st.rerun()
        if saved:
            st.rerun()

with right:
    sync_table()
    st.markdown(f"**Tier {tier} queue** · click a row to review that loan; click a loan ID to open it")
    st.button(
        f"Clear reviewed ({len(shown)})",
        key=f"rq_clear_{rel}_{tier}",
        icon=":material/playlist_remove:",
        on_click=clear_reviewed,
        disabled=not shown,
        help="Take the loans you reviewed out of the table, all at once. The next loans in the "
        "queue are already in it.",
    )
    frame = fmt.queue_frame(rows, {lid: entry["decision"] for lid, entry in shown.items()}, rel)
    st.dataframe(
        fmt.style_reviewed(frame),
        hide_index=True,
        width="stretch",
        key=table_key,
        on_select=pick_from_table,
        selection_mode="single-cell",
        column_config=ui.with_help(
            frame,
            fmt.loan_columns_help(None, queue=True),
            {
                "#": st.column_config.TextColumn(alignment="right"),
                "Loan ID": ui.loan_id_column(),
                "Probability (12 months)": st.column_config.NumberColumn(format="percent"),
            },
        ),
    )
    if shown:
        st.caption(
            "Greyed rows are the loans you reviewed; they have left the queue. "
            "Click one to see or change its decision."
        )
