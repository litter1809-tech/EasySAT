"""Timed 2-module MST mock exam runner, score report, and Official Bluebook tracker."""

from __future__ import annotations

from datetime import datetime, timezone
import html
from typing import Any

import streamlit as st

from easysat.db import EasySATDB
from easysat.mock_engine import (
    build_pacing_report,
    evaluate_mock_readiness,
    finalize_mock,
    is_stage_expired,
    remaining_stage_seconds,
    route_module_2,
)
from easysat.models import MockAttempt, MockExam, Question
from easysat.rating import clamp_elapsed_seconds
from easysat.spr import parse_spr
from easysat.taxonomy import DOMAINS, SUBSKILLS
from easysat.ui.drill_view import (
    render_question_workspace,
    render_three_block_explanation,
    validate_and_grade_answer,
)
from easysat.ui.styles import render_countdown_timer, render_svg, sanitize_stimulus_html

_BREAK_MINUTES = 10
_RETAKE_WARNING_LABEL = (
    "I understand retaking a seen mock inflates my score through memorization "
    "rather than measuring real improvement."
)
_BLUEBOOK_OFFICIAL_URL = "https://bluebook.app.collegeboard.org/"
_BLUEBOOK_MILESTONES: tuple[tuple[str, str], ...] = (
    ("Bluebook Practice Test 4", "Baseline check after finishing Diagnostic or 16+ foundational drills."),
    ("Bluebook Practice Test 5", "Checkpoint #2 after clearing Band 1-3 reliability gaps and 30+ targeted drills."),
    ("Bluebook Practice Test 6", "Mid-prep full-length check once priority domain weaknesses tighten."),
    ("Bluebook Practice Test 7", "Pacing endurance check targeting Hard Module 2 speed consistency."),
    ("Bluebook Practice Test 8", "Refinement benchmark 4-6 weeks before test day after targeted error review."),
    ("Bluebook Practice Test 9", "Dress rehearsal #1 within 2-3 weeks of your official SAT date."),
    ("Bluebook Practice Test 10", "Final full-length dress rehearsal 1 week before test day."),
)
_STAGE_SPEC: dict[str, tuple[str, str, str]] = {
    "rw_m1": ("Reading & Writing — Module 1", "rw", "Submit R&W Module 1"),
    "rw_m2": ("Reading & Writing — Module 2", "rw", "Submit R&W Module 2"),
    "math_m1": ("Math — Module 1", "math", "Submit Math Module 1"),
    "math_m2": ("Math — Module 2", "math", "Finish Mock Exam"),
}


def _parse_utc(value: Any) -> datetime:
    if isinstance(value, datetime):
        return (
            value.replace(tzinfo=timezone.utc)
            if value.tzinfo is None
            else value.astimezone(timezone.utc)
        )
    if isinstance(value, str):
        normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
        parsed = datetime.fromisoformat(normalized)
        return (
            parsed.replace(tzinfo=timezone.utc)
            if parsed.tzinfo is None
            else parsed.astimezone(timezone.utc)
        )
    return datetime.now(timezone.utc)


def _render_safe_stimulus(stimulus_md: str) -> None:
    if not stimulus_md.strip():
        return
    clean = sanitize_stimulus_html(stimulus_md)
    st.markdown(
        f'<div class="easysat-stimulus">\n\n{clean}\n\n</div>',
        unsafe_allow_html=True,
    )


def _module_key_for_stage(stage: str, attempt: MockAttempt) -> str:
    if stage in {"rw_m1", "math_m1"}:
        return "m1"
    if stage == "rw_m2":
        return "m2_hard" if attempt.rw_route == "hard" else "m2_easy"
    if stage == "math_m2":
        return "m2_hard" if attempt.math_route == "hard" else "m2_easy"
    raise ValueError(f"No module key for stage: {stage!r}")


def _get_mock_questions(
    db: EasySATDB, mock_exam_id: str, section: str, module_key: str
) -> list[Question]:
    # Enforce pool='mock' at the UI boundary so drill items can never enter timed mocks.
    return [
        q
        for q in db.get_mock_module_questions(mock_exam_id, section, module_key)
        if q.pool == "mock"
    ]


