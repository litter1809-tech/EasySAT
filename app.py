"""Main Streamlit entrypoint and router for EasySAT."""

from __future__ import annotations

import streamlit as st
from streamlit.runtime.scriptrunner_utils.script_run_context import get_script_run_ctx

from easysat.db import EasySATDB, create_supabase_client
from easysat.legal import PRIVACY_POLICY_MD, TERMS_OF_SERVICE_MD, TRADEMARK_DISCLAIMER
from easysat.ui.auth_view import clear_auth_session_state, render_auth_gate
from easysat.ui.settings_view import render_settings
from easysat.ui.styles import inject_exam_css

NAV_PAGES: tuple[str, ...] = (
    "Dashboard",
    "Baseline Diagnostic",
    "Adaptive Drills",
    "Timed Mocks",
    "Account Settings",
)


def _sync_rotated_tokens(client: object) -> None:
    """Persist rotated access/refresh tokens returned by Supabase client.auth.get_session()."""
    auth = getattr(client, "auth", None)
    get_session = getattr(auth, "get_session", None)
    if not callable(get_session):
        return
    session_res = get_session()
    session_obj = getattr(session_res, "session", session_res)
    if session_obj is None:
        return
    new_access = getattr(session_obj, "access_token", None)
    new_refresh = getattr(session_obj, "refresh_token", None)
    if isinstance(new_access, str) and new_access:
        st.session_state["access_token"] = new_access
    if isinstance(new_refresh, str) and new_refresh:
        st.session_state["refresh_token"] = new_refresh


def get_db() -> EasySATDB | None:
    """Return injected test DB or construct a per-session anon Supabase DB client."""
    test_db = st.session_state.get("_test_db")
    if test_db is not None:
        return test_db

    try:
        url = str(st.secrets["SUPABASE_URL"]).strip()
        anon_key = str(st.secrets["SUPABASE_ANON_KEY"]).strip()
    except Exception:
        return None

    if not url or not anon_key:
        return None

    access_token = st.session_state.get("access_token")
    refresh_token = st.session_state.get("refresh_token")
    try:
        client = create_supabase_client(
            url,
            anon_key,
            access_token=access_token,
            refresh_token=refresh_token,
        )
        if access_token or refresh_token:
            _sync_rotated_tokens(client)
        return EasySATDB(client)
    except Exception:
        if access_token or refresh_token or st.session_state.get("user"):
            clear_auth_session_state()
            st.session_state["auth_error_notice"] = "Session expired — please log in again"
            try:
                return EasySATDB(create_supabase_client(url, anon_key))
            except Exception:
                return None
        return None


def navigate_to(page_name: str) -> None:
    """Switch active page in session state and trigger a rerun."""
    st.session_state["current_page"] = page_name
    st.rerun()


def render_legal_footer() -> None:
    """Render persistent Terms of Service and Privacy Policy navigation footer."""
    st.divider()
    st.caption(TRADEMARK_DISCLAIMER)
    col_tos, col_priv = st.columns(2)
    with col_tos:
        if st.button("Terms of Service", key="footer_tos_btn", use_container_width=True):
            navigate_to("Terms of Service")
    with col_priv:
        if st.button("Privacy Policy", key="footer_privacy_btn", use_container_width=True):
            navigate_to("Privacy Policy")


def _render_legal_page(body_md: str, *, authenticated: bool) -> None:
    st.markdown(body_md)
    back_label = "Back to Dashboard" if authenticated else "Back to Sign In"
    if st.button(back_label, key="legal_back_btn"):
        navigate_to("Dashboard" if authenticated else "Auth")


# Placeholder views replaced by Tasks 9 & 10.
def render_dashboard(db: EasySATDB, user_id: str, profile: dict) -> None:
    st.header("Dashboard")
    st.info("Dashboard metrics and study recommendations are coming in the next step.")


def render_diagnostic(db: EasySATDB, user_id: str) -> None:
    st.header("Baseline Diagnostic")
    st.info("The 16-question adaptive Baseline Diagnostic is coming in the next step.")


def render_drill(db: EasySATDB, user_id: str, profile: dict) -> None:
    st.header("Adaptive Drills")
    st.info("Targeted Adaptive Drills are coming in the next step.")


def render_mocks(db: EasySATDB, user_id: str, profile: dict) -> None:
    st.header("Timed Mocks")
    st.info("Timed 2-module MST Mocks and Bluebook Tracker are coming in the next step.")


def main() -> None:
    """Run the EasySAT application shell."""
    st.set_page_config(
        page_title="EasySAT — Digital SAT Prep",
        page_icon="📘",
        layout="wide",
    )
    inject_exam_css()

    db = get_db()
    user = st.session_state.get("user")
    current_page = st.session_state.get("current_page")

    if not user:
        if current_page == "Terms of Service":
            _render_legal_page(TERMS_OF_SERVICE_MD, authenticated=False)
        elif current_page == "Privacy Policy":
            _render_legal_page(PRIVACY_POLICY_MD, authenticated=False)
        else:
            render_auth_gate(db)
        render_legal_footer()
        return

    if db is None:
        clear_auth_session_state()
        render_auth_gate(None)
        render_legal_footer()
        return

    user_id = str(user["id"])
    try:
        fetched_profile = db.get_profile(user_id)
    except Exception:
        clear_auth_session_state()
        st.session_state["auth_error_notice"] = "Session expired — please log in again"
        st.rerun()
        return

    profile = fetched_profile or dict(
        st.session_state.get("profile")
        or {"user_id": user_id, "target_score": 1500, "diagnostic_completed": False}
    )

    if current_page not in (*NAV_PAGES, "Terms of Service", "Privacy Policy"):
        current_page = "Dashboard"
        st.session_state["current_page"] = current_page

    with st.sidebar:
        st.title("EasySAT")
        st.caption(user.get("email", ""))
        for page_name in NAV_PAGES:
            btn_type = "primary" if current_page == page_name else "secondary"
            if st.button(
                page_name,
                key=f"nav_{page_name}",
                type=btn_type,
                use_container_width=True,
            ):
                navigate_to(page_name)

    if current_page == "Dashboard":
        render_dashboard(db, user_id, profile)
    elif current_page == "Baseline Diagnostic":
        render_diagnostic(db, user_id)
    elif current_page == "Adaptive Drills":
        render_drill(db, user_id, profile)
    elif current_page == "Timed Mocks":
        render_mocks(db, user_id, profile)
    elif current_page == "Account Settings":
        render_settings(db, user, profile)
    elif current_page == "Terms of Service":
        _render_legal_page(TERMS_OF_SERVICE_MD, authenticated=True)
    elif current_page == "Privacy Policy":
        _render_legal_page(PRIVACY_POLICY_MD, authenticated=True)

    render_legal_footer()


if __name__ == "__main__" or get_script_run_ctx() is not None:
    main()
