"""Official College Board Bluebook Companion Tracker UI."""

from __future__ import annotations

import html
from datetime import datetime, timezone

import streamlit as st

from easysat.db import EasySATDB
from easysat.models import parse_utc
from easysat.taxonomy import DOMAINS

_BLUEBOOK_OFFICIAL_URL = "https://bluebook.app.collegeboard.org/"

_BLUEBOOK_MILESTONES: tuple[tuple[str, str], ...] = (
    ("Bluebook Practice Test 4", "Baseline check after finishing onboarding & first weak-skill drills."),
    ("Bluebook Practice Test 5", "Mid-prep check once foundational Band 1–4 accuracy is steady."),
    ("Bluebook Practice Test 6", "Target 1350+ checkpoint after drilling Band 4–6 R&W and Math."),
    ("Bluebook Practice Test 7", "Pacing & stamina check on Hard Module 2 conditions."),
    ("Bluebook Practice Test 8", "Target 1450+ checkpoint focusing on Band 5–7 trap elimination."),
    ("Bluebook Practice Test 9", "Final 2-week dress rehearsal under exact test-day timing."),
    ("Bluebook Practice Test 10", "Last calibration test 4–7 days before exam day."),
)


def _go_dashboard() -> None:
    st.session_state["current_page"] = "Dashboard"


def render_bluebook_tracker(db: EasySATDB, user_id: str) -> None:
    """Render the Official College Board Bluebook Companion Tracker."""
    st.button("← Back to Dashboard", key="bb_back_to_dashboard", on_click=_go_dashboard)
    st.header("Bluebook Tracker")
    st.subheader("Official College Board Bluebook Companion")
    st.write(
        "Take official College Board practice exams inside the official Bluebook app, "
        "then log your scores here to compare real practice tests against your EasySAT estimate."
    )
    st.link_button("Open Official Bluebook App", _BLUEBOOK_OFFICIAL_URL)

    use_cache = st.session_state.get("_test_db") is None
    bb_cache = st.session_state.get("_bluebook_logs_cache")
    if use_cache and isinstance(bb_cache, tuple) and bb_cache[0] == user_id:
        existing_logs = bb_cache[1]
    else:
        existing_logs = db.list_bluebook_logs(user_id)
        if use_cache:
            st.session_state["_bluebook_logs_cache"] = (user_id, existing_logs)
    logged_names = {log.test_name for log in existing_logs}

    with st.container(border=True):
        st.markdown("**Official Bluebook Milestones (Practice Tests 4–10)**")
        for test_name, guidance in _BLUEBOOK_MILESTONES:
            is_logged = test_name in logged_names
            badge_cls = "easysat-badge-logged" if is_logged else "easysat-badge-muted"
            badge = "Logged" if is_logged else "Not logged"
            st.markdown(
                f'- **{test_name}** <span class="{badge_cls}">{badge}</span>: {guidance}',
                unsafe_allow_html=True,
            )

    with st.form("bluebook_log_form", border=True):
        st.markdown("**Log an Official Bluebook Score**")
        test_name = st.selectbox(
            "Official Bluebook Test",
            options=[name for name, _ in _BLUEBOOK_MILESTONES],
            key="bb_test_name",
            accept_new_options=False,
        )
        score_cols = st.columns(2)
        with score_cols[0]:
            rw_score = st.number_input(
                "Reading & Writing Score (200–800)",
                min_value=200,
                max_value=800,
                value=600,
                step=10,
                key="bb_rw_score",
            )
        with score_cols[1]:
            math_score = st.number_input(
                "Math Score (200–800)",
                min_value=200,
                max_value=800,
                value=600,
                step=10,
                key="bb_math_score",
            )
        weak_domains = st.multiselect(
            "Weak Domains (optional)",
            options=list(DOMAINS.keys()),
            format_func=lambda slug: DOMAINS[slug].label,
            key="bb_weak_domains",
        )
        taken_date = st.date_input(
            "Test Date",
            value=datetime.now(timezone.utc).date(),
            key="bb_taken_date",
        )
        notes = st.text_area(
            "Notes & Takeaways (optional, plain text)",
            key="bb_notes",
        )
        if st.form_submit_button("Log Bluebook Score", type="primary", key="bb_submit"):
            rw_int = int(rw_score)
            math_int = int(math_score)
            if taken_date is None:
                st.error("Please choose a valid test date.")
            elif not (200 <= rw_int <= 800 and rw_int % 10 == 0):
                st.error("Reading & Writing score must be between 200 and 800 in steps of 10.")
            elif not (200 <= math_int <= 800 and math_int % 10 == 0):
                st.error("Math score must be between 200 and 800 in steps of 10.")
            else:
                taken_dt = datetime(
                    taken_date.year, taken_date.month, taken_date.day, tzinfo=timezone.utc
                )
                try:
                    db.add_bluebook_log(
                        user_id=user_id,
                        test_name=test_name,
                        rw_score=rw_int,
                        math_score=math_int,
                        weak_domains=list(weak_domains),
                        notes=str(notes).strip(),
                        taken_at=taken_dt,
                    )
                except Exception as exc:
                    st.error(f"Could not log Bluebook score: {exc}")
                else:
                    st.success(f"Logged {test_name} ({rw_int + math_int}).")
                    existing_logs = db.list_bluebook_logs(user_id)
                    if use_cache:
                        st.session_state["_bluebook_logs_cache"] = (user_id, existing_logs)
                    st.session_state["_data_version"] = st.session_state.get("_data_version", 0) + 1
                    st.rerun()

    if existing_logs:
        st.subheader("Logged Official Bluebook Scores")
        for log in existing_logs:
            taken_str = parse_utc(log.taken_at).strftime("%Y-%m-%d")
            total = int(log.rw_score) + int(log.math_score)
            safe_name = html.escape(log.test_name)
            weak_labels = ", ".join(
                DOMAINS[d].label if d in DOMAINS else html.escape(d)
                for d in log.weak_domains
            )
            with st.container(border=True):
                st.markdown(
                    f"**{safe_name}** — **{total}** "
                    f"(R&W {log.rw_score}, Math {log.math_score}) · {taken_str}"
                )
                if weak_labels:
                    st.caption(f"Weak domains: {weak_labels}")
                if log.notes.strip():
                    safe_notes = html.escape(log.notes.strip())
                    st.markdown(f"**Notes:** {safe_notes}")