def _grade_saved_module(
    questions: list[Question], draft_answers: dict[str, dict]
) -> list[tuple[Question, str, bool, int]]:
    graded: list[tuple[Question, str, bool, int]] = []
    for q in questions:
        entry = draft_answers.get(q.id) or {}
        raw_ans = entry.get("answer")
        elapsed = clamp_elapsed_seconds(int(entry.get("elapsed_seconds") or 0))
        if raw_ans is None or not str(raw_ans).strip():
            graded.append((q, "", False, elapsed))
            continue
        ans_str = str(raw_ans).strip()
        if q.format == "mcq":
            valid, norm, is_ok, _ = validate_and_grade_answer(q, ans_str, "")
        else:
            valid, norm, is_ok, _ = validate_and_grade_answer(q, None, ans_str)
        graded.append((q, norm if valid and norm is not None else "", bool(valid and is_ok), elapsed))
    return graded


def _accumulate_elapsed(
    entry: dict[str, Any], ui_state: dict[str, Any], now_utc: datetime
) -> None:
    shown_at = ui_state.get("q_shown_at")
    if isinstance(shown_at, datetime):
        delta = max(0, int((now_utc - _parse_utc(shown_at)).total_seconds()))
        prev = int(entry.get("elapsed_seconds") or 0)
        entry["elapsed_seconds"] = clamp_elapsed_seconds(prev + delta)
    ui_state["q_shown_at"] = now_utc


def _flush_active_question_time(
    db: EasySATDB,
    attempt_id: str,
    draft_answers: dict[str, dict],
    q_id: str,
    ui_state: dict[str, Any],
    now_utc: datetime,
) -> dict[str, dict]:
    entry = dict(draft_answers.get(q_id) or {})
    _accumulate_elapsed(entry, ui_state, now_utc)
    draft_answers[q_id] = entry
    db.save_mock_draft(attempt_id, draft_answers)
    return draft_answers


def _advance_or_complete_stage(
    db: EasySATDB,
    exam: MockExam,
    attempt: MockAttempt,
    saved_drafts: dict[str, dict],
    now_utc: datetime,
) -> None:
    stage = attempt.current_stage
    if stage == "rw_m1":
        rw_m1_qs = _get_mock_questions(db, exam.id, "rw", "m1")
        rw_m1_res = _grade_saved_module(rw_m1_qs, saved_drafts)
        rw_route = route_module_2([(q, ok) for q, _, ok, _ in rw_m1_res])
        db.advance_mock_stage(attempt.id, "rw_m2", now=now_utc, rw_route=rw_route)
    elif stage == "rw_m2":
        db.advance_mock_stage(attempt.id, "break", now=now_utc)
    elif stage == "math_m1":
        math_m1_qs = _get_mock_questions(db, exam.id, "math", "m1")
        math_m1_res = _grade_saved_module(math_m1_qs, saved_drafts)
        math_route = route_module_2([(q, ok) for q, _, ok, _ in math_m1_res])
        db.advance_mock_stage(attempt.id, "math_m2", now=now_utc, math_route=math_route)
    elif stage == "math_m2":
        rw_m1_res = _grade_saved_module(
            _get_mock_questions(db, exam.id, "rw", "m1"), saved_drafts
        )
        rw_m2_res = _grade_saved_module(
            _get_mock_questions(
                db, exam.id, "rw", "m2_hard" if attempt.rw_route == "hard" else "m2_easy"
            ),
            saved_drafts,
        )
        math_m1_res = _grade_saved_module(
            _get_mock_questions(db, exam.id, "math", "m1"), saved_drafts
        )
        math_m2_res = _grade_saved_module(
            _get_mock_questions(
                db, exam.id, "math", "m2_hard" if attempt.math_route == "hard" else "m2_easy"
            ),
            saved_drafts,
        )
        db.complete_mock(
            attempt,
            rw_m1_res,
            rw_m2_res,
            math_m1_res,
            math_m2_res,
            now=now_utc,
        )
        st.session_state["mock_report_attempt_id"] = attempt.id

    st.session_state.pop("mock_ui_state", None)
    st.rerun()


