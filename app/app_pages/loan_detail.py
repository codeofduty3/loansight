"""Loan detail: one loan at the selected release, on the list or not."""

import altair as alt
import httpx
import streamlit as st

from loansight_app import fmt, reports, ui
from loansight_app.api_client import APIError

release = ui.require_release()
rel = release["release"]
c = ui.client()

st.title("Loan detail")
# Any loan, on the list or not: the search comes first, so it is on the page whatever loan is open.
with st.form("find_loan", border=False):
    typed = st.text_input("Find any loan by its ID, on the list or not", placeholder="Loan ID", key="ld_find")
    searched = st.form_submit_button("Open loan", icon=":material/search:")
if searched and typed.strip():
    st.session_state["loan_id"] = typed.strip()

requested = st.session_state.get("loan_id") or st.query_params.get("loan_id")
if requested:
    loan_id, default = requested, False
else:
    # Nothing picked yet: open the riskiest loan on the list, the first in list order (tier 1 first).
    top = ui.fetch(c.watchlist, rel)["items"]
    loan_id, default = (top[0]["loan_id"] if top else None), True
if not loan_id:
    st.info(
        f"No loan is on the payment-trouble list at {fmt.release_label(rel)}. "
        "Type a loan ID above to open one."
    )
    st.stop()
if default:
    st.info(
        "Showing the riskiest loan on the payment-trouble list at "
        f"{fmt.release_label(rel)}: loan `{loan_id}`. "
        "To look at another loan, type its ID above, or open one from the Payment-trouble list "
        "or Review queues."
    )
else:
    st.session_state["loan_id"] = loan_id
    st.query_params["loan_id"] = loan_id  # the address can be shared
    st.caption(
        f"Showing loan `{loan_id}`. To switch, type another loan ID above, or open one from the "
        "Payment-trouble list or Review queues."
    )

try:
    loan = ui.fetch(c.loan, loan_id, rel)
except APIError as exc:
    if exc.status == 404:
        st.error(
            f"No loan with ID `{loan_id}` was acquired by Fannie Mae from 2019 Q1 onward. "
            "LoanSight only has loans from 2019 Q1 on."
        )
    else:
        st.error(f"Can't open loan `{loan_id}`: {exc.detail}")
    st.stop()

as_of = loan.get("as_of_release") or loan["release"]
flag, score = loan.get("flag") or {}, loan.get("score") or {}
snap, outcome = loan.get("snapshot") or {}, loan.get("outcome") or {}
tier = flag.get("tier")

# The sidebar's servicer filter does not narrow this page (any loan can be opened), so say when the loan
# belongs to another servicer. A blank servicer is "Not reported", as in the other pages.
selected = ui.servicer()
if selected and (snap.get("servicer") or "Not reported") != selected:
    st.info(
        f"This loan's servicer is {snap.get('servicer') or 'Not reported'}, not {selected}, the "
        "servicer the sidebar filter names. This page is not filtered: it opens any loan.",
        icon=":material/info:",
    )

badges = [f":blue-badge[Data as of {fmt.release_label(loan.get('data_as_of') or as_of)}]"]
if loan["on_list"]:
    badges.insert(0, ":red-badge[Payment-trouble list]")
    if tier:
        badges.insert(1, f":red-badge[Tier {tier}]")
else:
    badges.insert(0, ":gray-badge[Not on the list]")
if loan.get("in_review_queue"):
    badges.append(":orange-badge[In the review queue]")
st.markdown(f"### Loan `{loan_id}` " + " ".join(badges))

status = loan["status"]
if status == "not_yet_acquired":
    st.warning(f"Not acquired yet at {fmt.release_label(rel)}. Pick a later release in the sidebar.")
    st.stop()
if status != "active":
    st.warning(
        f"Not active at {fmt.release_label(rel)}: {fmt.OUTCOME_LABELS.get(status, status).lower()}"
        f"{' in ' + fmt.month_label(outcome.get('outcome_month')) if outcome.get('outcome_month') else ''}. "
        f"The page shows the loan as of the last release it was active, {fmt.release_label(as_of)}."
    )
