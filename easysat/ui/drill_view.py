"""Targeted adaptive drill view, Bluebook layout, 3-block explanations, and micro-lessons."""

from __future__ import annotations

from datetime import datetime, timezone

import streamlit as st

from easysat.db import EasySATDB
from easysat.models import MicroLesson, Question, SkillState
from easysat.rating import clamp_elapsed_seconds, estimate_scores
from easysat.selector import select_next_drill
from easysat.spr import is_spr_correct, parse_spr
from easysat.taxonomy import DOMAINS, ERROR_REASONS, SUBSKILLS
from easysat.ui.styles import (
    escape_currency_dollars,
    render_desmos_drawer,
    render_math_reference_sheet,
    render_stimulus,
    render_svg,
)

_FOCUS_OPTIONS: tuple[str, ...] = (
    "Smart Mix (Recommended)",
    "Reading & Writing",
    "Math",
    "Specific Sub-skill",
)

_ERROR_REASON_LABELS: dict[str, str] = {
    "misread": "Misread prompt",
    "trap_choice": "Fell for trap choice",
    "time_pressure": "Time pressure",
    "concept_gap": "Concept gap",
    "missed_desmos": "Missed Desmos shortcut",
}


@st.cache_resource(ttl=300, show_spinner=False)
def _fetch_drill_questions_cached(_db: EasySATDB) -> list[Question]:
    return _db.list_drill_questions()


def get_cached_drill_questions(db: EasySATDB) -> list[Question]:
    """Return active drill questions, using a 5-minute shared cache in production."""
    if st.session_state.get("_test_db") is not None:
        return db.list_drill_questions()
    return _fetch_drill_questions_cached(db)


def _handle_mcq_choice_click(
    mcq_key: str,
    struck_key: str,
    crossout_key: str,
    choice_key: str,
) -> None:
    if st.session_state.get(crossout_key, False):
        struck = set(st.session_state.get(struck_key, set()))
        if choice_key in struck:
            struck.remove(choice_key)
        else:
            struck.add(choice_key)
        st.session_state[struck_key] = struck
    else:
        current = st.session_state.get(mcq_key)
        st.session_state[mcq_key] = None if current == choice_key else choice_key


@st.fragment
def _render_mcq_fragment(
    choices: list,
    *,
    key_prefix: str,
    disabled: bool,
    allow_strikethrough: bool,
) -> None:
    mcq_key = f"{key_prefix}_mcq"
    struck_key = f"{key_prefix}_struck"
    crossout_key = f"{key_prefix}_crossout_mode"

    if allow_strikethrough:
        st.checkbox(
            "Crossout mode",
            key=crossout_key,
            disabled=disabled,
        )

    selected: str | None = st.session_state.get(mcq_key)
    struck: set[str] = st.session_state.get(struck_key, set())

    for choice in choices:
        choice_text = escape_currency_dollars(choice.text, html_entity=False)
        if "\\" in choice_text and "$" not in choice_text and not choice_text.startswith("\\$"):
            choice_text = f"${choice_text}$"
        label = (
            f"~~{choice.key}. {choice_text}~~"
            if choice.key in struck
            else f"{choice.key}. {choice_text}"
        )
        st.button(
            label,
            key=f"{key_prefix}_choice_{choice.key}",
            type="primary" if selected == choice.key else "secondary",
            use_container_width=True,
            disabled=disabled,
            on_click=_handle_mcq_choice_click,
            args=(mcq_key, struck_key, crossout_key, choice.key),
        )


@st.fragment
def _render_spr_fragment(*, key_prefix: str, disabled: bool) -> None:
    st.text_input(
        "Student-Produced Response (max 5 chars, or 6 with leading '-')",
        key=f"{key_prefix}_spr",
        disabled=disabled,
    )


def _render_answer_input(
    question: Question,
    *,
    key_prefix: str,
    disabled: bool,
    allow_strikethrough: bool,
) -> tuple[str | None, str]:
    if question.format == "mcq" and question.choices is not None:
        _render_mcq_fragment(
            question.choices,
            key_prefix=key_prefix,
            disabled=disabled,
            allow_strikethrough=allow_strikethrough,
        )
        return st.session_state.get(f"{key_prefix}_mcq"), ""

    _render_spr_fragment(key_prefix=key_prefix, disabled=disabled)
    return None, str(st.session_state.get(f"{key_prefix}_spr") or "")


