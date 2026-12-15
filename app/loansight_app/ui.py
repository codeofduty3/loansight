"""What every page shares: the API client, the release selector, Find a loan, errors and reviews."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import httpx
import streamlit as st

from loansight_app import fmt
from loansight_app.api_client import APIError, LoanSightClient

LOAN_DETAIL = "app_pages/loan_detail.py"
CLIENT_KEY = "_api_client"  # tests seed a fake client here
RELEASES_TTL = 300  # seconds before the sidebar asks /releases again

API_DOWN = (
    "LoanSight data service is not responding. Showing nothing rather than stale data. Try again in a minute."
)


def client() -> LoanSightClient:
    if CLIENT_KEY not in st.session_state:
        st.session_state[CLIENT_KEY] = LoanSightClient(st.secrets["api_url"], st.secrets["api_key"])
    return st.session_state[CLIENT_KEY]


def reviewers() -> dict[str, str]:
    """The team's reviewers, name -> email, from ``[access] reviewers`` (``Name=email``, comma-separated)."""
    try:
        raw = str(st.secrets["access"]["reviewers"])
    except Exception:  # no list set: reviews stay off
        return {}
    names = {}
    for pair in raw.split(","):
        name, sep, email = pair.partition("=")
        if sep and name.strip() and email.strip():
            names[name.strip()] = email.strip().lower()
    return names


def analyst_email() -> str | None:
    """The analyst reviews are recorded under: a signed-in user, the name picked in the sidebar,
    or ``analyst_email`` in secrets for local runs."""
    try:
        email = st.user.get("email")
    except Exception:  # no user info in this runtime
        email = None
    return email or st.session_state.get("reviewer") or st.secrets.get("analyst_email")


def api_down() -> None:
    st.error(API_DOWN, icon=":material/cloud_off:")
    st.stop()


