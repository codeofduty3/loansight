"""What every page shares: the API client, the release selector, errors, reviews and the AI note."""

from __future__ import annotations

import functools
import json
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import quote, unquote

import httpx
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from loansight_app import fmt
from loansight_app.api_client import APIError, LoanSightClient, _clean

LOAN_DETAIL = "app_pages/loan_detail.py"
CLIENT_KEY = "_api_client"  # tests seed a fake client here
RELEASES_TTL = 300  # seconds before the sidebar asks /releases again
DATA_TTL = 300  # seconds a GET answer is reused; a saved review clears them at once (see _save_review)
RELEASE_HELP = "The quarter-end release every page shows."
REVIEWER_COOKIE = "loansight_reviewer"  # the name picked at the gate, kept in this browser
REMEMBER_DAYS = 365
COOKIE_ACTION_KEY = "_reviewer_cookie"  # ("set", name) or ("clear", None), applied on the next run
CHECKED_COOKIE_KEY = "_reviewer_cookie_checked"  # the cookie is read once per session, not after a switch

API_DOWN = (
    "LoanSight data service is not responding. Showing nothing rather than stale data. Try again in a minute."
)


@functools.lru_cache(maxsize=4)
def _connection(base_url: str, api_key: str) -> LoanSightClient:
    """One HTTP connection pool per API, shared by every session (cache misses reuse it)."""
    return LoanSightClient(base_url, api_key)


@st.cache_data(ttl=DATA_TTL, show_spinner=False)
def _read(base_url: str, api_key: str, path: str, params: tuple[tuple[str, Any], ...]) -> Any:
    """One GET from the API. Cached across reruns and sessions: the data is the same for every reviewer
    (the release, the list, the reviews), so a rerun or a page switch does not wait on the network again.
    Errors are not cached; they raise as before."""
    return _connection(base_url, api_key).get(path, **dict(params))


class CachedClient(LoanSightClient):
    """The API client, with its GET reads served from ``_read``. POSTs (reviews, the agents) are never
    cached, and the CSV downloads still go straight to the API."""

    def __init__(self, base_url: str, api_key: str) -> None:
        super().__init__(base_url, api_key)
        self._base_url, self._api_key = base_url, api_key

    def get(self, path: str, **params: Any) -> Any:
        clean = sorted(_clean(params).items(), key=lambda item: item[0])
        return _read(self._base_url, self._api_key, path, tuple(clean))


def client() -> LoanSightClient:
    if CLIENT_KEY not in st.session_state:
        st.session_state[CLIENT_KEY] = CachedClient(st.secrets["api_url"], st.secrets["api_key"])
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


def signed_in_email() -> str | None:
    """The viewer's email when the app has its own sign-in configured (``st.login``), else None."""
    try:
        return st.user.get("email")
    except Exception:  # no user info in this runtime
        return None


def analyst_email() -> str | None:
    """The analyst reviews are recorded under: a signed-in user, or the reviewer picked at the gate."""
    return signed_in_email() or st.session_state.get("reviewer")


def _set_reviewer(name: str, team: dict[str, str], remember: bool) -> None:
    st.session_state["reviewer"] = team[name]
    st.session_state["reviewer_name"] = name
    if remember:
        st.session_state[COOKIE_ACTION_KEY] = ("set", name)


def _forget_reviewer() -> None:
    st.session_state.pop("reviewer", None)
    st.session_state.pop("reviewer_name", None)
    st.session_state[COOKIE_ACTION_KEY] = ("clear", None)


def _remembered_name() -> str | None:
    """The name this browser picked last time, from its cookie (empty when none)."""
    try:
        raw = st.context.cookies.get(REVIEWER_COOKIE)
    except Exception:  # no request context (bare runs)
        return None
    return unquote(raw) if raw else None


