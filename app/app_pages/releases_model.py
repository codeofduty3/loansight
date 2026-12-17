"""Releases and model: which releases the app can show, how complete their outcomes are, which
model scored each and how each tier was ordered, every retrain with its checks, and the queue results
of each release with complete outcomes."""

import altair as alt
import streamlit as st

from loansight_app import fmt, reports, ui
from loansight_app.api_client import APIError

release = ui.require_release()
c = ui.client()
all_releases = ui.releases()
live = next((r["release"] for r in all_releases if r.get("is_live")), release["release"])
models = ui.fetch(c.model_registry)
try:
    design_check = ui.fetch(c.design_check)
except APIError as exc:  # an API from before /model/design-check
    if exc.status != 404:
        raise
    design_check = None
rule0 = reports.rule0_verdict(design_check)
try:
    queue_results = ui.fetch(c.queue_results)
except APIError as exc:  # an API from before /model/queue-results
    if exc.status != 404:
        raise
    queue_results = None

st.title("Releases and model")
st.caption(
    "Which releases the app can show, how complete each one's outcomes are, which model scored it "
    "and how each tier was ordered, every retrain with its champion check and order check, and the "
    "defaults each order put in the tiers' first 50."
)
ui.not_by_servicer()

k1, k2, k3 = st.columns(3)
with k1.container(border=True):
    if rule0 is None:
        st.metric("Design check (rule 0)", "Not published")
        st.caption(
            "The confirmation on loans outside the development sample (R4): does ordering each tier "
            "as the order check chooses beat the r2 rule order? The serving file has no result yet."
        )
    else:
        st.metric(
            "Design check (rule 0)",
            "Confirmed" if rule0["confirmed"] else "Not confirmed",
            f"{rule0['difference']:+,} defaults over the r2 order",
        )
        st.caption(reports.rule0_text(rule0, design_check))
with k2.container(border=True):
    newest = models[0] if models else None
    st.metric(
        "Model in use",
        next((r.get("model_version") for r in all_releases if r.get("is_live")), None) or "None",
    )
    st.caption(
        f"Newest retrain: {newest['model_version']}, "
        f"{reports.DECISION_LABELS.get(newest['decision'], newest['decision']).lower()}"
        if newest
        else "No retrain yet: every tier uses the rule order"
    )
with k3.container(border=True):
    st.metric("Live release", fmt.release_label(live))
    st.caption(f"{len(all_releases)} releases served")

with st.container(border=True):
    st.subheader("Every release")
    frame = reports.releases_frame(all_releases, live)
    st.dataframe(
        frame,
        hide_index=True,
        width="stretch",
        column_config=ui.with_help(
            frame,
            reports.RELEASES_HELP,
            {"Share on the list": st.column_config.NumberColumn(format="percent")},
        ),
    )
    st.caption("Pick a release in the sidebar to see its list. Newest first.")

with st.container(border=True):
    st.subheader("Every retrain")
    if not models:
        st.info("No model has been trained yet.")
    else:
        frame = reports.registry_frame(models)
        st.dataframe(
            frame,
            hide_index=True,
            width="stretch",
            column_config=ui.with_help(
                frame,
                reports.REGISTRY_HELP,
                {
                    "PR AUC (held out)": st.column_config.NumberColumn(format="%.3f"),
                    "Predicted (calibrated)": st.column_config.NumberColumn(format="percent"),
                    "Actual default rate": st.column_config.NumberColumn(format="percent"),
                },
            ),
        )
        st.caption(
            "Newest first. The champion check compares the new model with the one in use "
            "on the held-out release."
        )

with st.container(border=True):
    st.subheader("Order check: model order against the rule, per tier")
    long = reports.order_check_frame(models)
    if long.empty:
        st.info("No order check yet.")
    else:
        version = st.selectbox("Retrain", [m["model_version"] for m in models], key="rm_order_model")
        model = next(m for m in models if m["model_version"] == version)
        data = long[long["Model"] == version].to_dict("records")
        chart = (
            alt.Chart(alt.Data(values=data))
            .mark_bar()
            .encode(
                x=alt.X("Tier:N", title="Tier"),
                xOffset="Order:N",
                y=alt.Y("Defaults:Q", title="Defaults among the first 50 loans (count)"),
                color=alt.Color(
                    "Order:N",
                    scale=alt.Scale(domain=["Rule", "Model"], range=["#9ecae1", "#08519c"]),
                    legend=alt.Legend(orient="bottom", title="Order used"),
                ),
                tooltip=["Tier:N", "Order:N", "Defaults:Q"],
            )
        )
        st.altair_chart(chart.properties(height=260), width="stretch")
        st.caption(
            f"On {fmt.release_label(model.get('holdout_release'))}, the release held out for {version}: "
            "defaults among the first 50 loans of each tier, ordered by the model or by the rule. "
            f"{reports.order_check_text(model)}."
        )

with st.container(border=True):
    st.subheader("Queue results on every loan, per release")
    st.caption(
        "Not the design check: these include the 20% development sample, which the model and r2 "
        "were tuned on."
    )
    if queue_results is None:
        st.info("This API has no queue results yet (`/model/queue-results`).")
    elif not queue_results["releases"]:
        st.info("No served release has complete 12-month outcomes yet.")
    else:
        frame = reports.queue_results_frame(queue_results)
        st.dataframe(
            frame,
            hide_index=True,
            width="stretch",
            column_config=ui.with_help(frame, reports.queue_results_help(queue_results["queue_size"])),
        )
    st.caption(reports.queue_results_text(queue_results))
