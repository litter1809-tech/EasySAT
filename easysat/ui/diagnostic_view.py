"""16-question adaptive Baseline Diagnostic UI (8 R&W then 8 Math)."""

from __future__ import annotations

from datetime import datetime, timezone
import threading
import time

import streamlit as st

from easysat.db import EasySATDB
from easysat.models import Question, ScoreEstimate
from easysat.rating import clamp_elapsed_seconds
from easysat.selector import select_next_diagnostic
from easysat.ui.drill_view import (
    get_cached_drill_questions,
    render_question_workspace,
    validate_and_grade_answer,
)

_SECTION_TARGET_ITEMS = 8


def _new_diag_state(user_id: str, *, started: bool) -> dict:
    return {
        "user_id": user_id,
        "started": started,
        "paused": False,
        "completed": False,
        "item_nonce": 0,
        "target_band": 4,
        "miss_streak": 0,
        "rw_exhausted": False,
        "math_exhausted": False,
        "rw_results": [],
        "math_results": [],
        "completed_ids": set(),
        "covered_rw_domains": [],
        "covered_math_domains": [],
        "current_question": None,
        "shown_at": None,
        "started_at_mono": None,
        "summary_estimate": None,
    }


def _serialize_diag_state(diag_state: dict) -> dict:
    return {
        "item_nonce": diag_state["item_nonce"],
        "target_band": diag_state["target_band"],
        "miss_streak": diag_state["miss_streak"],
        "rw_exhausted": diag_state["rw_exhausted"],
        "math_exhausted": diag_state["math_exhausted"],
        "rw_results": [[q.id, ans, ok, el] for q, ans, ok, el in diag_state["rw_results"]],
        "math_results": [[q.id, ans, ok, el] for q, ans, ok, el in diag_state["math_results"]],
        "covered_rw_domains": list(diag_state["covered_rw_domains"]),
        "covered_math_domains": list(diag_state["covered_math_domains"]),
    }


def _restore_diag_state(db: EasySATDB, user_id: str, saved: dict) -> dict | None:
    if not isinstance(saved, dict):
        return None
    rw_raw = saved.get("rw_results") or []
    math_raw = saved.get("math_results") or []
    if not rw_raw and not math_raw:
        return None
    q_by_id = {q.id: q for q in get_cached_drill_questions(db)}
    rw_results = [
        (q_by_id[qid], ans, bool(ok), int(el))
        for qid, ans, ok, el in rw_raw
        if qid in q_by_id
    ]
    math_results = [
        (q_by_id[qid], ans, bool(ok), int(el))
        for qid, ans, ok, el in math_raw
        if qid in q_by_id
    ]
    state = _new_diag_state(user_id, started=True)
    state["item_nonce"] = int(saved.get("item_nonce") or (len(rw_results) + len(math_results)))
    state["target_band"] = int(saved.get("target_band") or 4)
    state["miss_streak"] = int(saved.get("miss_streak") or 0)
    state["rw_exhausted"] = bool(saved.get("rw_exhausted", False))
    state["math_exhausted"] = bool(saved.get("math_exhausted", False))
    state["rw_results"] = rw_results
    state["math_results"] = math_results
    state["completed_ids"] = {q.id for q, _, _, _ in (*rw_results, *math_results)}
    state["covered_rw_domains"] = list(saved.get("covered_rw_domains") or [q.domain for q, _, _, _ in rw_results])
    state["covered_math_domains"] = list(saved.get("covered_math_domains") or [q.domain for q, _, _, _ in math_results])
    return state


def _complete_diagnostic(db: EasySATDB, user_id: str, diag_state: dict) -> bool:
    try:
        estimate = db.save_diagnostic_completion(
            user_id,
            diag_state["rw_results"],
            diag_state["math_results"],
        )
    except Exception as exc:
        st.error(f"Could not save diagnostic results: {exc}")
        return False
    if isinstance(st.session_state.get("profile"), dict):
        st.session_state["profile"]["diagnostic_completed"] = True
        st.session_state["profile"]["diagnostic_state_json"] = None
    diag_state["summary_estimate"] = estimate
    diag_state["current_question"] = None
    diag_state["completed"] = True
    st.session_state["_data_version"] = st.session_state.get("_data_version", 0) + 1
    return True


