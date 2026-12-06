"""Authentication gate (Sign Up, Log In, Reset Password) and session hygiene helpers."""

from __future__ import annotations

import logging
from pathlib import Path

import streamlit as st

from easysat.db import EasySATDB
from easysat.legal import TOS_VERSION
from easysat.models import Choice, Question
from easysat.ui.drill_view import (
    _render_answer_input,
    render_three_block_explanation,
    validate_and_grade_answer,
)
from easysat.ui.styles import escape_currency_dollars, get_logo_data_uri

_LOG = logging.getLogger(__name__)
_ASSETS_DIR = Path(__file__).resolve().parents[2] / "assets"
_SCORE_PROGRESSION_PATH = (
    _ASSETS_DIR / "score_progression.jpg"
    if (_ASSETS_DIR / "score_progression.jpg").is_file()
    else _ASSETS_DIR / "score_progression.png"
)

_SAMPLE_QUESTION = Question(
    id="00000000-0000-4000-8000-000000000000",
    pool="drill",
    section="math",
    domain="algebra",
    sub_skill="linear_eq_one_var",
    band=3,
    format="mcq",
    stimulus_md="A linear model for a tutoring plan is given by $3(x - 4) + 7 = 2x + 9$.",
    prompt_md="What is the value of $x + 2$?",
    choices=[
        Choice(key="A", text="14", trap_type="solved_wrong_target", why_wrong="14 is the value of $x$, not $x + 2$."),
        Choice(key="B", text="16", trap_type=None, why_wrong=None),
        Choice(key="C", text="12", trap_type="sign_error", why_wrong="Results from dropping the sign when distributing $3(x - 4)$."),
        Choice(key="D", text="4", trap_type="arithmetic", why_wrong="Combines constants before isolating $x$."),
    ],
    correct_answer="B",
    explanation_core="Solve for $x$ first, then check what the question asks for ($x + 2$) before picking a choice.",
    explanation_steps="Expand $3(x - 4) + 7 = 2x + 9$ to $3x - 5 = 2x + 9$, so $x = 14$. Therefore, $x + 2 = 16$.",
    desmos_tip="Type $3(x - 4) + 7 = 2x + 9$ into Desmos to read $x = 14$ directly from the vertical line.",
    target_seconds=60,
    blueprint_tag="algebra_sample",
    status="active",
)

_PASSWORD_WIDGET_KEYS = (
    "signup_password",
    "signup_confirm_password",
    "login_password",
    "settings_new_password",
    "settings_confirm_password",
)


def _reset_auth_password_inputs() -> None:
    """Overwrite auth password widget values with empty strings before rerun."""
    for key in ("signup_password", "signup_confirm_password", "login_password"):
        if key in st.session_state:
            st.session_state[key] = ""


def _clear_password_keys() -> None:
    for key in _PASSWORD_WIDGET_KEYS:
        st.session_state.pop(key, None)


def clear_auth_session_state() -> None:
    """Remove all user, token, and study state keys while preserving test DB hooks."""
    for key in list(st.session_state.keys()):
        if key != "_test_db":
            del st.session_state[key]


def _get_app_url_secret() -> str | None:
    try:
        raw = st.secrets.get("APP_URL")
    except Exception:
        return None
    return str(raw).strip() if raw else None