def render_question_workspace(
    question: Question,
    *,
    key_prefix: str,
    disabled: bool = False,
    allow_strikethrough: bool = True,
) -> tuple[str | None, str]:
    """Render Bluebook-style question layout without exposing domain, sub-skill, or band."""
    if question.section == "rw" and question.stimulus_md.strip():
        col_left, col_right = st.columns([1.15, 1.0], gap="large")
        with col_left:
            render_stimulus(question.stimulus_md)
        with col_right:
            if question.svg_markup:
                render_svg(question.svg_markup)
            st.markdown(escape_currency_dollars(question.prompt_md))
            return _render_answer_input(
                question,
                key_prefix=key_prefix,
                disabled=disabled,
                allow_strikethrough=allow_strikethrough,
            )

    if question.stimulus_md.strip():
        render_stimulus(question.stimulus_md)
    if question.svg_markup:
        render_svg(question.svg_markup)
    st.markdown(escape_currency_dollars(question.prompt_md))
    selection = _render_answer_input(
        question,
        key_prefix=key_prefix,
        disabled=disabled,
        allow_strikethrough=allow_strikethrough,
    )
    if question.section == "math":
        col_desmos, col_ref = st.columns(2)
        with col_desmos:
            render_desmos_drawer(key_prefix=f"{key_prefix}_")
        with col_ref:
            render_math_reference_sheet()
    return selection


def validate_and_grade_answer(
    question: Question,
    selected_mcq: str | None,
    raw_spr: str,
) -> tuple[bool, str | None, bool, str | None]:
    """Validate user input without side effects; return (valid, answer, is_correct, error)."""
    if question.format == "mcq":
        if selected_mcq is None:
            return False, None, False, "Please select an answer choice before submitting."
        return True, selected_mcq, selected_mcq == question.correct_answer, None

    parsed = parse_spr(raw_spr)
    if not parsed.valid:
        return False, None, False, parsed.error or "Please enter a valid SPR answer."

    normalized = parsed.normalized or raw_spr.strip()
    accepted = question.accepted_spr_answers or [question.correct_answer]
    return True, normalized, is_spr_correct(normalized, accepted), None


def render_three_block_explanation(question: Question) -> None:
    """Render the 3 plain-English explanation blocks for a submitted question."""
    st.markdown("### Core Takeaway")
    st.markdown(escape_currency_dollars(question.explanation_core))

    st.markdown("### Clean Solution")
    st.markdown(escape_currency_dollars(question.explanation_steps))
    if question.desmos_tip:
        st.info(f"**Desmos Shortcut:** {escape_currency_dollars(question.desmos_tip)}")

    if question.format == "mcq" and question.choices is not None:
        st.markdown("### Why Wrong Choices Fail")
        for choice in question.choices:
            if choice.key == question.correct_answer:
                continue
            trap = choice.trap_type or "distractor"
            why = escape_currency_dollars(choice.why_wrong or "Incorrect option.")
            st.markdown(f"- **Choice {choice.key}** (`{trap}`): {why}")


def _render_micro_lesson_card(lesson: MicroLesson) -> None:
    with st.container(border=True):
        st.subheader(f"Quick Concept Card: {lesson.title}")
        st.markdown(f"**30-Second Rule:** {lesson.rule_summary_md}")
        st.markdown(f"**Worked Example:**\n\n{lesson.worked_example_md}")
        st.warning(f"**Common Trap:** {lesson.common_trap_md}")


def _new_drill_state(user_id: str) -> dict:
    return {
        "user_id": user_id,
        "session_index": 0,
        "item_nonce": 0,
        "active_filter": ("Smart Mix (Recommended)", None),
        "current_question": None,
        "exhausted_pool": False,
        "selection_reason": "",
        "review_item_id": None,
        "shown_at": None,
        "submitted": False,
        "attempt_id": None,
        "selected_answer": None,
        "is_correct": False,
        "elapsed_seconds": 0,
        "updated_skill_state": None,
        "micro_lesson": None,
        "error_reason_saved": None,
        "flag_saved": False,
    }