if not loan["on_list"]:
    st.info(
        f"Not on the payment-trouble list at {fmt.release_label(as_of)}: no payment rule fired. "
        "Its details and history are below."
    )


def facts(pairs: list[tuple[str, object]]) -> None:
    """Label/value pairs in two columns, as on the wireframe."""
    cols = st.columns(2)
    for i, (label, value) in enumerate(pairs):
        cols[i % 2].markdown(
            f"<small>{label}</small><br>**{value if value not in (None, '') else '—'}**",
            unsafe_allow_html=True,
        )


def yes_no(value: object) -> str:
    return "—" if value is None else ("Yes" if value else "No")


def money(value: object) -> str:
    return "—" if value is None else f"${value:,.0f}"


left, right = st.columns(2, gap="large")

with left:
    with st.container(border=True):
        st.subheader("Why it is flagged" if loan["on_list"] else "Where it stands")
        pairs = [
            ("Rule that fired", flag.get("tier_reason") or "None"),
            ("Tier", f"{tier} of 4" if tier else "—"),
            ("Months late now", snap.get("months_delinquent_now")),
            ("In forbearance now", yes_no(snap.get("in_forbearance_now"))),
            ("Late months, last 12", snap.get("late_months_12m")),
            ("Forbearance in the last 6 months", yes_no(flag.get("r4_forbearance_6m"))),
        ]
        if score:
            pairs += [
                ("Probability of default (12 months)", fmt.pct(score.get("pd_calibrated"))),
                ("Rank in tier", f"{score.get('rank_in_tier', '—')} of {score.get('tier_loans', '—')}"),
            ]
        facts(pairs)
        if score.get("top_drivers"):
            st.markdown("**Top drivers**")
            st.caption(
                "How much each factor changes this loan's odds of default, compared with a typical loan "
                "on the list. Red raises risk; blue lowers it. "
                "Bars stop at ±300%; the label gives the full change."
            )
            drivers = fmt.driver_chart_rows(score["top_drivers"])
            bars = alt.Chart(drivers).encode(
                y=alt.Y("Driver:N", sort=None, title="Driver"),
                x=alt.X("Bar:Q", title="Change in the odds of default (%, bars capped at ±300)"),
                color=alt.Color(
                    "Direction:N",
                    scale=alt.Scale(domain=["raises risk", "lowers risk"], range=["#c0392b", "#2e86c1"]),
                    legend=None,
                ),
                tooltip=["Driver", "Change in odds", "Direction"],
            )
            text = alt.Text("Change in odds:Q", format="+,.0f")
            # Labels sit past the end of each bar: right of a bar that raises risk, left of one that lowers it
            rises = alt.datum["Change in odds"] >= 0
            up = bars.mark_text(align="left", dx=4).encode(text=text).transform_filter(rises)
            down = bars.mark_text(align="right", dx=-4).encode(text=text).transform_filter(~rises)
            st.altair_chart((bars.mark_bar() + up + down).properties(height=140), width="stretch")
        elif loan["on_list"]:
            st.caption("No model scored this release, so there is no probability.")

    with st.container(border=True):
        st.subheader("Loan details at origination")
        facts(
            [
                ("Credit score", snap.get("credit_score")),
                ("DTI", f"{snap['dti']}%" if snap.get("dti") is not None else None),
                ("LTV / CLTV", f"{snap.get('orig_ltv', '—')}% / {snap.get('orig_cltv', '—')}%"),
                (
                    "Original rate",
                    f"{snap['orig_interest_rate']}%" if snap.get("orig_interest_rate") else None,
                ),
                ("Original balance", money(snap.get("orig_upb"))),
                ("Term", f"{snap['orig_loan_term']} months" if snap.get("orig_loan_term") else None),
                ("Purpose", fmt.code_text(snap.get("loan_purpose"), snap.get("loan_purpose_label"))),
                (
                    "Occupancy",
                    fmt.code_text(snap.get("occupancy_status"), snap.get("occupancy_status_label")),
                ),
                (
                    "Property state · Metro area (MSA)",
                    f"{snap.get('property_state') or '—'} · {fmt.msa_label(snap.get('msa'))}",
                ),
                ("Channel", fmt.code_text(snap.get("channel"), snap.get("channel_label"))),
                ("Loan age", f"{snap['loan_age']} months" if snap.get("loan_age") is not None else None),
                ("Rate change since origination", snap.get("rate_change")),
                ("Acquired", loan.get("acquisition_quarter")),
                ("Servicer", snap.get("servicer")),
            ]
        )

    review = loan.get("latest_review")
    reviewed_here = bool(review) and review.get("release") == as_of
    if loan.get("in_review_queue") or reviewed_here:
        with st.container(border=True):
            st.subheader("Review")
            if reviewed_here:
                st.markdown(
                    f"**{fmt.DECISION_LABELS[review['decision']]}** by {review['reviewer']} on "
                    f"{str(review['decided_at'])[:10]}"
                    + (f": {review['reason']}" if review.get("reason") else "")
                )
                st.caption("A new decision replaces this one; both are kept in the history.")
            ui.flash()
            st.markdown(ui.REVIEW_HELP)
            if ui.review_controls(loan_id, as_of, key=f"ld_{as_of}_{loan_id}"):
                st.rerun()
    elif review:
        st.caption(
            f"Last reviewed for {fmt.release_label(review['release'])}: "
            f"{fmt.DECISION_LABELS[review['decision']].lower()} by {review['reviewer']}."
        )