def _sync_active_widget_inputs(
    db: EasySATDB,
    attempt: MockAttempt,
    q: Question,
    key_prefix: str,
    draft_answers: dict[str, dict],
    ui_state: dict[str, Any],
    now_utc: datetime,
    *,
    expired: bool,
) -> tuple[MockAttempt, dict[str, dict], str | None]:
    mcq_key = f"{key_prefix}_mcq"
    spr_key = f"{key_prefix}_spr"
    flag_key = f"{key_prefix}_flag"
    entry = dict(draft_answers.get(q.id) or {})
    spr_error: str | None = None
    changed = False

    if not expired:
        if q.format == "mcq" and mcq_key in st.session_state:
            widget_val = st.session_state[mcq_key]
            if widget_val != entry.get("answer"):
                entry["answer"] = widget_val
                changed = True
        elif q.format == "spr" and spr_key in st.session_state:
            raw_spr = str(st.session_state[spr_key]).strip()
            if not raw_spr:
                if entry.get("answer") is not None:
                    entry["answer"] = None
                    changed = True
            else:
                parsed = parse_spr(raw_spr)
                if parsed.valid:
                    norm = parsed.normalized or raw_spr
                    if norm != entry.get("answer"):
                        entry["answer"] = norm
                        changed = True
                else:
                    spr_error = parsed.error or "Please enter a valid SPR answer."

        if flag_key in st.session_state:
            widget_flag = bool(st.session_state[flag_key])
            if widget_flag != bool(entry.get("flagged", False)):
                entry["flagged"] = widget_flag
                changed = True

        if changed:
            _accumulate_elapsed(entry, ui_state, now_utc)
            draft_answers[q.id] = entry
            db.save_mock_draft(attempt.id, draft_answers)
            attempt = attempt.model_copy(update={"draft_answers_json": draft_answers})

    # Seed widget state from persisted draft when revisiting or resuming an item.
    if q.format == "mcq" and mcq_key not in st.session_state:
        saved_ans = entry.get("answer")
        if saved_ans in {"A", "B", "C", "D"}:
            st.session_state[mcq_key] = saved_ans
    elif q.format == "spr" and spr_key not in st.session_state:
        saved_ans = entry.get("answer")
        if saved_ans:
            st.session_state[spr_key] = str(saved_ans)
    if flag_key not in st.session_state:
        st.session_state[flag_key] = bool(entry.get("flagged", False))

    return attempt, draft_answers, spr_error


def _render_question_navigator(
    db: EasySATDB,
    attempt: MockAttempt,
    questions: list[Question],
    draft_answers: dict[str, dict],
    q_idx: int,
    ui_state: dict[str, Any],
    now_utc: datetime,
    *,
    expired: bool,
    spr_error: str | None = None,
) -> None:
    stage = attempt.current_stage
    answered_count = sum(1 for item in questions if (draft_answers.get(item.id) or {}).get("answer"))
    flagged_count = sum(1 for item in questions if (draft_answers.get(item.id) or {}).get("flagged"))
    st.caption(
        f"Question {q_idx + 1} of {len(questions)} · "
        f"Answered: {answered_count}/{len(questions)} · Flagged: {flagged_count}"
    )

    cols_per_row = min(6, max(1, len(questions)))
    for row_start in range(0, len(questions), cols_per_row):
        row_slice = questions[row_start : row_start + cols_per_row]
        cols = st.columns(len(row_slice))
        for offset, item in enumerate(row_slice):
            idx = row_start + offset
            item_entry = draft_answers.get(item.id) or {}
            is_ans = bool(item_entry.get("answer"))
            is_flag = bool(item_entry.get("flagged"))
            if is_flag and is_ans:
                status_text = "Flagged · Answered"
            elif is_flag:
                status_text = "Flagged · Unanswered"
            elif is_ans:
                status_text = "Answered"
            else:
                status_text = "Unanswered"

            with cols[offset]:
                if st.button(
                    f"Q{idx + 1}: {status_text}",
                    key=f"mock_nav_{attempt.id}_{stage}_{idx}",
                    type="primary" if idx == q_idx else "secondary",
                    disabled=expired,
                    use_container_width=True,
                ):
                    if not (spr_error and not expired):
                        _flush_active_question_time(
                            db, attempt.id, draft_answers, questions[q_idx].id, ui_state, now_utc
                        )
                        ui_state["q_idx"] = idx
                        ui_state["active_q_id"] = questions[idx].id
                        ui_state["q_shown_at"] = now_utc
                        st.rerun()