def _pick_next_diagnostic_question(db: EasySATDB, user_id: str, diag_state: dict) -> None:
    pool = get_cached_drill_questions(db)
    rw_done = len(diag_state["rw_results"])
    math_done = len(diag_state["math_results"])

    if rw_done < _SECTION_TARGET_ITEMS and not diag_state["rw_exhausted"]:
        q = select_next_diagnostic(
            questions=pool,
            completed_ids=diag_state["completed_ids"],
            section="rw",
            covered_domains=diag_state["covered_rw_domains"],
            target_band=diag_state["target_band"],
        )
        if q is not None:
            diag_state["current_question"] = q
            diag_state["shown_at"] = datetime.now(timezone.utc)
            return
        diag_state["rw_exhausted"] = True
        diag_state["target_band"] = 4
        diag_state["miss_streak"] = 0

    if math_done < _SECTION_TARGET_ITEMS and not diag_state["math_exhausted"]:
        q = select_next_diagnostic(
            questions=pool,
            completed_ids=diag_state["completed_ids"],
            section="math",
            covered_domains=diag_state["covered_math_domains"],
            target_band=diag_state["target_band"],
        )
        if q is not None:
            diag_state["current_question"] = q
            diag_state["shown_at"] = datetime.now(timezone.utc)
            return
        diag_state["math_exhausted"] = True

    if diag_state["rw_results"] or diag_state["math_results"]:
        _complete_diagnostic(db, user_id, diag_state)


def _render_summary(diag_state: dict) -> None:
    rw_results = diag_state["rw_results"]
    math_results = diag_state["math_results"]
    rw_correct = sum(1 for _, _, ok, _ in rw_results if ok)
    math_correct = sum(1 for _, _, ok, _ in math_results if ok)

    st.success("Diagnostic Complete! Your adaptive skill profile has been calibrated.")
    with st.container(border=True):
        st.subheader("Baseline Diagnostic Summary")
        acc_cols = st.columns(2)
        acc_cols[0].metric("Reading & Writing Accuracy", f"{rw_correct} / {len(rw_results)}")
        acc_cols[1].metric("Math Accuracy", f"{math_correct} / {len(math_results)}")

        estimate: ScoreEstimate | None = diag_state.get("summary_estimate")
        if estimate is not None and estimate.unlocked:
            score_cols = st.columns(3)
            score_cols[0].metric(
                "Estimated Total Score",
                f"{estimate.total_score} ± {estimate.total_uncertainty}",
            )
            score_cols[1].metric(
                "Reading & Writing",
                f"{estimate.rw_score} ± {estimate.rw_uncertainty}",
            )
            score_cols[2].metric(
                "Math",
                f"{estimate.math_score} ± {estimate.math_uncertainty}",
            )
        elif estimate is not None:
            st.info(
                f"Estimated Score unlocks after ≥12 total items (≥6 R&W and ≥6 Math). "
                f"Remaining: {estimate.remaining_rw_to_unlock} R&W, "
                f"{estimate.remaining_math_to_unlock} Math."
            )

    nav_cols = st.columns(2)
    with nav_cols[0]:
        if st.button("View Dashboard", type="primary", key="diag_summary_dash"):
            st.session_state["current_page"] = "Dashboard"
            st.rerun()
    with nav_cols[1]:
        if st.button("Start Targeted Practice", key="diag_summary_drills"):
            st.session_state["current_page"] = "Adaptive Drills"
            st.rerun()