def _handle_signup(db: EasySATDB | None) -> None:
    clean_email = str(st.session_state.get("signup_email", "")).strip()
    password = str(st.session_state.get("signup_password", ""))
    confirm_password = str(st.session_state.get("signup_confirm_password", ""))
    target_score = int(st.session_state.get("signup_target_score", 1500))
    accepted_tos = bool(st.session_state.get("signup_tos_accepted", False))
    _reset_auth_password_inputs()

    if not accepted_tos:
        st.session_state["auth_signup_error"] = (
            "You must confirm that you are at least 13 years old and agree to the "
            "Terms of Service and Privacy Policy."
        )
        return
    if not clean_email or "@" not in clean_email:
        st.session_state["auth_signup_error"] = "Please enter a valid email address."
        return
    if len(password) < 8:
        st.session_state["auth_signup_error"] = "Password must be at least 8 characters."
        return
    if password != confirm_password:
        st.session_state["auth_signup_error"] = "Passwords do not match."
        return
    if db is None:
        st.session_state["auth_signup_error"] = (
            "Authentication service is unavailable until Supabase secrets are configured."
        )
        return

    res = db.sign_up(
        clean_email,
        password,
        target_score=target_score,
        tos_version=TOS_VERSION,
    )
    if not res.ok:
        st.session_state["auth_signup_error"] = res.error or "Unable to create account."
        return
    if res.needs_email_confirmation or not res.access_token:
        st.session_state["auth_success_notice"] = (
            "Account created! Check your email inbox and click the confirmation "
            "link before logging in."
        )
        return

    _clear_password_keys()
    st.session_state["user"] = {"id": res.user_id, "email": res.email}
    st.session_state["access_token"] = res.access_token
    if res.refresh_token:
        st.session_state["refresh_token"] = res.refresh_token
    st.session_state.pop("current_page", None)


def _handle_login(db: EasySATDB | None) -> None:
    clean_email = str(st.session_state.get("login_email", "")).strip()
    password = str(st.session_state.get("login_password", ""))
    _reset_auth_password_inputs()

    if db is None:
        st.session_state["auth_login_error"] = (
            "Authentication service is unavailable until Supabase secrets are configured."
        )
        return

    res = db.sign_in(clean_email, password)
    if not res.ok or not res.access_token or not res.user_id:
        st.session_state["auth_login_error"] = "Invalid email or password"
        return

    _clear_password_keys()
    st.session_state["user"] = {"id": res.user_id, "email": res.email}
    st.session_state["access_token"] = res.access_token
    if res.refresh_token:
        st.session_state["refresh_token"] = res.refresh_token
    st.session_state.pop("current_page", None)


def _render_guest_preview() -> None:
    submitted = bool(st.session_state.get("guest_preview_submitted", False))
    with st.container(border=True):
        st.caption(f"Sample Question · Target {_SAMPLE_QUESTION.target_seconds}s")
        if _SAMPLE_QUESTION.stimulus_md.strip():
            st.markdown(escape_currency_dollars(_SAMPLE_QUESTION.stimulus_md))
        st.markdown(escape_currency_dollars(_SAMPLE_QUESTION.prompt_md))
        selected_mcq, raw_spr = _render_answer_input(
            _SAMPLE_QUESTION,
            key_prefix="guest_sample",
            disabled=submitted,
            allow_strikethrough=True,
        )

        if not submitted:
            if st.button(
                "Submit Answer",
                type="primary",
                key="guest_preview_submit",
                use_container_width=True,
            ):
                valid, answer, is_correct, err = validate_and_grade_answer(
                    _SAMPLE_QUESTION, selected_mcq, raw_spr
                )
                if not valid or answer is None:
                    st.error(err or "Please select an answer choice before submitting.")
                    return
                st.session_state["guest_preview_submitted"] = True
                st.session_state["guest_preview_answer"] = answer
                st.session_state["guest_preview_correct"] = is_correct
                st.rerun()
        else:
            is_correct = bool(st.session_state.get("guest_preview_correct", False))
            chosen = st.session_state.get("guest_preview_answer", "")
            if is_correct:
                st.success(f"Correct! Your answer: **{chosen}** — Create a free account on the left to save your progress.")
            else:
                st.error(
                    f"Incorrect — you answered **{chosen}**. Correct answer: **{_SAMPLE_QUESTION.correct_answer}**."
                )
            with st.expander("Explanation & Strategy", expanded=True):
                render_three_block_explanation(_SAMPLE_QUESTION)