def _render_active_stage(db: EasySATDB, exam: MockExam, attempt: MockAttempt) -> None:
    now_utc = datetime.now(timezone.utc)
    stage = attempt.current_stage

    if stage == "break":
        stage_started = _parse_utc(attempt.stage_started_at or attempt.started_at)
        rem_break = remaining_stage_seconds(stage_started, _BREAK_MINUTES, now_utc)
        st.subheader(f"{exam.title} — Optional 10-Minute Break")
        render_countdown_timer(rem_break)
        st.info(
            "Take up to 10 minutes to rest before Math Module 1, or click below to continue right away."
        )
        if st.button(
            "Continue to Math Module 1",
            type="primary",
            key=f"mock_break_continue_{attempt.id}",
        ):
            db.advance_mock_stage(attempt.id, "math_m1", now=now_utc)
            st.session_state.pop("mock_ui_state", None)
            st.rerun()
        return

    stage_title, section, submit_label = _STAGE_SPEC[stage]
    module_key = _module_key_for_stage(stage, attempt)
    duration_minutes = exam.rw_module_minutes if section == "rw" else exam.math_module_minutes
    questions = _get_mock_questions(db, exam.id, section, module_key)
    if not questions:
        st.warning("No mock questions are configured for this module.")
        return

    stage_started = _parse_utc(attempt.stage_started_at or attempt.started_at)
    expired = is_stage_expired(stage_started, duration_minutes, now_utc)
    rem_seconds = remaining_stage_seconds(stage_started, duration_minutes, now_utc)

    ui_state = st.session_state.get("mock_ui_state")
    if (
        not isinstance(ui_state, dict)
        or ui_state.get("attempt_id") != attempt.id
        or ui_state.get("stage") != stage
    ):
        ui_state = {
            "attempt_id": attempt.id,
            "stage": stage,
            "q_idx": 0,
            "active_q_id": questions[0].id,
            "q_shown_at": now_utc,
        }
        st.session_state["mock_ui_state"] = ui_state

    q_idx = max(0, min(len(questions) - 1, int(ui_state.get("q_idx", 0))))
    ui_state["q_idx"] = q_idx
    q = questions[q_idx]
    if ui_state.get("active_q_id") != q.id:
        ui_state["active_q_id"] = q.id
        ui_state["q_shown_at"] = now_utc

    draft_answers = {qid: dict(val) for qid, val in (attempt.draft_answers_json or {}).items()}
    key_prefix = f"mock_{attempt.id}_{stage}_{q.id}"

    attempt, draft_answers, spr_error = _sync_active_widget_inputs(
        db,
        attempt,
        q,
        key_prefix,
        draft_answers,
        ui_state,
        now_utc,
        expired=expired,
    )

    head_col, timer_col = st.columns([2.4, 1])
    with head_col:
        st.subheader(f"{exam.title} — {stage_title}")
        if attempt.is_retake:
            st.caption("Retake (Practice Only) — scores do not update skill ratings.")
    with timer_col:
        render_countdown_timer(rem_seconds)

    if expired:
        st.error(
            "Time has expired for this module. Inputs are locked — click "
            '"Lock & Advance Module" to submit your saved answers.'
        )

    _render_question_navigator(
        db,
        attempt,
        questions,
        draft_answers,
        q_idx,
        ui_state,
        now_utc,
        expired=expired,
        spr_error=spr_error,
    )

    st.checkbox("Flag question for review", key=f"{key_prefix}_flag", disabled=expired)

    render_question_workspace(
        q,
        key_prefix=key_prefix,
        disabled=expired,
        allow_strikethrough=True,
    )
    if spr_error:
        st.error(spr_error)

    if expired:
        if st.button(
            "Lock & Advance Module",
            type="primary",
            key=f"mock_lock_advance_{attempt.id}_{stage}",
        ):
            # Submit strictly persisted draft_answers_json without accepting post-expiry edits.
            _advance_or_complete_stage(
                db, exam, attempt, attempt.draft_answers_json or {}, now_utc
            )
        return

    nav_cols = st.columns([1, 1, 1.4])
    with nav_cols[0]:
        if st.button(
            "Previous Question",
            key=f"mock_prev_{attempt.id}_{stage}",
            disabled=(q_idx == 0),
            use_container_width=True,
        ):
            if not spr_error:
                _flush_active_question_time(db, attempt.id, draft_answers, q.id, ui_state, now_utc)
                ui_state["q_idx"] = q_idx - 1
                ui_state["active_q_id"] = questions[q_idx - 1].id
                ui_state["q_shown_at"] = now_utc
                st.rerun()
    with nav_cols[1]:
        if st.button(
            "Next Question",
            key=f"mock_next_{attempt.id}_{stage}",
            disabled=(q_idx >= len(questions) - 1),
            use_container_width=True,
        ):
            if not spr_error:
                _flush_active_question_time(db, attempt.id, draft_answers, q.id, ui_state, now_utc)
                ui_state["q_idx"] = q_idx + 1
                ui_state["active_q_id"] = questions[q_idx + 1].id
                ui_state["q_shown_at"] = now_utc
                st.rerun()
    with nav_cols[2]:
        if st.button(
            submit_label,
            type="primary",
            key=f"mock_submit_{attempt.id}_{stage}",
            use_container_width=True,
        ):
            if not spr_error:
                saved = _flush_active_question_time(
                    db, attempt.id, draft_answers, q.id, ui_state, now_utc
                )
                _advance_or_complete_stage(db, exam, attempt, saved, now_utc)