def render_diagnostic(db: EasySATDB, user_id: str, profile: dict | None = None) -> None:
    """Render the 16-question adaptive Baseline Diagnostic (8 R&W + 8 Math)."""
    st.header("Baseline Diagnostic")
    st.caption(
        "16 adaptive questions (8 Reading & Writing, then 8 Math) with explanations hidden "
        "for speed. Your Estimated Score unlocks after ≥12 total items (≥6 R&W and ≥6 Math)."
    )

    if profile is None:
        profile = db.get_profile(user_id)
    already_completed = bool(profile.get("diagnostic_completed", False))

    diag_state = st.session_state.get("diag_state")
    if not isinstance(diag_state, dict) or diag_state.get("user_id") != user_id:
        restored = _restore_diag_state(db, user_id, profile.get("diagnostic_state_json") or {})
        diag_state = restored if restored is not None else _new_diag_state(user_id, started=not already_completed)
        st.session_state["diag_state"] = diag_state

    if already_completed and not diag_state["completed"]:
        st.info(
            "You have already completed the one-time Baseline Diagnostic. "
            "Use Adaptive Drills to continue practicing and refining your skills."
        )
        cols = st.columns(2)
        with cols[0]:
            if st.button("View Dashboard", type="primary", key="diag_done_dash"):
                st.session_state["current_page"] = "Dashboard"
                st.rerun()
        with cols[1]:
            if st.button("Go to Adaptive Drills", key="diag_done_drills"):
                st.session_state["current_page"] = "Adaptive Drills"
                st.rerun()
        return

    if diag_state["completed"]:
        _render_summary(diag_state)
        return

    if diag_state.pop("paused", False):
        diag_state["shown_at"] = datetime.now(timezone.utc)
        diag_state["started_at_mono"] = time.monotonic()

    top_col1, top_col2 = st.columns([3, 1])
    with top_col2:
        if st.button("Pause & Go to Drills", key="diag_pause_skip", use_container_width=True):
            diag_state["paused"] = True
            st.session_state["current_page"] = "Adaptive Drills"
            st.rerun()

    if diag_state["current_question"] is None:
        _pick_next_diagnostic_question(db, user_id, diag_state)
        if diag_state["completed"]:
            _render_summary(diag_state)
            return

    question: Question | None = diag_state.get("current_question")
    if question is None:
        st.warning("No diagnostic drill questions are available right now.")
        return

    if diag_state.get("started_at_mono") is None:
        diag_state["started_at_mono"] = time.monotonic()

    answered_total = len(diag_state["rw_results"]) + len(diag_state["math_results"])
    section_label = "Reading & Writing" if question.section == "rw" else "Math"
    section_idx = (
        len(diag_state["rw_results"]) + 1
        if question.section == "rw"
        else len(diag_state["math_results"]) + 1
    )
    with top_col1:
        st.progress(
            min(1.0, answered_total / (2 * _SECTION_TARGET_ITEMS)),
            text=(
                f"Question {answered_total + 1} of {2 * _SECTION_TARGET_ITEMS} — "
                f"{section_label} ({section_idx}/{_SECTION_TARGET_ITEMS})"
            ),
        )

    nonce = diag_state["item_nonce"]
    submit_clicked = False

    def _render_diag_right_footer() -> None:
        nonlocal submit_clicked
        if st.button(
            "Submit Answer",
            type="primary",
            key=f"diag_submit_{question.id}_{nonce}",
            use_container_width=True,
        ):
            submit_clicked = True

    selected_mcq, raw_spr = render_question_workspace(
        question,
        key_prefix=f"diag_{question.id}_{nonce}",
        disabled=False,
        allow_strikethrough=True,
        hud_progress=f"Question {answered_total + 1} of {2 * _SECTION_TARGET_ITEMS}",
        hud_timer=f"Target {question.target_seconds}s",
        right_footer=_render_diag_right_footer,
    )

    if submit_clicked:
        valid, answer, is_correct, err = validate_and_grade_answer(
            question, selected_mcq, raw_spr
        )
        if not valid or answer is None:
            st.error(err or "Please provide a valid answer.")
            return

        started_mono = diag_state.get("started_at_mono")
        if isinstance(started_mono, (int, float)):
            raw_elapsed = max(1, round(time.monotonic() - started_mono))
        else:
            shown_at = diag_state.get("shown_at") or datetime.now(timezone.utc)
            raw_elapsed = max(1, round((datetime.now(timezone.utc) - shown_at).total_seconds()))
        elapsed_seconds = clamp_elapsed_seconds(raw_elapsed)
        entry = (question, answer, is_correct, elapsed_seconds)

        if question.section == "rw":
            diag_state["rw_results"].append(entry)
            diag_state["covered_rw_domains"].append(question.domain)
        else:
            diag_state["math_results"].append(entry)
            diag_state["covered_math_domains"].append(question.domain)

        diag_state["completed_ids"].add(question.id)
        if is_correct:
            diag_state["miss_streak"] = 0
            step = 2 if elapsed_seconds <= 0.75 * question.target_seconds else 1
        else:
            diag_state["miss_streak"] += 1
            step = -2 if diag_state["miss_streak"] >= 2 else -1
        diag_state["target_band"] = max(1, min(7, diag_state["target_band"] + step))

        if (
            question.section == "rw"
            and len(diag_state["rw_results"]) >= _SECTION_TARGET_ITEMS
        ):
            diag_state["target_band"] = 4
            diag_state["miss_streak"] = 0

        old_prefix = f"diag_{question.id}_{nonce}_"
        for k in [k for k in st.session_state if k.startswith(old_prefix)]:
            del st.session_state[k]
        diag_state["item_nonce"] += 1
        diag_state["current_question"] = None
        diag_state["started_at_mono"] = None
        if (
            len(diag_state["rw_results"]) >= _SECTION_TARGET_ITEMS
            and len(diag_state["math_results"]) >= _SECTION_TARGET_ITEMS
        ):
            prior_thread = diag_state.pop("_save_thread", None)
            if isinstance(prior_thread, threading.Thread) and prior_thread.is_alive():
                prior_thread.join(timeout=2.0)
            if _complete_diagnostic(db, user_id, diag_state):
                st.rerun()
        else:
            saved_payload = _serialize_diag_state(diag_state)
            if isinstance(profile, dict):
                profile["diagnostic_state_json"] = saved_payload
            if hasattr(db, "save_diagnostic_progress"):
                if st.session_state.get("_test_db") is None:
                    def _bg_save() -> None:
                        try:
                            db.save_diagnostic_progress(user_id, saved_payload)
                        except Exception:
                            pass

                    t = threading.Thread(target=_bg_save, daemon=True)
                    t.start()
                    diag_state["_save_thread"] = t
                else:
                    try:
                        db.save_diagnostic_progress(user_id, saved_payload)
                    except Exception:
                        st.warning("Progress saved locally; sync to server will retry on next answer.")
            st.rerun()