with right:
    with st.container(border=True):
        st.subheader("Payment and forbearance history, last 36 months")
        history = fmt.history_frame(loan.get("payment_history") or [])
        if history.empty:
            st.info("No payment history for this loan.")
        else:
            colors = alt.Scale(
                domain=["Paid on time", "30 days late", "60+ days late", "Left the book"],
                range=["#dfe3ea", "#8c96a5", "#2b2f36", "#a5c8f0"],
            )
            # Two rows of squares, one per month: payment status, and forbearance when there was any.
            # Only January and July are labelled so the axis stays flat at any width.
            x = alt.X(
                "Month:O",
                axis=alt.Axis(
                    title="Month",
                    labelAngle=0,
                    labelExpr="indexof(['01', '07'], slice(datum.value, 5)) >= 0 ? datum.value : ''",
                ),
            )
            y = alt.Y("Row:N", sort=["Payment", "Forbearance"], axis=alt.Axis(title="Monthly record"))
            tooltip = ["Month", "Status", "Months late", alt.Tooltip("Balance:Q", format="$,.0f")]
            payments = (
                alt.Chart(history.assign(Row="Payment"))
                .mark_rect(stroke="#ffffff", strokeWidth=1)
                .encode(
                    x=x,
                    y=y,
                    color=alt.Color(
                        "Status:N",
                        scale=colors,
                        legend=alt.Legend(orient="bottom", title="Payment status", columns=2),
                    ),
                    tooltip=tooltip,
                )
            )
            forbearance = (
                alt.Chart(
                    history[history["Forbearance"] == "F"].assign(Row="Forbearance", Legend="In forbearance")
                )
                .mark_rect(stroke="#ffffff", strokeWidth=1)
                .encode(
                    x=x,
                    y=y,
                    color=alt.Color(
                        "Legend:N",
                        scale=alt.Scale(domain=["In forbearance"], range=["#e8590c"]),
                        legend=alt.Legend(orient="bottom", title=None),
                    ),
                    tooltip=tooltip,
                )
            )
            chart = (payments + forbearance).resolve_scale(color="independent")
            st.altair_chart(chart.properties(height=alt.Step(18)), width="stretch")
            st.caption("Each square is a month. Orange in the second row: in forbearance that month.")

    with st.container(border=True):
        st.subheader("History across releases")
        points = loan.get("release_history") or []
        if points:
            frame = [
                {
                    "Release": p["release"],
                    "Tier": p.get("tier"),
                    "On the list": "Yes" if p.get("on_list") else "No",
                    "Probability": p.get("pd_calibrated"),
                }
                for p in points
            ]
            chart = (
                alt.Chart(alt.Data(values=frame))
                .mark_line(point=True)
                .encode(
                    x=alt.X("Release:O", title="Release"),
                    y=alt.Y(
                        "Tier:Q",
                        scale=alt.Scale(domain=[4, 1]),
                        axis=alt.Axis(tickMinStep=1, title="Tier (1 = worst)"),
                    ),
                    tooltip=[
                        "Release:O",
                        "On the list:N",
                        "Tier:Q",
                        alt.Tooltip("Probability:Q", format=".1%"),
                    ],
                )
            )
            st.altair_chart(chart.properties(height=180), width="stretch")
            st.caption(
                "Tier at each served release (tier 1 at the top); gaps are releases it was off the list."
            )
        else:
            st.info("No release history.")

    if loan["on_list"]:
        with st.container(border=True):
            st.subheader("Risk Explainer")
            ui.ai_note()
            key = f"_explain_{as_of}_{loan_id}"
            if st.button("Explain this flag", icon=":material/auto_awesome:", key="ld_explain"):
                with st.spinner("Asking the Risk Explainer…"):
                    try:
                        st.session_state[key] = c.explain(loan_id, as_of)
                    except httpx.HTTPError:
                        ui.api_down()  # the API did not answer
                    except APIError as exc:
                        # A server error from /explain is the explainer failing, not the whole service:
                        # say so here and leave the rest of the page up. Gateway errors mean the API is down.
                        if exc.status in (502, 503, 504):
                            ui.api_down()
                        if exc.status == 401:
                            st.error("The API refused the app's key. Check `api_key` in the app's secrets.")
                            st.stop()
                        st.session_state[key] = {"error": exc.detail}
            answer = st.session_state.get(key)
            if answer is None:
                st.caption("Calls the Risk Explainer for a plain-English reading of this flag, with sources.")
            elif "error" in answer:
                st.warning(f"Explanation unavailable right now: {answer['error']}")
            else:
                explanation = answer.get("explanation") or {}
                tags = [f":gray-badge[Confidence: {answer.get('confidence', '—')}]"]
                if answer.get("grounded"):
                    tags.append(":green-badge[Grounding check passed]")
                if answer.get("fallback_used") or explanation.get("template"):
                    tags.append(":orange-badge[Template explanation]")
                st.markdown(" ".join(tags))
                st.write(explanation.get("narrative") or answer.get("answer", ""))
                drivers = explanation.get("driver_explanations") or []
                by_chunk = {c["chunk_id"]: c for c in answer.get("citations") or []}
                shown: set[str] = set()  # each passage appears once on the page: under its first driver
                if drivers:
                    st.markdown("**Drivers**")
                    for d in drivers:
                        st.markdown(f"- {d['explanation']}")
                        # Only the guidance that search found for this driver (see citation scoping).
                        for cid in d.get("citation_ids") or []:
                            if cid in by_chunk and cid not in shown:
                                shown.add(cid)
                                c = by_chunk[cid]
                                st.caption(f"Guidance for this driver: [{c['section_id']} · {c['title']}]({c['url']})")
                                if c.get("excerpt"):
                                    st.caption(f"“{c['excerpt']}”")
                if explanation.get("caveats") and not explanation.get("template"):
                    st.markdown("**Caveats**")
                    st.markdown(explanation["caveats"])
                for cite in answer.get("citations") or []:
                    if cite["chunk_id"] in shown:
                        continue  # already shown under a driver
                    st.caption(f"[{cite['doc']} · {cite['section_id']}]({cite['url']}) {cite['title']}")
                    if cite.get("excerpt"):
                        st.caption(f"“{cite['excerpt']}”")
                ui.tool_calls(answer.get("tool_calls"))
                st.caption(reports.answer_footer(answer))

    if release.get("outcome_status") != "unknown" or status != "active":
        with st.container(border=True):
            st.subheader("What happened")
            st.markdown(f"**{fmt.outcome_text(outcome)}**")
            if outcome.get("default_next_12m") is not None:
                st.caption(
                    "Defaulted within 12 months of the release."
                    if outcome["default_next_12m"]
                    else "Did not default within 12 months of the release."
                    + (" (so far)" if outcome.get("outcome_status") == "so_far" else "")
                )