def _reset_active_item(drill_state: dict) -> None:
    prev_q = drill_state.get("current_question")
    prev_nonce = drill_state.get("item_nonce")
    if prev_q is not None and prev_nonce is not None:
        old_prefix = f"drill_{prev_q.id}_{prev_nonce}_"
        for k in [k for k in st.session_state if k.startswith(old_prefix)]:
            del st.session_state[k]
    drill_state["item_nonce"] += 1
    drill_state["current_question"] = None
    drill_state["exhausted_pool"] = False
    drill_state["selection_reason"] = ""
    drill_state["review_item_id"] = None
    drill_state["shown_at"] = None
    drill_state["submitted"] = False
    drill_state["attempt_id"] = None
    drill_state["selected_answer"] = None
    drill_state["is_correct"] = False
    drill_state["elapsed_seconds"] = 0
    drill_state["updated_skill_state"] = None
    drill_state["micro_lesson"] = None
    drill_state["error_reason_saved"] = None
    drill_state["flag_saved"] = False


def _ensure_drill_cache(db: EasySATDB, user_id: str, drill_state: dict) -> dict:
    use_cache = st.session_state.get("_test_db") is None
    cache = drill_state.get("db_cache")
    if use_cache and isinstance(cache, dict):
        return cache
    rw_count, math_count = db.get_attempt_counts(user_id)
    cache = {
        "skills": db.get_skill_states(user_id),
        "review_queue": db.get_review_queue(user_id),
        "recent_attempts": db.get_recent_attempt_timestamps(user_id, days=14),
        "recent_b13": db.get_recent_band13_outcomes(user_id),
        "rw_count": rw_count,
        "math_count": math_count,
        "drill_count": db.count_drill_attempts(user_id) if use_cache else None,
    }
    if use_cache:
        drill_state["db_cache"] = cache
    return cache


def _pick_question(
    db: EasySATDB,
    user_id: str,
    profile: dict,
    drill_state: dict,
    section_filter: str | None,
    subskill_filter: str | None,
) -> None:
    questions = get_cached_drill_questions(db)
    cache = _ensure_drill_cache(db, user_id, drill_state)
    skills = cache["skills"]
    review_queue = cache["review_queue"]
    recent_attempts = cache["recent_attempts"]
    recent_b13 = cache["recent_b13"]
    rw_count, math_count = cache["rw_count"], cache["math_count"]
    estimate = estimate_scores(skills, recent_b13, rw_count, math_count)

    capped_sections: set[str] = set()
    if estimate.rw_capped:
        capped_sections.add("rw")
    if estimate.math_capped:
        capped_sections.add("math")

    target_score = int(profile.get("target_score", 1500) or 1500)
    selection = select_next_drill(
        questions=questions,
        skills=skills,
        review_queue=review_queue,
        recent_attempts=recent_attempts,
        target_score=target_score,
        session_index=drill_state["session_index"],
        now=datetime.now(timezone.utc),
        section_filter=section_filter,
        subskill_filter=subskill_filter,
        band13_capped_sections=capped_sections or None,
    )
    drill_state["current_question"] = selection.question
    drill_state["exhausted_pool"] = selection.exhausted_pool
    drill_state["selection_reason"] = selection.reason
    drill_state["review_item_id"] = selection.review_item_id
    drill_state["shown_at"] = datetime.now(timezone.utc)


