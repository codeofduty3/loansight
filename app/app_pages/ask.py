"""Ask LoanSight: chat with the agents. Data questions go to the Portfolio Analyst, which shows its
SQL and rows; "why was this loan flagged" goes to the Risk Explainer; anything else is refused."""

import streamlit as st

from loansight_app import fmt, reports, ui
from loansight_app.api_client import APIError

release = ui.require_release()
rel = release["release"]
c = ui.client()
HISTORY = "ask_history"  # [{"question", "release", "reply"}], oldest first
MAX_TURNS = 5  # AskRequest.history takes at most this many earlier turns
MAX_ANSWER_CHARS = 4000  # AskTurn.answer
SUGGESTIONS = (
    "How many loans moved to tier 1 since the last release?",
    "Default rate by acquisition year at the latest complete release",
    "Which states have the most tier 1 loans?",
)

st.title("Ask LoanSight")
st.caption(
    'Data questions go to the Portfolio Analyst, which shows its SQL and rows. "Why was loan … '
    'flagged?" goes to the Risk Explainer. Anything else is politely refused. Answers use only '
    "numbers the query returned."
)
ui.not_by_servicer()
ui.ai_note()
history: list[dict] = st.session_state.setdefault(HISTORY, [])


def usable(entries: list[dict]) -> list[dict]:
    """The turns that are part of the conversation: a refusal carries no data, so it is left out."""
    return [e for e in entries if e["reply"].get("status") != "refused"]


def conversation(entries: list[dict]) -> list[dict]:
    """The earlier turns the API takes with a question: the latest usable ones, at most MAX_TURNS."""
    turns = [
        {
            "question": e["question"],
            "answer": (e["reply"].get("answer") or "")[:MAX_ANSWER_CHARS],
            "release": e["release"],
            "status": e["reply"].get("status"),
        }
        for e in usable(entries)
    ]
    return turns[-MAX_TURNS:]


def ask(question: str, confirm_token: str | None = None, replace: int | None = None) -> None:
    """Send a question (or a confirmed one) and keep the reply in the conversation. The earlier turns go
    with it, so a follow-up can refer to them; a confirmed question's own turn is not sent."""
    earlier = conversation(history if replace is None else history[:replace])
    with st.spinner("Working…"):
        try:
            reply = ui.fetch(c.ask, question, rel, confirm_token, earlier)
        except APIError as exc:
            reply = {"status": "error", "answer": f"The question was not accepted: {exc.detail}"}
    entry = {"question": question, "release": rel, "reply": reply}
    if replace is None:
        history.append(entry)
    else:
        history[replace] = entry


def show_reply(n: int, entry: dict) -> None:
    reply = entry["reply"]
    badges = reports.answer_badges(reply)
    if badges:
        st.markdown(" ".join(f":gray-badge[{b}]" for b in badges))
    status = reply.get("status")
    if status in ("refused", "error"):
        st.warning(reply.get("answer") or "No answer.")
    else:
        st.markdown(reply.get("answer") or "")

    explanation = reply.get("explanation")
    if explanation:
        if explanation.get("narrative") and explanation["narrative"] != reply.get("answer"):
            st.markdown(explanation["narrative"])
        if st.button(
            f"Open loan {explanation['loan_id']}", key=f"ask_open_{n}", icon=":material/open_in_new:"
        ):
            ui.open_loan(explanation["loan_id"])
    for cite in reply.get("citations") or []:
        st.caption(f"Source: [{cite['doc']} {cite['section_id']}, {cite['title']}]({cite['url']})")

    frame = reports.answer_rows(reply)
    if not frame.empty:
        st.dataframe(frame, hide_index=True, width="stretch")
    if reply.get("sql"):
        label = "SQL used" if status != "error" else "Last SQL tried"
        with st.expander(label, expanded=status == "error"):
            st.code(reply["sql"], language="sql")
    ui.tool_calls(reply.get("tool_calls"))
    st.caption(reports.answer_footer(reply))
    if not frame.empty:
        st.download_button(
            "Download rows (CSV)",
            data=frame.to_csv(index=False),
            file_name=f"loansight-answer-{n + 1}.csv",
            mime="text/csv",
            icon=":material/download:",
            key=f"ask_csv_{n}",
        )
    if status == "needs_confirmation":
        rows = reply.get("estimated_rows")
        st.caption(f"Estimated scan: {rows:,} rows." if rows else "This query scans many rows.")
        if st.button("Run it anyway", key=f"ask_confirm_{n}", type="primary"):
            ask(entry["question"], reply.get("confirm_token"), replace=n)
            st.rerun()
    for warning in reply.get("warnings") or []:
        st.caption(f"⚠ {warning}")
    if entry["release"] != rel:
        st.caption(f"Asked about {fmt.release_label(entry['release'])}.")


for n, entry in enumerate(history):
    with st.chat_message("user"):
        st.markdown(entry["question"])
    with st.chat_message("assistant"):
        show_reply(n, entry)

if not history:
    st.markdown("**Try one of these**")
picked = None
for col, suggestion in zip(st.columns(len(SUGGESTIONS)), SUGGESTIONS, strict=True):
    if col.button(suggestion, key=f"ask_suggest_{SUGGESTIONS.index(suggestion)}", width="stretch"):
        picked = suggestion
if len(usable(history)) > MAX_TURNS:
    st.caption(
        f"Follow-ups use the last {MAX_TURNS} answers. Earlier ones are not sent, so refer to the "
        "loans or states again if you need them."
    )
if history and st.button("Clear the conversation", key="ask_clear", icon=":material/delete_sweep:"):
    history.clear()
    st.rerun()

question = st.chat_input(f"Ask about the portfolio at {fmt.release_label(rel)}", max_chars=500)
if question or picked:
    ask(question or picked)
    st.rerun()
