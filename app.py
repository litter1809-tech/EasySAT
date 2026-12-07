"""Main Streamlit entrypoint and router for EasySAT."""

from __future__ import annotations

import base64
import json
import time

import streamlit as st
from streamlit.runtime.scriptrunner_utils.script_run_context import get_script_run_ctx

from easysat.db import EasySATDB, create_supabase_client
from easysat.legal import PRIVACY_POLICY_MD, TERMS_OF_SERVICE_MD, TRADEMARK_DISCLAIMER
from easysat.ui.auth_view import clear_auth_session_state, render_auth_gate
from easysat.ui.courses_view import render_courses
from easysat.ui.dashboard_view import render_dashboard
from easysat.ui.diagnostic_view import render_diagnostic
from easysat.ui.drill_view import render_drill
from easysat.ui.bluebook_view import render_bluebook_tracker
from easysat.ui.settings_view import render_settings
from easysat.ui.styles import get_logo_data_uri, inject_exam_css
from easysat.ui.suggestions_view import render_suggestions

NAV_PAGES: tuple[str, ...] = (
    "Dashboard",
    "Baseline Diagnostic",
    "Adaptive Drills",
    "Courses",
    "Bluebook Tracker",
    "Suggestions",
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


def _jwt_expiring_soon(token: str | None, leeway_seconds: int = 60) -> bool:
    """Check JWT exp claim locally without a network call; non-JWT tokens return False."""
    if not token or token.count(".") != 2:
        return False
    try:
        payload_b64 = token.split(".")[1]
        padding = "=" * (-len(payload_b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(payload_b64 + padding))
        exp = payload.get("exp")
        if isinstance(exp, (int, float)):
            return time.time() >= (float(exp) - leeway_seconds)
    except Exception:
        return False
    return False


def _is_auth_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(tok in msg for tok in ("401", "jwt", "expired", "invalid", "unauthorized", "refresh_token"))


def get_db() -> EasySATDB | None:
    """Return injected test DB or construct/reuse a per-session anon Supabase DB client."""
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
    cache_key = (url, anon_key, access_token, refresh_token)
    cached = st.session_state.get("_cached_db")
    if (
        isinstance(cached, tuple)
        and len(cached) == 2
        and cached[0] == cache_key
        and isinstance(cached[1], EasySATDB)
        and not _jwt_expiring_soon(access_token)
    ):
        return cached[1]

    try:
        client = create_supabase_client(
            url,
            anon_key,
            access_token=access_token,
            refresh_token=refresh_token,
        )
        if access_token or refresh_token:
            _sync_rotated_tokens(client)
        db_obj = EasySATDB(client)
        new_key = (
            url,
            anon_key,
            st.session_state.get("access_token"),
            st.session_state.get("refresh_token"),
        )
        st.session_state["_cached_db"] = (new_key, db_obj)
        return db_obj
    except Exception as exc:
        st.session_state.pop("_cached_db", None)
        if _is_auth_error(exc) and (access_token or refresh_token or st.session_state.get("user")):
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


def _set_page(page_name: str) -> None:
    st.session_state["current_page"] = page_name


def render_legal_footer() -> None:
    """Render persistent Terms of Service and Privacy Policy navigation footer."""
    st.divider()
    st.markdown(
        f'<p class="easysat-footer-disclaimer">{TRADEMARK_DISCLAIMER}</p>'
        '<p class="easysat-footer-links">'
        '<a href="https://litter1809-tech.github.io/privacy.html" target="_blank" rel="noopener">Privacy Policy</a>'
        ' · '
        '<a href="https://litter1809-tech.github.io/terms.html" target="_blank" rel="noopener">Terms of Service</a>'
        '</p>',
        unsafe_allow_html=True,
    )


def _render_legal_page(body_md: str, *, authenticated: bool) -> None:
    st.markdown(body_md)
    back_label = "Back to Dashboard" if authenticated else "Back to Sign In"
    if st.button(back_label, key="legal_back_btn"):
        navigate_to("Dashboard" if authenticated else "Auth")


def main() -> None:
    """Run the EasySAT application shell."""
    st.set_page_config(
        page_title="EasySAT — Digital SAT Prep",
        page_icon=get_logo_data_uri(),
        layout="wide",
        initial_sidebar_state="expanded",
    )
    inject_exam_css()

    qp_page = st.query_params.get("page")
    if qp_page in ("privacy", "terms"):
        if st.button("← Back to EasySAT", key="legal_qp_back_btn"):
            st.query_params.clear()
            st.rerun()
        st.markdown(PRIVACY_POLICY_MD if qp_page == "privacy" else TERMS_OF_SERVICE_MD)
        render_legal_footer()
        return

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
    cached_profile = st.session_state.get("profile")
    if isinstance(cached_profile, dict) and cached_profile.get("user_id") == user_id:
        profile = cached_profile
    else:
        try:
            fetched_profile = db.get_profile(user_id)
        except Exception as exc:
            if _is_auth_error(exc):
                clear_auth_session_state()
                st.session_state["auth_error_notice"] = "Session expired — please log in again"
                st.rerun()
                return
            st.error("Unable to load your profile right now. Please refresh and try again.")
            return

        profile = fetched_profile or {
            "user_id": user_id,
            "target_score": 1500,
            "diagnostic_completed": False,
        }
        st.session_state["profile"] = profile

    if current_page not in (*NAV_PAGES, "Terms of Service", "Privacy Policy"):
        current_page = "Dashboard"
        st.session_state["current_page"] = current_page

    prev_page = st.session_state.get("_last_page")
    if prev_page != current_page:
        if prev_page == "Adaptive Drills":
            ds = st.session_state.get("drill_state")
            if isinstance(ds, dict):
                ds["shown_at"] = None
        elif prev_page == "Baseline Diagnostic":
            dg = st.session_state.get("diag_state")
            if isinstance(dg, dict):
                dg["paused"] = True
        st.session_state["_last_page"] = current_page

    diagnostic_completed = bool(profile.get("diagnostic_completed", False))
    with st.sidebar:
        logo_uri = get_logo_data_uri()
        if logo_uri:
            st.markdown(
                f'<div class="easysat-brand-row">'
                f'<img class="easysat-logo-inline" src="{logo_uri}" alt="EasySAT logo" />'
                f'<span style="font-size: 1.55rem; font-weight: 700; color: #0F172A;">EasySAT</span>'
                f'</div>',
                unsafe_allow_html=True,
            )
        else:
            st.title("EasySAT")
        for page_name in NAV_PAGES:
            if diagnostic_completed and page_name == "Baseline Diagnostic":
                continue
            btn_type = "primary" if current_page == page_name else "secondary"
            st.button(
                page_name,
                key=f"nav_{page_name}",
                type=btn_type,
                use_container_width=True,
                on_click=_set_page,
                args=(page_name,),
            )

    if current_page == "Dashboard":
        render_dashboard(db, user_id, profile)
    elif current_page == "Baseline Diagnostic":
        render_diagnostic(db, user_id, profile)
    elif current_page == "Adaptive Drills":
        render_drill(db, user_id, profile)
    elif current_page == "Courses":
        render_courses()
    elif current_page == "Bluebook Tracker":
        render_bluebook_tracker(db, user_id)
    elif current_page == "Suggestions":
        render_suggestions(db, user_id)
    elif current_page == "Account Settings":
        render_settings(db, user, profile)
    elif current_page == "Terms of Service":
        _render_legal_page(TERMS_OF_SERVICE_MD, authenticated=True)
    elif current_page == "Privacy Policy":
        _render_legal_page(PRIVACY_POLICY_MD, authenticated=True)

    render_legal_footer()


if __name__ == "__main__" or get_script_run_ctx() is not None:
    main()