def _sync_cookie() -> None:
    """Write or clear the reviewer cookie queued by the gate or the sidebar.

    The cookie is set from a zero-height component, because only browser script can write it.
    The component is drawn once and removed on the next rerun.
    """
    action = st.session_state.pop(COOKIE_ACTION_KEY, None)
    if action is None:
        return
    kind, name = action
    value = quote(name) if kind == "set" else ""
    max_age = REMEMBER_DAYS * 24 * 60 * 60 if kind == "set" else 0
    components.html(
        f"""<script>
        document.cookie = {REVIEWER_COOKIE!r} + "=" + {value!r} + "; path=/; max-age={max_age}; SameSite=Lax"
            + (location.protocol === "https:" ? "; Secure" : "");
        </script>""",
        height=0,
    )


def reviewer_gate() -> None:
    """Stop the run until the analyst is known, before any page or the sidebar is drawn.

    The analyst is the signed-in user's email when the app has sign-in configured; otherwise it is a
    name picked from ``[access] reviewers``. The pick is remembered in this browser, so a reopened
    app goes straight through. The first run of a session reads the cookie; after that, only the
    session decides, so "Switch reviewer" really asks again.
    """
    _sync_cookie()
    if analyst_email():
        return
    team = reviewers()
    if not team:
        st.error(
            "LoanSight cannot open: no reviewer list is set. Add `[access] reviewers` "
            "(Name=email pairs) to the app's secrets.",
            icon=":material/block:",
        )
        st.stop()
    if not st.session_state.get(CHECKED_COOKIE_KEY):
        st.session_state[CHECKED_COOKIE_KEY] = True
        remembered = _remembered_name()
        if remembered in team:
            _set_reviewer(remembered, team, remember=False)
            return
    _login_page(team)
    st.stop()


def _login_page(team: dict[str, str]) -> None:
    st.title("LoanSight")
    _, middle, _ = st.columns([1, 2, 1])
    with middle.container(border=True):
        st.subheader("Who is reviewing?")
        st.caption(
            "Choose your name. Your reviews are recorded under it. This browser remembers "
            "your choice until you switch reviewers."
        )
        with st.form("reviewer_login", border=False):
            name = st.selectbox(
                "Your name", sorted(team), index=None, placeholder="Choose your name", key="login_name"
            )
            if st.form_submit_button("Continue", type="primary", icon=":material/login:", width="stretch"):
                if name:
                    _set_reviewer(name, team, remember=True)
                    st.rerun()
                st.error("Choose your name to continue.")


def _switch_reviewer() -> None:
    _forget_reviewer()


def api_down() -> None:
    st.error(API_DOWN, icon=":material/cloud_off:")
    st.stop()


TOOL_ARGS_CHARS = 200  # a long SQL query is cut short in the table; the expander shows the rest of the row


def tool_calls(calls: list[dict] | None) -> None:
    """The data tools an agent called for one answer, in order: the tool, the arguments it sent, whether
    it worked and how long it took. The list comes from the API's ``tool_calls``."""
    if not calls:
        st.caption("No data tools ran for this answer.")
        return
    rows = []
    for i, call in enumerate(calls, 1):
        args = json.dumps(call["args"], ensure_ascii=False, default=str)
        rows.append(
            {
                "#": i,
                "Tool": call["tool"],
                "Arguments": args if len(args) <= TOOL_ARGS_CHARS else args[: TOOL_ARGS_CHARS - 1] + "…",
                "Result": "ok" if call["ok"] else (call.get("error_code") or "failed"),
                "Time (ms)": call["latency_ms"],
            }
        )
    with st.expander(f"Tool calls ({len(calls)})"):
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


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