@st.fragment
def _render_post_submit_feedback(
    db: EasySATDB,
    user_id: str,
    question: Question,
    drill_state: dict,
) -> None:
    is_correct = bool(drill_state["is_correct"])
    attempt_id = drill_state.get("attempt_id")
    if not is_correct and attempt_id:
        st.markdown("**Why I missed this** *(optional)*")
        saved_reason = drill_state.get("error_reason_saved")
        reason_cols = st.columns(len(ERROR_REASONS))
        def _save_error_reason(selected_reason: str) -> None:
            db.update_attempt_error_reason(attempt_id, user_id, selected_reason)
            drill_state["error_reason_saved"] = selected_reason

        for idx, reason in enumerate(ERROR_REASONS):
            label = _ERROR_REASON_LABELS[reason]
            btn_type = "primary" if saved_reason == reason else "secondary"
            with reason_cols[idx]:
                st.button(
                    label,
                    key=f"drill_err_{reason}_{attempt_id}",
                    type=btn_type,
                    use_container_width=True,
                    on_click=_save_error_reason,
                    args=(reason,),
                )
        if saved_reason:
            st.caption(f"Recorded miss reason: {_ERROR_REASON_LABELS[saved_reason]}")

    lesson: MicroLesson | None = drill_state.get("micro_lesson")
    if lesson is not None:
        _render_micro_lesson_card(lesson)

    nonce = drill_state["item_nonce"]
    with st.expander("Flag confusing question", expanded=False):
        with st.form(f"drill_flag_form_{question.id}_{nonce}", border=False):
            flag_reason = st.text_input(
                "What seemed confusing or off about this question?",
                key=f"drill_flag_reason_{question.id}_{nonce}",
            )
            if st.form_submit_button("Submit Flag", key=f"drill_flag_btn_{question.id}_{nonce}"):
                if not flag_reason.strip():
                    st.warning("Please enter a short reason before submitting a flag.")
                else:
                    db.flag_question(user_id, question.id, flag_reason.strip())
                    drill_state["flag_saved"] = True
        if drill_state.get("flag_saved"):
            st.success("Question flagged for review. Thank you!")


def _render_post_submit(
    db: EasySATDB,
    user_id: str,
    question: Question,
    drill_state: dict,
) -> None:
    is_correct = bool(drill_state["is_correct"])
    if is_correct:
        st.success(f"Correct! Your answer: `{drill_state['selected_answer']}`")
    else:
        st.error(
            f"Incorrect — you answered `{drill_state['selected_answer']}`. "
            f"Correct answer: `{question.correct_answer}`."
        )

    meta_cols = st.columns(4)
    with meta_cols[0]:
        st.caption("Domain")
        st.markdown(f"**{DOMAINS[question.domain].label}**")
    with meta_cols[1]:
        st.caption("Sub-skill")
        st.markdown(f"**{SUBSKILLS[question.sub_skill].label}**")
    difficulty_10 = round(1 + (question.band - 1) * 1.5)
    meta_cols[2].metric("Difficulty", f"{difficulty_10}/10")
    meta_cols[3].metric(
        "Time",
        f"{drill_state['elapsed_seconds']}s",
        delta=f"Target {question.target_seconds}s",
        delta_color="off",
    )

    render_three_block_explanation(question)
    _render_post_submit_feedback(db, user_id, question, drill_state)

    nonce = drill_state["item_nonce"]
    if st.button("Next Question", type="primary", key=f"drill_next_{nonce}"):
        drill_state["session_index"] += 1
        _reset_active_item(drill_state)
        st.rerun()


