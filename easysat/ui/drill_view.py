"""Targeted adaptive drill view, Bluebook layout, 3-block explanations, and micro-lessons."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
import html
import re

import streamlit as st

from easysat.db import EasySATDB
from easysat.models import MicroLesson, Question, SkillState
from easysat.rating import clamp_elapsed_seconds, estimate_scores
from easysat.selector import select_next_drill
from easysat.spr import is_spr_correct, parse_spr
from easysat.taxonomy import DOMAINS, SUBSKILLS, band_to_difficulty, format_label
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


@st.cache_resource(ttl=300, show_spinner=False)
def _fetch_drill_questions_cached(_db: EasySATDB) -> list[Question]:
    return _db.list_drill_questions()


def get_cached_drill_questions(db: EasySATDB) -> list[Question]:
    """Return active drill questions, using a 5-minute shared cache in production."""
    if st.session_state.get("_test_db") is not None:
        return db.list_drill_questions()
    questions = _fetch_drill_questions_cached(db)
    if not questions:
        _fetch_drill_questions_cached.clear()
    return questions


@st.cache_resource(ttl=300, show_spinner=False)
def _fetch_micro_lesson_cached(_db: EasySATDB, sub_skill: str) -> MicroLesson | None:
    return _db.get_micro_lesson(sub_skill)


def get_cached_micro_lesson(db: EasySATDB, sub_skill: str) -> MicroLesson | None:
    if st.session_state.get("_test_db") is not None:
        return db.get_micro_lesson(sub_skill)
    return _fetch_micro_lesson_cached(db, sub_skill)


def _handle_mcq_choice_click(mcq_key: str, choice_key: str) -> None:
    current = st.session_state.get(mcq_key)
    st.session_state[mcq_key] = None if current == choice_key else choice_key


def _handle_mcq_crossout_click(struck_key: str, choice_key: str) -> None:
    struck = set(st.session_state.get(struck_key, set()))
    if choice_key in struck:
        struck.remove(choice_key)
    else:
        struck.add(choice_key)
    st.session_state[struck_key] = struck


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

    selected: str | None = st.session_state.get(mcq_key)
    struck: set[str] = st.session_state.get(struck_key, set())

    for choice in choices:
        choice_text = escape_currency_dollars(choice.text, html_entity=False)
        if "\\" in choice_text and "$" not in choice_text and not choice_text.startswith("\\$"):
            choice_text = f"${choice_text}$"
        is_struck = choice.key in struck
        label = (
            f"~~**{choice.key}.** {choice_text}~~"
            if is_struck
            else f"**{choice.key}.** {choice_text}"
        )
        row_key = (
            f"choice_row_{choice.key}_struck"
            if is_struck
            else f"choice_row_{choice.key}"
        )
        with st.container(key=row_key):
            if allow_strikethrough:
                col_choice, col_crossout = st.columns(
                    [0.9, 0.1],
                    vertical_alignment="center",
                    gap="small",
                )
                with col_choice:
                    st.button(
                        label,
                        key=f"{key_prefix}_choice_{choice.key}",
                        type="primary" if selected == choice.key else "secondary",
                        use_container_width=True,
                        disabled=disabled,
                        on_click=_handle_mcq_choice_click,
                        args=(mcq_key, choice.key),
                    )
                with col_crossout:
                    st.button(
                        "⊘",
                        key=f"{key_prefix}_crossout_{choice.key}",
                        type="secondary",
                        use_container_width=True,
                        disabled=disabled,
                        help="Undo elimination" if is_struck else "Eliminate choice",
                        on_click=_handle_mcq_crossout_click,
                        args=(struck_key, choice.key),
                    )
            else:
                st.button(
                    label,
                    key=f"{key_prefix}_choice_{choice.key}",
                    type="primary" if selected == choice.key else "secondary",
                    use_container_width=True,
                    disabled=disabled,
                    on_click=_handle_mcq_choice_click,
                    args=(mcq_key, choice.key),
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
    hud_progress: str | None = None,
    hud_timer: str | None = None,
    hud_badge: str | None = None,
    right_footer: Callable[[], None] | None = None,
) -> tuple[str | None, str]:
    """Render Bluebook-style split-pane layout without exposing domain, sub-skill, or band."""
    section_label = "Reading & Writing" if question.section == "rw" else "Math"
    left_badges = [f'<span class="easysat-badge">{html.escape(section_label)}</span>']
    if hud_progress:
        left_badges.append(f'<span class="easysat-badge">{html.escape(hud_progress)}</span>')
    right_badges: list[str] = []
    if hud_timer:
        right_badges.append(f'<span class="easysat-badge">{html.escape(hud_timer)}</span>')
    if hud_badge:
        right_badges.append(
            f'<span class="easysat-badge easysat-badge-accent">{html.escape(hud_badge)}</span>'
        )
    st.markdown(
        f'<div class="easysat-hud">'
        f'<div class="easysat-hud-group">{"".join(left_badges)}</div>'
        f'<div class="easysat-hud-group">{"".join(right_badges)}</div>'
        f'</div>',
        unsafe_allow_html=True,
    )

    if question.section == "math":
        col_desmos, col_ref = st.columns(2)
        with col_desmos:
            render_desmos_drawer(key_prefix=f"{key_prefix}_")
        with col_ref:
            render_math_reference_sheet()

    has_left_stimulus = bool(question.stimulus_md.strip() or question.svg_markup)
    col_left, col_right = st.columns([1.1, 1], gap="large")
    with col_left:
        with st.container(key=f"question_left_card_{key_prefix}", border=True):
            if has_left_stimulus:
                if question.stimulus_md.strip():
                    render_stimulus(question.stimulus_md)
                if question.svg_markup:
                    render_svg(question.svg_markup)
            else:
                st.markdown(escape_currency_dollars(question.prompt_md))

    with col_right:
        if has_left_stimulus:
            st.markdown(escape_currency_dollars(question.prompt_md))
        else:
            st.markdown("**Your Answer**")
        selection = _render_answer_input(
            question,
            key_prefix=key_prefix,
            disabled=disabled,
            allow_strikethrough=allow_strikethrough,
        )
        if right_footer is not None:
            right_footer()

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


def _concise_takeaway(core: str, steps: str) -> str:
    clean_core = (core or "").strip()
    clean_steps = (steps or "").strip()
    if not clean_core:
        return ""
    if len(clean_core) > 220 or (
        clean_steps and clean_steps.lower().startswith(clean_core[:40].lower())
    ):
        return re.split(r"(?<=[.!?])\s+", clean_core, maxsplit=1)[0]
    return clean_core


def render_three_block_explanation(question: Question) -> None:
    """Render the 3 plain-English explanation blocks for a submitted question."""
    st.markdown("### Core Takeaway")
    st.markdown(escape_currency_dollars(_concise_takeaway(question.explanation_core, question.explanation_steps)))

    st.markdown("### Clean Solution")
    st.markdown(escape_currency_dollars(question.explanation_steps))
    if question.desmos_tip:
        st.info(f"**Desmos Shortcut:** {escape_currency_dollars(question.desmos_tip)}")

    if question.format == "mcq" and question.choices is not None:
        st.markdown("### Why Wrong Choices Fail")
        for choice in question.choices:
            if choice.key == question.correct_answer:
                continue
            trap_label = html.escape(format_label(choice.trap_type or "distractor"))
            why = escape_currency_dollars(choice.why_wrong or "Incorrect option.")
            st.markdown(
                f'- **Choice {choice.key}** <span class="easysat-trap-pill">{trap_label}</span> {why}',
                unsafe_allow_html=True,
            )


def _render_explanation_left(question: Question) -> None:
    st.markdown("### Core Takeaway")
    st.markdown(escape_currency_dollars(_concise_takeaway(question.explanation_core, question.explanation_steps)))

    st.markdown("### Clean Solution")
    st.markdown(escape_currency_dollars(question.explanation_steps))
    if question.desmos_tip:
        st.info(f"**Desmos Shortcut:** {escape_currency_dollars(question.desmos_tip)}")


def _render_wrong_choices_block(question: Question) -> None:
    if question.format == "mcq" and question.choices is not None:
        st.markdown("### Why Wrong Choices Fail")
        for choice in question.choices:
            if choice.key == question.correct_answer:
                continue
            trap_label = html.escape(format_label(choice.trap_type or "distractor"))
            why = escape_currency_dollars(choice.why_wrong or "Incorrect option.")
            st.markdown(
                f'- **Choice {choice.key}** <span class="easysat-trap-pill">{trap_label}</span> {why}',
                unsafe_allow_html=True,
            )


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
        "review_item_id": None,
        "shown_at": None,
        "submitted": False,
        "attempt_id": None,
        "selected_answer": None,
        "is_correct": False,
        "elapsed_seconds": 0,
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
    drill_state["review_item_id"] = None
    drill_state["shown_at"] = None
    drill_state["submitted"] = False
    drill_state["attempt_id"] = None
    drill_state["selected_answer"] = None
    drill_state["is_correct"] = False
    drill_state["elapsed_seconds"] = 0
    drill_state["micro_lesson"] = None
    drill_state["error_reason_saved"] = None
    drill_state["flag_saved"] = False


def _ensure_drill_cache(db: EasySATDB, user_id: str, drill_state: dict) -> dict:
    use_cache = st.session_state.get("_test_db") is None
    data_version = st.session_state.get("_data_version", 0)
    cache = drill_state.get("db_cache")
    if use_cache and isinstance(cache, dict) and cache.get("data_version") == data_version:
        return cache
    rw_count, math_count = db.get_attempt_counts(user_id)
    cache = {
        "data_version": data_version,
        "skills": db.get_skill_states(user_id),
        "review_queue": db.get_review_queue(user_id, due_only=True) if use_cache else db.get_review_queue(user_id),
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
                    try:
                        db.flag_question(user_id, question.id, flag_reason.strip())
                        drill_state["flag_saved"] = True
                    except Exception as exc:
                        st.error(f"Could not submit flag: {exc}")
        if drill_state.get("flag_saved"):
            st.success("Question flagged for review. Thank you!")


def _render_post_submit_actions(question: Question, drill_state: dict) -> None:
    is_correct = bool(drill_state["is_correct"])
    if is_correct:
        st.success(f"Correct! Your answer: **{drill_state['selected_answer']}**")
    else:
        st.error(
            f"Incorrect — you answered **{drill_state['selected_answer']}**. "
            f"Correct answer: **{question.correct_answer}**."
        )

    nonce = drill_state["item_nonce"]
    if st.button("Next Question", type="primary", key=f"drill_next_{nonce}", use_container_width=True):
        drill_state["session_index"] += 1
        _reset_active_item(drill_state)
        st.rerun()


def _render_post_submit(
    db: EasySATDB,
    user_id: str,
    question: Question,
    drill_state: dict,
) -> None:
    with st.expander("Explanation & Strategy", expanded=True):
        meta_cols = st.columns(4)
        with meta_cols[0]:
            st.caption("Domain")
            st.markdown(f"**{format_label(question.domain)}**")
        with meta_cols[1]:
            st.caption("Sub-skill")
            st.markdown(f"**{format_label(question.sub_skill)}**")
        difficulty_10 = round(band_to_difficulty(question.band))
        meta_cols[2].metric("Difficulty", f"{difficulty_10}/10")
        elapsed = int(drill_state["elapsed_seconds"])
        target = int(question.target_seconds)
        with meta_cols[3]:
            st.metric("Time", f"{elapsed}s")
            time_note = (
                f"✓ Under {target}s target" if elapsed <= target else f"Over {target}s target"
            )
            st.markdown(
                f'<p class="easysat-time-note">{time_note}</p>',
                unsafe_allow_html=True,
            )

        is_correct = bool(drill_state["is_correct"])
        show_wrong_choices = (
            not is_correct and question.format == "mcq" and bool(question.choices)
        )
        if show_wrong_choices:
            exp_left, exp_right = st.columns([1, 1], gap="large")
            with exp_left:
                _render_explanation_left(question)
            with exp_right:
                _render_wrong_choices_block(question)
                _render_post_submit_feedback(db, user_id, question, drill_state)
        else:
            _render_explanation_left(question)
            _render_post_submit_feedback(db, user_id, question, drill_state)


def render_drill(db: EasySATDB, user_id: str, profile: dict) -> None:
    """Render Targeted Adaptive Drills with Bluebook layout and post-submit coaching."""
    if st.button("← Dashboard", key="back_to_dashboard"):
        st.session_state["current_page"] = "Dashboard"
        st.rerun()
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
            format_func=format_label,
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
    hud_progress = f"Question #{drill_state['session_index'] + 1}"
    hud_timer = (
        f"{drill_state['elapsed_seconds']}s / {question.target_seconds}s target"
        if submitted
        else f"Target {question.target_seconds}s"
    )
    hud_badge = (
        f"{format_label(question.domain)} · {round(band_to_difficulty(question.band))}/10"
        if submitted
        else None
    )
    submit_clicked = False

    def _render_drill_right_footer() -> None:
        nonlocal submit_clicked
        if not submitted:
            if st.button(
                "Submit Answer",
                type="primary",
                key=f"drill_submit_{question.id}_{nonce}",
                use_container_width=True,
            ):
                submit_clicked = True
        else:
            _render_post_submit_actions(question, drill_state)

    selected_mcq, raw_spr = render_question_workspace(
        question,
        key_prefix=f"drill_{question.id}_{nonce}",
        disabled=submitted,
        allow_strikethrough=True,
        hud_progress=hud_progress,
        hud_timer=hud_timer,
        hud_badge=hud_badge,
        right_footer=_render_drill_right_footer,
    )

    if submitted:
        _render_post_submit(db, user_id, question, drill_state)
        return

    if not submitted:
        if submit_clicked:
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
                    record_kwargs["drill_count_after"] = cache["drill_count"] + 1
            try:
                attempt_id, updated_state = db.record_drill_attempt(**record_kwargs)
            except Exception as exc:
                st.error(f"Could not save your answer: {exc}")
                return
            if isinstance(cache, dict):
                if cache.get("drill_count") is not None:
                    cache["drill_count"] += 1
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
                    use_cache = st.session_state.get("_test_db") is None
                    cache["review_queue"] = (
                        db.get_review_queue(user_id, due_only=True)
                        if use_cache
                        else db.get_review_queue(user_id)
                    )
            st.session_state["_data_version"] = st.session_state.get("_data_version", 0) + 1
            if isinstance(cache, dict):
                cache["data_version"] = st.session_state["_data_version"]
            micro_lesson: MicroLesson | None = None
            if not is_correct and isinstance(updated_state, SkillState):
                if updated_state.recent_misses_streak >= 2:
                    micro_lesson = get_cached_micro_lesson(db, question.sub_skill)

            drill_state["submitted"] = True
            drill_state["attempt_id"] = attempt_id
            drill_state["selected_answer"] = answer
            drill_state["is_correct"] = is_correct
            drill_state["elapsed_seconds"] = elapsed_seconds
            drill_state["micro_lesson"] = micro_lesson
            drill_state["error_reason_saved"] = None
            drill_state["flag_saved"] = False
            st.rerun()
        return