def release_bar(*, at_top: bool) -> None:
    """The release selector. On the home page (``at_top``) it sits at the top of the main area; on every
    other page it is in the sidebar, where the reviewer is.

    Rendered once by Home.py before the page, so every page reads the same ``release``.
    """
    try:
        releases = _releases()
    except (APIError, httpx.HTTPError):
        releases = []
        (st.container() if at_top else st.sidebar).warning("Releases unavailable: the API is not responding.")
    st.session_state["_release_rows"] = {r["release"]: r for r in releases}
    if not releases:
        return
    options = [r["release"] for r in releases]
    live = next((r["release"] for r in releases if r.get("is_live")), options[0])
    if st.session_state.get("release") not in options:
        # A new tab opened from a loan link names its release in the address.
        asked = st.query_params.get("release")
        st.session_state["release"] = asked if asked in options else live

    def label(release: str) -> str:
        return fmt.release_label(release) + (" · live" if release == live else "")

    row = current_release()
    caption = (
        f"Data as of **{fmt.release_label(row['release'])}** · Outcomes: "
        f"{fmt.OUTCOME_STATUS_LABELS.get(row.get('outcome_status'), '—')}"
    )
    if not at_top:
        with st.sidebar:
            st.selectbox("Release", options, format_func=label, key="release", help=RELEASE_HELP)
            st.caption(caption)
        return
    with st.container(border=True):
        pick, servicer_pick, info = st.columns([1, 1, 2], vertical_alignment="center")
        pick.selectbox("Release", options, format_func=label, key="release", help=RELEASE_HELP)
        servicer_select(servicer_pick)  # on Home the Servicer filter sits beside the release
        info.caption(caption)


SERVICER_KEY = "servicer"  # the sidebar's Servicer filter, kept in session state for every page
SERVICER_HELP = "Narrows the loan pages to one servicer. Pages marked as covering all servicers ignore it."


def servicer() -> str | None:
    """The servicer the sidebar filter names, or None for all servicers."""
    return st.session_state.get(SERVICER_KEY)


def servicer_select(where: Any) -> None:
    """The Servicer selectbox, drawn in ``where`` (a sidebar or a column). Its choices are the servicers at
    the selected release; a servicer that is not in them (another release) goes back to All servicers."""
    rel = st.session_state.get("release")
    if not rel:
        return
    groups = fetch(client().portfolio_summary, rel, "servicer")["groups"]
    options = sorted(g["group"] for g in groups)
    if servicer() not in [None, *options]:
        st.session_state[SERVICER_KEY] = None
    where.selectbox(
        "Servicer",
        [None, *options],
        format_func=lambda s: "All servicers" if s is None else s,
        key=SERVICER_KEY,
        help=SERVICER_HELP,
    )


def servicer_bar() -> None:
    """The Servicer filter in the sidebar, on every page but Home (where release_bar draws it beside the
    release)."""
    with st.sidebar:
        servicer_select(st)


def group_choices(groups: dict[str, str], key: str) -> list[str]:
    """The keys of a group-by picker. Grouping by servicer is offered only with All servicers selected:
    a single servicer has one group. A pick that is no longer offered is dropped, so the picker falls back
    to its first choice."""
    choices = [g for g in groups if not (g == "servicer" and servicer())]
    if st.session_state.get(key) not in choices:
        st.session_state.pop(key, None)
    return choices


def not_by_servicer() -> None:
    """Say, on a page the servicer filter does not reach, that it covers every servicer."""
    if servicer():
        st.info(
            f"This page covers all servicers, so the Servicer filter ({servicer()}) does not apply here.",
            icon=":material/info:",
        )


def sidebar() -> None:
    """The reviewer, rendered once by Home.py for every page."""
    with st.sidebar:
        st.caption(f"Reviewing as {analyst_email()}")
        if not signed_in_email():  # a picked reviewer; a signed-in user has no switch
            st.button("Switch reviewer", on_click=_switch_reviewer, icon=":material/swap_horiz:")


def current_release() -> dict | None:
    rows = st.session_state.get("_release_rows") or {}
    return rows.get(st.session_state.get("release"))


def require_release() -> dict:
    """The selected release, or the API-down banner when the sidebar could not load releases."""
    row = current_release()
    if row is None:
        api_down()
    return row


AI_NOTE = "AI can make mistakes. Check an answer against the loan data and its sources before you rely on it."


def ai_note() -> None:
    """The general warning under every AI agent's output: small and quiet, but always there."""
    st.caption(AI_NOTE, help="The Portfolio Analyst and the Risk Explainer are AI agents.")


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
        _read.clear()  # the queue, the list and the reviews changed: the next read goes to the API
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
    if not analyst:  # the gate picks a reviewer first, so this only guards a broken session
        st.info("Choose your name to review loans.")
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