def render_drill(db: EasySATDB, user_id: str, profile: dict) -> None:
    """Render Targeted Adaptive Drills with Bluebook layout and post-submit coaching."""
    st.header("Adaptive Drills")

    drill_state = st.session_state.get("drill_state")
    if not isinstance(drill_state, dict) or drill_state.get("user_id") != user_id:
        drill_state = _new_drill_state(user_id)
        st.session_state["drill_state"] = drill_state

    preset_subskill = st.session_state.pop("drill_preset_subskill", None)
    if isinstance(preset_subskill, str) and preset_subskill in SUBSKILLS:
        st.session_state["drill_focus_filter"] = "Specific Sub-skill"
        st.session_state["drill_subskill_filter"] = preset_subskill
        _reset_active_item(drill_state)

    filter_col1, filter_col2 = st.columns(2)
    with filter_col1:
        focus = st.selectbox(
            "Practice Focus",
            list(_FOCUS_OPTIONS),
            key="drill_focus_filter",
        )

    section_filter: str | None = None
    subskill_filter: str | None = None
    if focus == "Reading & Writing":
        section_filter = "rw"
    elif focus == "Math":
        section_filter = "math"
    elif focus == "Specific Sub-skill":
        with filter_col2:
            subskill_filter = st.selectbox(
                "Sub-skill",
                list(SUBSKILLS.keys()),
                format_func=lambda s: (
                    f"{SUBSKILLS[s].label} ({'R&W' if SUBSKILLS[s].section == 'rw' else 'Math'})"
                ),
                key="drill_subskill_filter",
            )

    current_filter = (focus, subskill_filter)
    if current_filter != drill_state["active_filter"]:
        drill_state["active_filter"] = current_filter
        _reset_active_item(drill_state)

    if drill_state["current_question"] is None:
        _pick_question(db, user_id, profile, drill_state, section_filter, subskill_filter)

    question: Question | None = drill_state.get("current_question")
    if question is None:
        st.info("No active drill questions match the selected filter right now.")
        return

    if drill_state.get("exhausted_pool"):
        st.info(
            "You have practiced every active question in this pool within the last 14 days — "
            "surfacing your least recently seen item for review."
        )

    nonce = drill_state["item_nonce"]
    submitted = bool(drill_state["submitted"])
    selected_mcq, raw_spr = render_question_workspace(
        question,
        key_prefix=f"drill_{question.id}_{nonce}",
        disabled=submitted,
        allow_strikethrough=True,
    )

    if not submitted:
        if st.button("Submit Answer", type="primary", key=f"drill_submit_{question.id}_{nonce}"):
            valid, answer, is_correct, err = validate_and_grade_answer(
                question, selected_mcq, raw_spr
            )
            if not valid or answer is None:
                st.error(err or "Please provide a valid answer.")
                return

            now_dt = datetime.now(timezone.utc)
            shown_at = drill_state.get("shown_at") or now_dt
            elapsed_seconds = clamp_elapsed_seconds(
                (now_dt - shown_at).total_seconds()
            )
            cache = drill_state.get("db_cache")
            record_kwargs: dict = {
                "user_id": user_id,
                "question": question,
                "selected_answer": answer,
                "is_correct": is_correct,
                "elapsed_seconds": elapsed_seconds,
                "review_item_id": drill_state.get("review_item_id"),
            }
            if isinstance(cache, dict):
                record_kwargs["current_state"] = cache["skills"].get(question.sub_skill)
                if cache.get("drill_count") is not None:
                    cache["drill_count"] += 1
                    record_kwargs["drill_count_after"] = cache["drill_count"]
            attempt_id, updated_state = db.record_drill_attempt(**record_kwargs)
            if isinstance(cache, dict):
                if isinstance(updated_state, SkillState):
                    cache["skills"][question.sub_skill] = updated_state
                cache["recent_attempts"][question.id] = now_dt
                if question.section == "rw":
                    cache["rw_count"] += 1
                else:
                    cache["math_count"] += 1
                if question.band <= 3:
                    sec_list = cache["recent_b13"].setdefault(question.section, [])
                    sec_list.insert(0, bool(is_correct))
                    del sec_list[15:]
                if not is_correct or drill_state.get("review_item_id"):
                    cache["review_queue"] = db.get_review_queue(user_id)
            st.session_state["_data_version"] = st.session_state.get("_data_version", 0) + 1
            micro_lesson: MicroLesson | None = None
            if not is_correct and isinstance(updated_state, SkillState):
                if updated_state.recent_misses_streak >= 2:
                    micro_lesson = db.get_micro_lesson(question.sub_skill)

            drill_state["submitted"] = True
            drill_state["attempt_id"] = attempt_id
            drill_state["selected_answer"] = answer
            drill_state["is_correct"] = is_correct
            drill_state["elapsed_seconds"] = elapsed_seconds
            drill_state["updated_skill_state"] = updated_state
            drill_state["micro_lesson"] = micro_lesson
            drill_state["error_reason_saved"] = None
            drill_state["flag_saved"] = False
            st.rerun()
        return

    _render_post_submit(db, user_id, question, drill_state)