def _render_score_report(
    db: EasySATDB, exam_map: dict[str, MockExam], attempt: MockAttempt
) -> None:
    exam = exam_map.get(attempt.mock_exam_id)
    exam_title = exam.title if exam else "Timed Mock Exam"
    completed_date = _parse_utc(attempt.completed_at or attempt.started_at).strftime("%Y-%m-%d")

    if st.button("Back to Timed Mocks", key=f"mock_report_back_{attempt.id}"):
        st.session_state.pop("mock_report_attempt_id", None)
        st.rerun()

    st.subheader(f"Score Report: {exam_title}")
    st.caption(f"Completed on {completed_date}")
    if attempt.is_retake:
        st.warning(
            "**Retake (Practice Only)** — This practice run does not modify your sub-skill "
            "ratings, live Estimated Score, or readiness counter."
        )

    drafts = attempt.draft_answers_json or {}
    rw_m1_res = _grade_saved_module(_get_mock_questions(db, attempt.mock_exam_id, "rw", "m1"), drafts)
    rw_m2_key = "m2_hard" if attempt.rw_route == "hard" else "m2_easy"
    rw_m2_res = _grade_saved_module(_get_mock_questions(db, attempt.mock_exam_id, "rw", rw_m2_key), drafts)
    math_m1_res = _grade_saved_module(_get_mock_questions(db, attempt.mock_exam_id, "math", "m1"), drafts)
    math_m2_key = "m2_hard" if attempt.math_route == "hard" else "m2_easy"
    math_m2_res = _grade_saved_module(_get_mock_questions(db, attempt.mock_exam_id, "math", math_m2_key), drafts)

    computed = finalize_mock(
        attempt,
        [(q, ok) for q, _, ok, _ in rw_m1_res],
        [(q, ok) for q, _, ok, _ in rw_m2_res],
        [(q, ok) for q, _, ok, _ in math_m1_res],
        [(q, ok) for q, _, ok, _ in math_m2_res],
    )
    rw_route = attempt.rw_route or computed.rw_route
    math_route = attempt.math_route or computed.math_route
    rw_score = attempt.rw_score if attempt.rw_score is not None else computed.rw_score
    math_score = attempt.math_score if attempt.math_score is not None else computed.math_score
    total_score = attempt.total_score if attempt.total_score is not None else computed.total_score

    rw_badge = "Routed to Hard Module 2" if rw_route == "hard" else "Routed to Easy Module 2"
    math_badge = "Routed to Hard Module 2" if math_route == "hard" else "Routed to Easy Module 2"

    score_cols = st.columns(3)
    score_cols[0].metric("Total Score", f"{total_score}", delta="400–1600 scale", delta_color="off")
    score_cols[1].metric("Reading & Writing", f"{rw_score}", delta=rw_badge, delta_color="off")
    score_cols[2].metric("Math", f"{math_score}", delta=math_badge, delta_color="off")
    st.markdown(f"- **Reading & Writing Module 2:** `{rw_badge}`\n- **Math Module 2:** `{math_badge}`")

    all_graded: list[tuple[str, int, Question, str, bool, int]] = []
    item_labels: dict[str, str] = {}
    for mod_label, mod_res in (
        ("R&W M1", rw_m1_res),
        ("R&W M2", rw_m2_res),
        ("Math M1", math_m1_res),
        ("Math M2", math_m2_res),
    ):
        for pos, (q, selected, ok, elapsed) in enumerate(mod_res, start=1):
            all_graded.append((mod_label, pos, q, selected, ok, elapsed))
            item_labels[q.id] = f"{mod_label} Q{pos} — {SUBSKILLS[q.sub_skill].label} ({elapsed}s)"

    pacing = build_pacing_report(
        [(q.id, elapsed, ok) for _, _, q, _, ok, elapsed in all_graded]
    )
    with st.container(border=True):
        st.subheader("Pacing Insights")
        p_cols = st.columns(3)
        p_cols[0].metric("Average Time", f"{pacing.avg_seconds:.1f}s")
        p_cols[1].metric("Time Sinks (>150s)", str(len(pacing.time_sinks)))
        p_cols[2].metric("Rushed Misses (<20s)", str(len(pacing.rushed_misses)))
        if pacing.time_sinks:
            st.markdown(
                "**Time Sinks (>150s):** "
                + ", ".join(item_labels.get(qid, qid) for qid in pacing.time_sinks)
            )
        if pacing.rushed_misses:
            st.markdown(
                "**Rushed Misses (<20s):** "
                + ", ".join(item_labels.get(qid, qid) for qid in pacing.rushed_misses)
            )

    with st.container(border=True):
        st.subheader("Priority Sub-skills to Drill Next")
        if computed.priority_subskills:
            for sub in computed.priority_subskills[:5]:
                spec = SUBSKILLS[sub]
                row_left, row_right = st.columns([2.5, 1])
                row_left.markdown(
                    f"**{spec.label}** ({'R&W' if spec.section == 'rw' else 'Math'})"
                )
                if row_right.button(
                    f"Drill {spec.label}",
                    key=f"mock_report_drill_{attempt.id}_{sub}",
                    use_container_width=True,
                ):
                    st.session_state["drill_preset_subskill"] = sub
                    st.session_state["current_page"] = "Adaptive Drills"
                    st.rerun()
        else:
            st.success("All answered items were correct! Keep building speed in Adaptive Drills.")

    st.subheader("Item-by-Item Review")
    for mod_label, pos, q, selected, ok, elapsed in all_graded:
        status_label = "Correct" if ok else ("Unanswered" if not selected else "Incorrect")
        sub_label = SUBSKILLS[q.sub_skill].label
        with st.expander(
            f"{mod_label} Q{pos} · {status_label} · {sub_label} (Band {q.band}, {elapsed}s)",
            expanded=False,
        ):
            _render_safe_stimulus(q.stimulus_md)
            if q.svg_markup:
                render_svg(q.svg_markup)
            st.markdown(q.prompt_md)
            if q.format == "mcq" and q.choices is not None:
                for choice in q.choices:
                    is_correct_choice = choice.key == q.correct_answer
                    is_selected_choice = choice.key == selected
                    if is_correct_choice and is_selected_choice:
                        tag = " *(Correct · Your choice)*"
                    elif is_correct_choice:
                        tag = " *(Correct)*"
                    elif is_selected_choice:
                        tag = " *(Your choice)*"
                    else:
                        tag = ""
                    label_text = (
                        f"**{choice.key}. {choice.text}**"
                        if is_correct_choice
                        else f"{choice.key}. {choice.text}"
                    )
                    st.markdown(f"- {label_text}{tag}")
            ans_display = selected if selected else "Unanswered"
            st.markdown(
                f"**Your answer:** `{ans_display}` · **Correct answer:** `{q.correct_answer}`"
            )
            render_three_block_explanation(q)