def fetch(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Call the API; a network failure or a server error replaces the page with the banner.

    Other API errors (404, 409, 422) are raised for the page to explain.
    """
    try:
        return fn(*args, **kwargs)
    except APIError as exc:
        if exc.status == 401:
            st.error("The API refused the app's key. Check `api_key` in the app's secrets.")
            st.stop()
        if exc.status >= 500:
            api_down()
        raise
    except httpx.HTTPError:
        api_down()


def _releases() -> list[dict]:
    cached = st.session_state.get("_releases")
    if cached and time.monotonic() - cached[0] < RELEASES_TTL:
        return cached[1]
    releases = client().releases()
    st.session_state["_releases"] = (time.monotonic(), releases)
    return releases


def releases() -> list[dict]:
    """Every served release, newest first (cached for a few minutes, as in the sidebar)."""
    return fetch(_releases)


def sidebar() -> None:
    """Release selector and Find a loan, rendered once by Home.py for every page."""
    with st.sidebar:
        try:
            releases = _releases()
        except (APIError, httpx.HTTPError):
            releases = []
            st.warning("Releases unavailable: the API is not responding.")
        st.session_state["_release_rows"] = {r["release"]: r for r in releases}
        if releases:
            options = [r["release"] for r in releases]
            live = next((r["release"] for r in releases if r.get("is_live")), options[0])
            if st.session_state.get("release") not in options:
                # A new tab opened from a loan link names its release in the address.
                asked = st.query_params.get("release")
                st.session_state["release"] = asked if asked in options else live

            def label(release: str) -> str:
                return fmt.release_label(release) + (" · live" if release == live else "")

            st.selectbox("Release", options, format_func=label, key="release")
            row = current_release()
            st.caption(
                f"Data as of **{fmt.release_label(row['release'])}** · Outcomes: "
                f"{fmt.OUTCOME_STATUS_LABELS.get(row.get('outcome_status'), '—')}"
            )

        with st.form("find_loan", clear_on_submit=True, border=False):
            loan_id = st.text_input("Find a loan (any loan, on the list or not)", placeholder="Loan ID")
            if st.form_submit_button("Open", icon=":material/search:") and loan_id.strip():
                open_loan(loan_id.strip())

        team = reviewers()
        if team:
            choice = st.selectbox("Reviewing as", options=["—", *sorted(team)], key="reviewer_name")
            st.session_state["reviewer"] = team.get(choice)
        email = analyst_email()
        if email:
            st.caption(f"Reviewing as {email}")
        elif team:
            st.caption("Choose your name in the sidebar to review loans.")
        else:
            st.caption("Reviews are off: no reviewer list is set.")


def current_release() -> dict | None:
    rows = st.session_state.get("_release_rows") or {}
    return rows.get(st.session_state.get("release"))


def require_release() -> dict:
    """The selected release, or the API-down banner when the sidebar could not load releases."""
    row = current_release()
    if row is None:
        api_down()
    return row


def open_loan(loan_id: str) -> None:
    st.session_state["loan_id"] = loan_id
    st.switch_page(LOAN_DETAIL)


def loan_id_column() -> Any:
    """Column config that shows each ``fmt.loan_url`` link as its loan ID (opens in a new tab)."""
    return st.column_config.LinkColumn(
        "Loan ID", display_text=r"loan_id=([^&]+)", help="Open the loan's detail page in a new tab"
    )


def with_help(frame: Any, help_text: dict[str, str], config: dict | None = None) -> dict:
    """Column config for ``frame`` with each header's ? tooltip from ``help_text``.

    Columns already in ``config`` keep their settings and gain the help; the rest get a plain column.
    """
    config = dict(config or {})
    for col in frame.columns:
        if col in help_text:
            config[col] = {**(config.get(col) or {}), "help": help_text[col]}
    return config


def flash(message: str | None = None) -> None:
    """Show (and clear) a message saved before a rerun, or save one."""
    if message is not None:
        st.session_state["_flash"] = message
        return
    saved = st.session_state.pop("_flash", None)
    if saved:
        st.success(saved, icon=":material/check_circle:")


REVIEW_HELP = (
    "**Confirm**: the reasons make sense and the loan is worth watching. **Dismiss**: the reasons "
    "look wrong or misleading. A note is optional on either; notes are read when the model is "
    "retrained. A review records your judgment of the flag. It does not change the loan, its score "
    "or the list."
)
NOTE_MAX = 1000  # ReviewRequest.reason maxLength in openapi.yaml


def _save_review(loan_id: str, release: str, decision: str, analyst: str, note: str) -> dict | None:
    """POST the decision; the saved review, or None after showing why it was not saved."""
    try:
        saved = fetch(client().review, loan_id, release, decision, analyst, note.strip() or None)
    except APIError as exc:
        if exc.status == 409:
            st.warning(
                f"Loan {loan_id} is no longer in the review queue for {fmt.release_label(release)} "
                "(someone may have reviewed it). The queue has been refreshed."
            )
        else:
            st.error(f"The review was not saved: {exc.detail}")
        return None
    return saved or {"loan_id": loan_id, "release": release, "decision": decision}


@st.dialog("Dismiss this flag?")
def _confirm_dismiss(
    loan_id: str, release: str, key: str, analyst: str, done: Callable[[dict], None]
) -> None:
    note = st.session_state.get(f"{key}_note", "").strip()
    st.markdown(
        f"This records that the flag on loan `{loan_id}` looks wrong for {fmt.release_label(release)}. "
        "It does not change the loan, its score or the list, and you can change the decision later."
    )
    if note:
        st.markdown(f"**Your note:** {note}")
    else:
        st.caption("No note. To add one, cancel and write it in the note box first.")
    yes, no = st.columns(2)
    if yes.button(
        "Dismiss", key=f"{key}_dismiss_yes", type="primary", icon=":material/close:", width="stretch"
    ):
        saved = _save_review(loan_id, release, "dismiss", analyst, note)
        if saved:
            done(saved)
            st.rerun()  # closes the dialog
    if no.button("Cancel", key=f"{key}_dismiss_no", width="stretch"):
        st.rerun()


def review_controls(
    loan_id: str,
    release: str,
    key: str,
    announce: bool = True,
    on_saved: Callable[[dict], None] | None = None,
) -> dict | None:
    """An optional note, Confirm, and Dismiss (which asks first, in a dialog) for one loan.

    When a decision is saved, ``on_saved`` gets the saved review and, with ``announce``, the decision
    is flashed at the top of the page. Confirm then returns the review (the caller reruns); a
    dismissal confirmed in the dialog reruns the page itself and returns nothing.
    """

    def done(saved: dict) -> None:
        if announce:
            flash(f"{fmt.DECISION_LABELS[saved['decision']]} loan {loan_id}.")
        if on_saved:
            on_saved(saved)

    saved = None
    analyst = analyst_email()
    if not analyst:
        st.info("Choose your name in the sidebar to review loans.")
    note = st.text_area(
        "Note (optional)",
        key=f"{key}_note",
        max_chars=NOTE_MAX,
        placeholder="What you saw that supports your decision",
        disabled=not analyst,
    )
    confirm_col, dismiss_col = st.columns(2)
    if confirm_col.button(
        "Confirm",
        key=f"{key}_confirm",
        type="primary",
        icon=":material/check:",
        disabled=not analyst,
        width="stretch",
    ):
        saved = _save_review(loan_id, release, "confirm", analyst, note)
        if saved:
            done(saved)
    if dismiss_col.button(
        "Dismiss…", key=f"{key}_dismiss", icon=":material/close:", disabled=not analyst, width="stretch"
    ):
        _confirm_dismiss(loan_id, release, key, analyst, done)
    return saved