def render_auth_gate(db: EasySATDB | None) -> None:
    """Render required upfront Sign Up / Log In / Reset Password gate."""
    col_left, col_right = st.columns([1.15, 0.85], gap="large")
    with col_left:
        with st.container(border=True):
            logo_uri = get_logo_data_uri()
            if logo_uri:
                st.markdown(
                    f'<img class="easysat-logo-auth" src="{logo_uri}" alt="EasySAT logo" />',
                    unsafe_allow_html=True,
                )
            st.title("EasySAT")
            st.markdown(
                "**Go from 1000 to 1500+** on the Digital SAT with targeted adaptive drills, "
                "plain-English explanations, and realistic score tracking."
            )
            st.markdown(
                "Sign up with your email and password to **save your progress**, "
                "track weak topics, and build your estimated score."
            )
            st.markdown(
                "EasySAT is **completely free and always will be** — our goal isn't profit, just helping students succeed."
            )

            if db is None:
                st.warning(
                    "Authentication service is not configured yet. Add `SUPABASE_URL` and "
                    "`SUPABASE_ANON_KEY` in `.streamlit/secrets.toml` to enable sign up and log in."
                )

            expired_notice = st.session_state.pop("auth_error_notice", None)
            if expired_notice:
                st.warning(expired_notice)

            notice = st.session_state.pop("auth_success_notice", None)
            if notice:
                st.success(notice)

            tab_signup, tab_login, tab_reset = st.tabs(["Sign Up", "Log In", "Reset Password"])

            with tab_signup:
                signup_error = st.session_state.pop("auth_signup_error", None)
                if signup_error:
                    st.error(signup_error)
                with st.form("auth_signup_form", border=False):
                    st.text_input("Email", key="signup_email")
                    st.text_input(
                        "Password (minimum 8 characters)",
                        type="password",
                        key="signup_password",
                    )
                    st.text_input(
                        "Confirm Password",
                        type="password",
                        key="signup_confirm_password",
                    )
                    st.number_input(
                        "Target SAT Score",
                        min_value=400,
                        max_value=1600,
                        value=1500,
                        step=10,
                        key="signup_target_score",
                    )
                    st.checkbox(
                        "I am at least 13 years old and agree to the Terms of Service and Privacy Policy",
                        key="signup_tos_accepted",
                    )
                    st.form_submit_button(
                        "Create Account",
                        type="primary",
                        key="signup_submit",
                        on_click=_handle_signup,
                        args=(db,),
                        width="stretch",
                    )

            with tab_login:
                login_error = st.session_state.pop("auth_login_error", None)
                if login_error:
                    st.error(login_error)
                with st.form("auth_login_form", border=False):
                    st.text_input("Email", key="login_email")
                    st.text_input("Password", type="password", key="login_password")
                    st.form_submit_button(
                        "Log In",
                        type="primary",
                        key="login_submit",
                        on_click=_handle_login,
                        args=(db,),
                        width="stretch",
                    )

            with tab_reset:
                with st.form("auth_reset_form", border=False):
                    reset_email = st.text_input("Account Email", key="reset_email")
                    if st.form_submit_button(
                        "Send Reset Link",
                        key="reset_submit",
                        width="stretch",
                    ):
                        clean_reset = reset_email.strip()
                        if not clean_reset or "@" not in clean_reset:
                            st.error("Please enter a valid email address.")
                        elif db is None:
                            st.error("Authentication service is unavailable until Supabase secrets are configured.")
                        else:
                            try:
                                db.reset_password(clean_reset, redirect_to=_get_app_url_secret())
                            except Exception as exc:
                                _LOG.warning("Password reset failed: %s", exc)
                            st.success(
                                "If an account exists for that email, a password reset link has been sent."
                            )

    with col_right:
        if _SCORE_PROGRESSION_PATH.is_file():
            with st.container(key="auth_score_showcase", border=True):
                st.markdown("**1190 PSAT → 1550 SAT (+360 Points)**")
                st.caption("770 RW · 780 Math")
                st.image(str(_SCORE_PROGRESSION_PATH), use_container_width=True)
                st.caption(
                    "Built by a 1550 scorer (1190 PSAT to 1550 SAT) using the study system behind this app."
                )

        if st.button(
            "Try a Sample Question (No Sign-Up Required)",
            key="auth_guest_preview_btn",
            type="secondary",
            width="stretch",
        ):
            st.session_state["guest_preview_active"] = not st.session_state.get(
                "guest_preview_active", False
            )
            st.rerun()

        if st.session_state.get("guest_preview_active"):
            _render_guest_preview()