def _render_timed_mocks_tab(
    db: EasySATDB, user_id: str, profile: dict[str, Any]
) -> None:
    exams = db.list_mock_exams()
    exam_map = {exam.id: exam for exam in exams}
    mock_attempts = db.list_mock_attempts(user_id)

    in_progress = next((ma for ma in mock_attempts if ma.status == "in_progress"), None)
    if in_progress is not None:
        exam = exam_map.get(in_progress.mock_exam_id)
        if exam is None:
            st.warning("The exam for your active mock attempt is unavailable.")
            return
        _render_active_stage(db, exam, in_progress)
        return

    report_id = st.session_state.get("mock_report_attempt_id")
    if isinstance(report_id, str):
        report_attempt = next(
            (ma for ma in mock_attempts if ma.id == report_id and ma.status == "completed"),
            None,
        )
        if report_attempt is not None:
            _render_score_report(db, exam_map, report_attempt)
            return
        st.session_state.pop("mock_report_attempt_id", None)

    st.info(
        "**Mastery-First Study Rule:** Timed mocks measure real test-day readiness — not "
        "question memorization. Drill and master your weak skills first so every fresh mock "
        "gives you an honest score."
    )

    completed_non_retake = [
        ma for ma in mock_attempts if ma.status == "completed" and not ma.is_retake
    ]
    total_drills = db.count_drill_attempts(user_id)
    if completed_non_retake:
        last_mock_dt = max(
            _parse_utc(ma.completed_at or ma.started_at) for ma in completed_non_retake
        )
        drills_since_last_mock = db.count_drill_attempts(user_id, since=last_mock_dt)
    else:
        drills_since_last_mock = total_drills

    # shortcut: subskills_improved_50_since_last_mock=0 relies on the 30-drill threshold in v1, upgrade when mock_attempts persists per-subskill baseline Elo snapshots
    readiness = evaluate_mock_readiness(
        diagnostic_completed=bool(profile.get("diagnostic_completed", False)),
        total_drills=total_drills,
        completed_non_retake_mocks=len(completed_non_retake),
        drills_since_last_mock=drills_since_last_mock,
        subskills_improved_50_since_last_mock=0,
    )

    with st.container(border=True):
        st.subheader("Mock Exam Readiness")
        st.write(readiness.reason)
        st.caption(f"Progress: {readiness.drills_done}/{readiness.drills_needed} drills")
        can_start = readiness.ready
        if not readiness.ready:
            if st.button(
                "Drill Weak Skills First (Recommended)",
                type="primary",
                key="mock_drill_first_btn",
            ):
                st.session_state["current_page"] = "Adaptive Drills"
                st.rerun()
            can_start = st.checkbox("Take Mock Anyway", key="mock_override_gate")

    if not exams:
        st.info("No published mock exams are available yet.")
        return

    st.subheader("Available Timed Mock Exams")
    for exam in exams:
        completed_for_exam = [
            ma
            for ma in mock_attempts
            if ma.mock_exam_id == exam.id and ma.status == "completed"
        ]
        with st.container(border=True):
            st.markdown(f"### {exam.title}")
            if exam.description:
                st.write(exam.description)
            st.caption(
                f"Timing: {exam.rw_module_minutes} min per R&W module · "
                f"{exam.math_module_minutes} min per Math module"
            )

            if completed_for_exam:
                latest = completed_for_exam[0]
                done_date = _parse_utc(latest.completed_at or latest.started_at).strftime(
                    "%Y-%m-%d"
                )
                st.success(f"Completed — Score {latest.total_score} on {done_date}")

            if can_start:
                if completed_for_exam:
                    retake_confirmed = st.checkbox(
                        _RETAKE_WARNING_LABEL,
                        key=f"mock_retake_confirm_{exam.id}",
                    )
                    if st.button(
                        "Start Retake (Practice Only)",
                        key=f"mock_start_{exam.id}",
                        disabled=not retake_confirmed,
                    ):
                        if retake_confirmed:
                            db.start_or_resume_mock(
                                user_id,
                                exam.id,
                                allow_retake=True,
                                now=datetime.now(timezone.utc),
                            )
                            st.session_state.pop("mock_ui_state", None)
                            st.rerun()
                else:
                    if st.button(
                        "Start Mock",
                        type="primary",
                        key=f"mock_start_{exam.id}",
                    ):
                        db.start_or_resume_mock(
                            user_id,
                            exam.id,
                            allow_retake=False,
                            now=datetime.now(timezone.utc),
                        )
                        st.session_state.pop("mock_ui_state", None)
                        st.rerun()

    completed_all = [ma for ma in mock_attempts if ma.status == "completed"]
    if completed_all:
        st.subheader("Past Mock History")
        for ma in completed_all:
            exam_obj = exam_map.get(ma.mock_exam_id)
            title = exam_obj.title if exam_obj else "Timed Mock Exam"
            done_date = _parse_utc(ma.completed_at or ma.started_at).strftime("%Y-%m-%d")
            retake_tag = " · Retake (Practice Only)" if ma.is_retake else ""
            h_left, h_right = st.columns([3, 1])
            h_left.markdown(
                f"**{title}** — {ma.total_score} "
                f"(R&W {ma.rw_score}, Math {ma.math_score}) on {done_date}{retake_tag}"
            )
            if h_right.button("View Report", key=f"mock_view_report_{ma.id}", use_container_width=True):
                st.session_state["mock_report_attempt_id"] = ma.id
                st.rerun()


def _render_bluebook_tracker_tab(db: EasySATDB, user_id: str) -> None:
    st.subheader("Official College Board Bluebook Companion")
    st.write(
        "Take official College Board practice exams inside the official Bluebook app, "
        "then log your scores here to compare real practice tests against your EasySAT estimate."
    )
    st.link_button("Open Official Bluebook App", _BLUEBOOK_OFFICIAL_URL)

    existing_logs = db.list_bluebook_logs(user_id)
    logged_names = {log.test_name for log in existing_logs}

    with st.container(border=True):
        st.markdown("**Official Bluebook Milestones (Practice Tests 4–10)**")
        for test_name, guidance in _BLUEBOOK_MILESTONES:
            badge = "Logged" if test_name in logged_names else "Not logged"
            st.markdown(f"- **{test_name}** (`{badge}`): {guidance}")

    with st.container(border=True):
        st.markdown("**Log an Official Bluebook Score**")
        test_name = st.selectbox(
            "Official Bluebook Test",
            options=[name for name, _ in _BLUEBOOK_MILESTONES],
            key="bb_test_name",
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
        if st.button("Log Bluebook Score", type="primary", key="bb_submit"):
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
                db.add_bluebook_log(
                    user_id=user_id,
                    test_name=test_name,
                    rw_score=rw_int,
                    math_score=math_int,
                    weak_domains=list(weak_domains),
                    notes=str(notes).strip(),
                    taken_at=taken_dt,
                )
                st.success(f"Logged {test_name} ({rw_int + math_int}).")
                existing_logs = db.list_bluebook_logs(user_id)

    if existing_logs:
        st.subheader("Logged Official Bluebook Scores")
        for log in existing_logs:
            taken_str = _parse_utc(log.taken_at).strftime("%Y-%m-%d")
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


def render_mocks(db: EasySATDB, user_id: str, profile: dict) -> None:
    """Render Timed 2-Module MST Mocks and the Official Bluebook Companion Tracker."""
    st.header("Timed Mocks")
    tab_mocks, tab_bluebook = st.tabs(
        ["Timed Mocks", "Official Bluebook Companion Tracker"]
    )
    with tab_mocks:
        _render_timed_mocks_tab(db, user_id, profile)
    with tab_bluebook:
        _render_bluebook_tracker_tab(db, user_id)
