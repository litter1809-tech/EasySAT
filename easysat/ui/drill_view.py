"""Targeted adaptive drill view, Bluebook layout, 3-block explanations, and micro-lessons."""

from __future__ import annotations

from collections.abc import Callable
import concurrent.futures
from datetime import datetime, timezone
import html
import re
import time

import streamlit as st
import streamlit.components.v1 as components

from easysat.db import EasySATDB
from easysat.models import MicroLesson, Question, SkillState
from easysat.rating import clamp_elapsed_seconds, estimate_scores
from easysat.selector import select_next_drill, update_review_item
from easysat.spr import is_spr_correct, parse_spr
from easysat.taxonomy import DOMAINS, SUBSKILLS, band_to_difficulty, format_label
from easysat.ui.styles import (
    escape_currency_dollars,
    format_math_blocks,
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
    "5-Minute Blitz",
    "Review Missed Questions",
)

_SPRINT_DURATION_SECONDS = 300
_SPRINT_TARGETS: dict[str, tuple[str, int]] = {
    "Reading & Writing (5:00)": ("rw", _SPRINT_DURATION_SECONDS),
    "Math (5:00)": ("math", _SPRINT_DURATION_SECONDS),
}
_MATH_EXPR_RE = re.compile(r"\${1,2}([^$]+?(?:=|<=|>=|\\le|\\ge|<|>)[^$]+?)\${1,2}")


@st.cache_resource(ttl=3600, show_spinner=False)
def _fetch_drill_questions_cached(_db: EasySATDB) -> list[Question]:
    return _db.list_drill_questions()


def get_cached_drill_questions(db: EasySATDB) -> list[Question]:
    """Return active drill questions, using a 1-hour shared cache in production."""
    if st.session_state.get("_test_db") is not None:
        return db.list_drill_questions()
    questions = _fetch_drill_questions_cached(db)
    if not questions:
        _fetch_drill_questions_cached.clear()
    return questions


@st.cache_resource(ttl=3600, show_spinner=False)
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
        "Your Answer",
        key=f"{key_prefix}_spr",
        max_chars=6,
        placeholder="e.g., 4, 3/2, or -1.5",
        help=(
            "Enter integers, fractions, or decimals up to 5 characters "
            "(6 with a leading minus sign), matching Bluebook format."
        ),
        disabled=disabled,
    )
    st.caption("Accepts integers, fractions, or decimals up to 5 digits")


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
                prompt_text = format_math_blocks(question.prompt_md)
                st.markdown(escape_currency_dollars(prompt_text))

    with col_right:
        if has_left_stimulus:
            prompt_text = format_math_blocks(question.prompt_md)
            st.markdown(escape_currency_dollars(prompt_text))
        elif question.format == "mcq":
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


_DESMOS_CODE_SPAN_RE = re.compile(r"`([^`]+)`")
_MATH_CODE_HINT_RE = re.compile(r"[=~^()+*/<>]")
_MATH_SEGMENT_SPLIT_RE = re.compile(r"(\$\$?[^$]+\$\$?)")
_MATH_ATOM = (
    r"(?:"
    r"(?:abs|sqrt|mean|median|stdev|sin|cos|tan|log|ln)\([^()]*(?:\([^()]*\)[^()]*)*\)"
    r"|[a-zA-Z](?:_[0-9]+)?\([^()]+\)"
    r"|-?\([^()]*(?:\([^()]*\)[^()]*)*\)[a-zA-Z0-9_^]*(?:\^(?:\{[^}]+\}|\([^()]+\)|-?[a-zA-Z0-9_]+))?"
    r"|\[[^\[\]]+\]"
    r"|-?\d+(?:\.\d+)?[a-zA-Z0-9_]*(?:\^(?:\{[^}]+\}|\([^()]+\)|-?[a-zA-Z0-9_]+))?"
    r"|-?[a-zA-Z]+(?:_[0-9]+)?(?:\^(?:\{[^}]+\}|\([^()]+\)|-?[a-zA-Z0-9_]+))?"
    r")"
)
_MATH_OP = r"(?:\s*(?:<=|>=|=|~|<|>|\+|-|\*|/|\\cdot|\\sim|\^)\s*|\s*(?=[(\[|]))"
_RAW_DESMOS_EXPR_RE = re.compile(
    rf"(?<![a-zA-Z0-9_$])({_MATH_ATOM}(?:{_MATH_OP}{_MATH_ATOM})+)"
)
_RAW_EXPR_TRIGGER_RE = re.compile(r"(?:=|~|\^|\*|abs\(|sqrt\(|[a-zA-Z0-9)]\s*/\s*[a-zA-Z0-9(])")


def _to_desmos_latex(expr: str) -> str:
    out = expr.strip()
    for _ in range(3):
        next_out = re.sub(r"\babs\(([^()]+)\)", r"|\1|", out)
        if next_out == out:
            break
        out = next_out
    out = re.sub(r"\bsqrt\(([^()]+)\)", r"\\sqrt{\1}", out)
    out = out.replace("~", r" \sim ")
    out = re.sub(r"\b([xy])([12])\b", r"\1_\2", out)
    out = re.sub(r"\^\(([^()]+)\)", r"^{\1}", out)
    out = re.sub(r"([0-9a-zA-Z_)])\s*\*\s*(\||[a-zA-Z(])", r"\1\2", out)
    out = re.sub(r"\s*\*\s*", r" \\cdot ", out)
    out = re.sub(r"\s*(<=|>=|=|<|>)\s*", r" \1 ", out)
    out = re.sub(r"\s*\\sim\s*", r" \\sim ", out)
    out = re.sub(
        r"(?<=[0-9a-zA-Z_)|\}])\s*([+-])\s*(?=[0-9a-zA-Z_(|\\])",
        r" \1 ",
        out,
    )
    return re.sub(r"\s{2,}", " ", out).strip()


def _format_desmos_math(text: str) -> str:
    if not text:
        return text
    out = re.sub(
        r"\bboth x-intercepts of their intersection\b",
        "the $x$-coordinates of both intersection points",
        text,
        flags=re.IGNORECASE,
    )
    out = re.sub(
        r"\bx-intercepts of their intersection\b",
        "the $x$-coordinates of their intersection points",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(
        r"\bx-intercept of their intersection\b",
        "the $x$-coordinate of their intersection point",
        out,
        flags=re.IGNORECASE,
    )

    def _code_repl(match: re.Match[str]) -> str:
        inner = match.group(1).strip()
        if not _MATH_CODE_HINT_RE.search(inner):
            return match.group(0)
        return f"${_to_desmos_latex(inner)}$"

    out = _DESMOS_CODE_SPAN_RE.sub(_code_repl, out)

    def _prose_repl(match: re.Match[str]) -> str:
        raw = match.group(1)
        if not _RAW_EXPR_TRIGGER_RE.search(raw):
            return raw
        return f"${_to_desmos_latex(raw)}$"

    parts = _MATH_SEGMENT_SPLIT_RE.split(out)
    for idx in range(0, len(parts), 2):
        parts[idx] = _RAW_DESMOS_EXPR_RE.sub(_prose_repl, parts[idx])
    return "".join(parts)


def _plain_language_math(text: str) -> str:
    if not text:
        return text
    out = text.replace(
        "Use Factoring, Discriminant, and Vieta Shortcuts",
        "Count Solutions and Find Their Sum or Product",
    )
    out = re.sub(
        r"\bBy Vieta'?s formulas?,?",
        "Using the sum and product of solutions shortcuts,",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(
        r"\bUse Vieta'?s formulas? for",
        "Use the shortcut for",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(
        r"\bVieta'?s formulas?",
        "the solution sum/product shortcuts",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(r"\bVieta\b", "solution sum/product", out, flags=re.IGNORECASE)
    out = re.sub(r"\\Delta\s*([xyh])", r"\\text{change in }\1", out)
    out = re.sub(r"\\Delta(?=\s*[=<>]|\\le|\\ge)", "b^2 - 4ac", out)
    out = re.sub(r"\\Delta", "b^2 - 4ac", out)
    out = re.sub(r"Δ(?=\s*[=<>])", "b^2 - 4ac", out)
    out = out.replace("Δ", "change in ")
    out = re.sub(
        r"\bthe discriminant is\s*\$?b\^2\s*-\s*4ac\$?",
        "the value $b^2 - 4ac$",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(
        r"\b(?:the\s+)?discriminant\s+(?=\$?b\^2|\(?-?\d|\(?[a-z]\^?2|\$)",
        "$b^2 - 4ac$ ",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(r"\bdiscriminant\b", "$b^2 - 4ac$ value", out, flags=re.IGNORECASE)
    out = re.sub(r"\bLHS\b", "left side", out)
    out = re.sub(r"\bRHS\b", "right side", out)
    return out


def _get_desmos_speed_trick(question: Question) -> str | None:
    if question.section != "math":
        return None
    if question.desmos_tip and question.desmos_tip.strip():
        return escape_currency_dollars(
            _plain_language_math(_format_desmos_math(question.desmos_tip.strip()))
        )

    raw_text = f"{question.stimulus_md or ''}\n{question.prompt_md or ''}"
    exprs = [m.group(1).strip() for m in _MATH_EXPR_RE.finditer(raw_text)]
    sub = question.sub_skill

    if sub in ("systems_linear_eq", "nonlinear_eq_systems"):
        if len(exprs) >= 2:
            return f"Graph ${exprs[0]}$ and ${exprs[1]}$ in Desmos and click their intersection."
        return "Type both equations into Desmos on separate lines and click the intersection."
    if sub in ("linear_eq_one_var", "linear_eq_two_var", "linear_functions"):
        if exprs and "=" in exprs[0]:
            lhs, rhs = exprs[0].split("=", 1)
            return f"Graph $y = {lhs.strip()}$ and $y = {rhs.strip()}$ in Desmos and read the intersection."
        if sub == "linear_functions":
            return "Add a table (**+** -> Table) with two points and run $y_1 \\sim mx_1 + b$ to get slope and intercept."
        return (
            "Graph $y = (\\text{left side of the equation})$ and "
            "$y = (\\text{right side of the equation})$ in Desmos, then click where the two lines cross to read $x$."
        )
    if sub == "linear_inequalities":
        if exprs:
            return f"Type ${exprs[0]}$ directly into Desmos to inspect the shaded solution region."
        return "Type the inequality directly into Desmos to see the boundary line and shaded region."
    if sub == "nonlinear_functions":
        if exprs:
            return f"Graph ${exprs[0]}$ in Desmos and click the vertex, $x$-intercepts, or intersection."
        return "Graph the function in Desmos, or use **+** -> Table with $y_1 \\sim ax_1^2 + bx_1 + c$."
    if sub == "equivalent_expressions":
        return "Graph the given expression as $y = \\dots$ and test each choice as $y = \\dots$ to find the identical curve."
    if sub == "two_var_data":
        return "Click **+** -> Table, enter points, and run $y_1 \\sim mx_1 + b$ (linear) or $y_1 \\sim ab^{x_1}$ (exponential)."
    if sub == "one_var_data":
        return "Enter $L = [\\dots]$ in Desmos, then run $\\text{mean}(L)$, $\\text{median}(L)$, or $\\text{stdev}(L)$."
    if sub == "circles":
        if exprs:
            return f"Graph ${exprs[0]}$ in Desmos to read the center and radius directly."
        return "Type $(x - h)^2 + (y - k)^2 = r^2$ into Desmos to verify center $(h, k)$ and radius $r$."
    if sub == "right_triangles_trig":
        return "Click the wrench icon to set Desmos to **Degrees**, then evaluate $\\sin$, $\\cos$, or $\\tan$ directly."

    eq_exprs = [e for e in exprs if "=" in e]
    if eq_exprs:
        left_side, right_side = eq_exprs[0].split("=", 1)
        return (
            f"Enter ${eq_exprs[0]}$ into Desmos (or graph $y = {left_side.strip()}$ "
            f"and $y = {right_side.strip()}$) to check values visually."
        )
    return None


def _render_desmos_callout(question: Question) -> None:
    trick = _get_desmos_speed_trick(question)
    if trick:
        st.info(f"**Desmos Speed Trick**\n\n{trick}")


def render_three_block_explanation(question: Question) -> None:
    """Render the 3 plain-English explanation blocks for a submitted question."""
    _render_explanation_left(question)
    _render_wrong_choices_block(question)


def _render_explanation_left(question: Question) -> None:
    st.markdown("### Core Takeaway")
    st.markdown(
        escape_currency_dollars(
            format_math_blocks(
                _plain_language_math(
                    _concise_takeaway(question.explanation_core, question.explanation_steps)
                )
            )
        )
    )

    st.markdown("### Clean Solution")
    st.markdown(
        escape_currency_dollars(
            format_math_blocks(_plain_language_math(question.explanation_steps))
        )
    )
    _render_desmos_callout(question)


def _render_wrong_choices_block(question: Question) -> None:
    if question.format == "mcq" and question.choices is not None:
        st.markdown("### Why Wrong Choices Fail")
        for choice in question.choices:
            if choice.key == question.correct_answer:
                continue
            trap_label = html.escape(format_label(choice.trap_type or "distractor"))
            why = escape_currency_dollars(
                _plain_language_math(choice.why_wrong or "Incorrect option.")
            )
            st.markdown(
                f'- **Choice {choice.key}** <span class="easysat-trap-pill">{trap_label}</span> {why}',
                unsafe_allow_html=True,
            )


def _render_micro_lesson_card(lesson: MicroLesson) -> None:
    with st.container(border=True):
        st.subheader(f"Quick Concept Card: {_plain_language_math(lesson.title)}")
        st.markdown(f"**30-Second Rule:** {_plain_language_math(lesson.rule_summary_md)}")
        st.markdown(f"**Worked Example:**\n\n{_plain_language_math(lesson.worked_example_md)}")
        st.warning(f"**Common Trap:** {_plain_language_math(lesson.common_trap_md)}")


def _new_drill_state(user_id: str) -> dict:
    return {
        "user_id": user_id,
        "session_index": 0,
        "item_nonce": 0,
        "active_filter": ("Smart Mix (Recommended)", None),
        "trap_filter": None,
        "sprint": None,
        "current_question": None,
        "exhausted_pool": False,
        "review_item_id": None,
        "shown_at": None,
        "started_at_mono": None,
        "submitted": False,
        "attempt_id": None,
        "selected_answer": None,
        "is_correct": False,
        "elapsed_seconds": 0,
        "micro_lesson": None,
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
    drill_state["started_at_mono"] = None
    drill_state["submitted"] = False
    drill_state["attempt_id"] = None
    drill_state["selected_answer"] = None
    drill_state["is_correct"] = False
    drill_state["elapsed_seconds"] = 0
    drill_state["micro_lesson"] = None
    drill_state["flag_saved"] = False


def _ensure_drill_cache(db: EasySATDB, user_id: str, drill_state: dict) -> dict:
    use_cache = st.session_state.get("_test_db") is None
    data_version = st.session_state.get("_data_version", 0)
    cache = drill_state.get("db_cache")
    if use_cache and isinstance(cache, dict) and cache.get("data_version") == data_version:
        return cache
    if use_cache:
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            f_counts = pool.submit(db.get_attempt_counts, user_id)
            f_skills = pool.submit(db.get_skill_states, user_id)
            f_review = pool.submit(db.get_review_queue, user_id, True)
            f_recent = pool.submit(db.get_recent_attempt_timestamps, user_id, 14)
            f_b13 = pool.submit(db.get_recent_band13_outcomes, user_id)
            f_dcount = pool.submit(db.count_drill_attempts, user_id)
        rw_count, math_count = f_counts.result()
        cache = {
            "data_version": data_version,
            "skills": f_skills.result(),
            "review_queue": f_review.result(),
            "recent_attempts": f_recent.result(),
            "recent_b13": f_b13.result(),
            "rw_count": rw_count,
            "math_count": math_count,
            "drill_count": f_dcount.result(),
            "missed_question_ids": None,
        }
        drill_state["db_cache"] = cache
        return cache

    rw_count, math_count = db.get_attempt_counts(user_id)
    return {
        "data_version": data_version,
        "skills": db.get_skill_states(user_id),
        "review_queue": db.get_review_queue(user_id),
        "recent_attempts": db.get_recent_attempt_timestamps(user_id, days=14),
        "recent_b13": db.get_recent_band13_outcomes(user_id),
        "rw_count": rw_count,
        "math_count": math_count,
        "drill_count": None,
        "missed_question_ids": None,
    }


def _pick_question(
    db: EasySATDB,
    user_id: str,
    profile: dict,
    drill_state: dict,
    section_filter: str | None,
    subskill_filter: str | None,
    trap_filter: str | None = None,
    missed_only: bool = False,
    exclude_ids: set[str] | None = None,
    elo_matched: bool = False,
) -> None:
    questions = get_cached_drill_questions(db)
    cache = _ensure_drill_cache(db, user_id, drill_state)
    skills = cache["skills"]
    review_queue = cache["review_queue"]
    recent_attempts = cache["recent_attempts"]
    recent_b13 = cache["recent_b13"]

    if missed_only:
        q_by_id = {q.id: q for q in questions if q.pool == "drill" and q.status == "active"}
        missed_ids: list[str] | None = cache.get("missed_question_ids")
        if missed_ids is None:
            missed_ids = (
                db.get_missed_question_ids(user_id)
                if callable(getattr(db, "get_missed_question_ids", None))
                else [item.question_id for item in review_queue if item.status == "due"]
            )
            cache["missed_question_ids"] = missed_ids
        ordered_missed = [q_by_id[qid] for qid in missed_ids if qid in q_by_id]
        if not ordered_missed:
            drill_state["current_question"] = None
            drill_state["exhausted_pool"] = False
            drill_state["selection_reason"] = "no_missed_questions"
            drill_state["review_item_id"] = None
            drill_state["shown_at"] = None
            return
        chosen = ordered_missed[0]
        due_match = next(
            (item.id for item in review_queue if item.question_id == chosen.id and item.status == "due"),
            None,
        )
        drill_state["current_question"] = chosen
        drill_state["exhausted_pool"] = False
        drill_state["selection_reason"] = "spaced_missed_review"
        drill_state["review_item_id"] = due_match
        drill_state["shown_at"] = datetime.now(timezone.utc)
        return

    if exclude_ids:
        filtered = [
            q for q in questions
            if q.id not in exclude_ids and (section_filter is None or q.section == section_filter)
        ]
        if filtered:
            questions = filtered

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
        trap_filter=trap_filter,
        elo_matched=elo_matched,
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


def _format_mmss(seconds: int) -> str:
    secs = max(0, int(seconds))
    return f"{secs // 60}:{secs % 60:02d}"


def _render_sprint_timer(
    started_at: datetime,
    target_seconds: int,
    correct_count: int,
    answered_count: int,
    finished_at: datetime | None,
) -> None:
    if st.session_state.get("_test_db") is not None or finished_at is not None:
        now_dt = finished_at or datetime.now(timezone.utc)
        elapsed = max(0, int((now_dt - started_at).total_seconds()))
        remaining = max(0, target_seconds - elapsed)
        ratio = min(1.0, max(0.0, elapsed / max(1, target_seconds)))
        status = (
            f"{_format_mmss(remaining)} remaining"
            if remaining > 0
            else "0:00 remaining · Time's up!"
        )
        st.progress(
            ratio,
            text=f"{status} · Correct: {correct_count} · Answered: {answered_count}",
        )
        return

    start_ms = int(started_at.timestamp() * 1000)
    components.html(
        f"""
        <div style="font-family: system-ui, -apple-system, sans-serif; font-size: 0.9rem; color: #0F172A;">
          <div id="blitz-label" style="margin-bottom: 6px; font-weight: 500;"></div>
          <div style="width: 100%; height: 8px; background: #E2E8F0; border-radius: 999px; overflow: hidden;">
            <div id="blitz-bar" style="height: 100%; width: 0%; background: #2563EB; transition: width 0.3s linear;"></div>
          </div>
        </div>
        <script>
        (function() {{
          const startMs = {start_ms};
          const totalSec = {int(target_seconds)};
          const correct = {int(correct_count)};
          const answered = {int(answered_count)};
          const label = document.getElementById("blitz-label");
          const bar = document.getElementById("blitz-bar");
          function tick() {{
            const elapsed = Math.max(0, Math.floor((Date.now() - startMs) / 1000));
            const rem = Math.max(0, totalSec - elapsed);
            const mm = Math.floor(rem / 60);
            const ss = String(rem % 60).padStart(2, "0");
            const status = rem > 0 ? (mm + ":" + ss + " remaining") : "0:00 remaining · Time's up!";
            label.textContent = status + " · Correct: " + correct + " · Answered: " + answered;
            bar.style.width = Math.min(100, Math.max(0, (elapsed / Math.max(1, totalSec)) * 100)) + "%";
          }}
          tick();
          setInterval(tick, 1000);
        }})();
        </script>
        """,
        height=46,
    )


def _compute_blitz_metrics(results: list[dict]) -> tuple[int, int, int, float, float]:
    answered = len(results)
    correct = sum(1 for r in results if r.get("is_correct"))
    accuracy = round(100 * correct / answered) if answered else 0
    weighted_score = round(
        sum(band_to_difficulty(int(r.get("band") or 4)) for r in results if r.get("is_correct")),
        1,
    )
    avg_difficulty = (
        round(sum(band_to_difficulty(int(r.get("band") or 4)) for r in results) / answered, 1)
        if answered
        else 0.0
    )
    return answered, correct, accuracy, weighted_score, avg_difficulty


def _finalize_sprint(
    db: EasySATDB,
    user_id: str,
    profile: dict,
    sprint: dict,
) -> None:
    if sprint.get("saved"):
        return
    results: list[dict] = sprint.get("results") or []
    answered, correct, accuracy, weighted_score, avg_difficulty = _compute_blitz_metrics(results)
    section = str(sprint.get("section") or "rw")

    existing_bests = dict(
        st.session_state.get("sprint_bests")
        or profile.get("sprint_bests_json")
        or {}
    )
    prev = existing_bests.get(section) or {}
    prev_correct = int(prev.get("correct", -1))
    prev_weighted = float(prev.get("weighted_score", float("-inf")))
    is_new_best = answered > 0 and (
        correct > prev_correct
        or (correct == prev_correct and weighted_score > prev_weighted)
    )
    if is_new_best:
        existing_bests[section] = {
            "correct": correct,
            "answered": answered,
            "accuracy": accuracy,
            "weighted_score": weighted_score,
            "avg_difficulty": avg_difficulty,
        }
        st.session_state["sprint_bests"] = existing_bests
        profile["sprint_bests_json"] = existing_bests
        save_fn = getattr(db, "save_sprint_bests", None)
        if callable(save_fn):
            try:
                save_fn(user_id, existing_bests)
            except Exception:
                pass
    sprint["is_new_best"] = is_new_best
    sprint["saved"] = True


def _render_sprint_summary(
    db: EasySATDB,
    user_id: str,
    profile: dict,
    sprint: dict,
    drill_state: dict,
) -> None:
    _finalize_sprint(db, user_id, profile, sprint)
    results: list[dict] = sprint.get("results") or []
    answered, correct, pct, weighted_score, avg_difficulty = _compute_blitz_metrics(results)
    missed = answered - correct
    started_at = sprint.get("started_at") or datetime.now(timezone.utc)
    finished_at = sprint.get("finished_at") or datetime.now(timezone.utc)
    target_secs = int(sprint.get("target_seconds") or _SPRINT_DURATION_SECONDS)
    used_secs = min(target_secs, max(0, int((finished_at - started_at).total_seconds())))
    avg_secs = round(used_secs / answered, 1) if answered else 0.0

    with st.container(border=True):
        st.subheader("5-Minute Blitz Summary")
        if sprint.get("is_new_best"):
            st.success("New Personal Best!")
        m1, m2, m3 = st.columns(3)
        m1.metric("Score", f"{correct} correct", delta=f"{weighted_score:g} blitz pts", delta_color="off")
        m2.metric("Accuracy", f"{pct}%", delta=f"{correct}/{answered} answered", delta_color="off")
        m3.metric(
            "Avg Difficulty",
            f"{avg_difficulty:.1f}/10" if answered else "—",
            delta=f"{avg_secs}s / q · {_format_mmss(used_secs)}",
            delta_color="off",
        )

        btn_cols = st.columns(3 if missed else 2)
        col_idx = 0
        if missed:
            with btn_cols[col_idx]:
                if st.button(
                    "Review Missed Questions",
                    type="primary",
                    key="sprint_drill_missed",
                    use_container_width=True,
                ):
                    st.session_state["drill_start_missed_review"] = True
                    st.rerun()
            col_idx += 1
        with btn_cols[col_idx]:
            if st.button(
                "Play Again",
                type="secondary" if missed else "primary",
                key="sprint_restart",
                use_container_width=True,
            ):
                drill_state["sprint"] = None
                _reset_active_item(drill_state)
                st.rerun()
        with btn_cols[col_idx + 1]:
            if st.button(
                "Return to Mixed Practice",
                key="sprint_return_mixed",
                use_container_width=True,
            ):
                st.session_state["drill_reset_mixed"] = True
                st.rerun()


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
    sprint = drill_state.get("sprint")
    if isinstance(sprint, dict):
        elapsed = (datetime.now(timezone.utc) - sprint["started_at"]).total_seconds()
        if sprint.get("finished_at") is not None or elapsed >= sprint["target_seconds"]:
            if st.button(
                "View Sprint Summary",
                type="primary",
                key=f"drill_sprint_summary_{nonce}",
                use_container_width=True,
            ):
                sprint["show_summary"] = True
                _reset_active_item(drill_state)
                st.rerun()
            return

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

    if st.session_state.pop("drill_reset_mixed", False):
        drill_state["trap_filter"] = None
        drill_state["sprint"] = None
        st.session_state["drill_focus_filter"] = "Smart Mix (Recommended)"
        drill_state["active_filter"] = ("Smart Mix (Recommended)", None)
        _reset_active_item(drill_state)

    if st.session_state.pop("drill_start_missed_review", False):
        drill_state["trap_filter"] = None
        drill_state["sprint"] = None
        st.session_state["drill_focus_filter"] = "Review Missed Questions"
        drill_state["active_filter"] = ("Review Missed Questions", None)
        _reset_active_item(drill_state)

    preset_subskill = st.session_state.pop("drill_preset_subskill", None)
    if isinstance(preset_subskill, str) and preset_subskill in SUBSKILLS:
        drill_state["trap_filter"] = None
        drill_state["sprint"] = None
        st.session_state["drill_focus_filter"] = "Specific Sub-skill"
        st.session_state["drill_subskill_filter"] = preset_subskill
        _reset_active_item(drill_state)

    preset_trap = st.session_state.pop("drill_preset_trap", None)
    if isinstance(preset_trap, str) and preset_trap.strip():
        drill_state["trap_filter"] = preset_trap.strip()
        drill_state["sprint"] = None
        st.session_state["drill_focus_filter"] = "Reading & Writing"
        drill_state["active_filter"] = ("Reading & Writing", None)
        _reset_active_item(drill_state)

    filter_col1, filter_col2 = st.columns(2)
    with filter_col1:
        focus = st.selectbox(
            "Practice Focus",
            list(_FOCUS_OPTIONS),
            format_func=format_label,
            key="drill_focus_filter",
            accept_new_options=False,
        )

    section_filter: str | None = None
    subskill_filter: str | None = None
    sprint_choice: str | None = None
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
                accept_new_options=False,
            )
    elif focus == "5-Minute Blitz":
        with filter_col2:
            sprint_choice = st.selectbox(
                "Sprint Section",
                list(_SPRINT_TARGETS.keys()),
                key="drill_sprint_section",
                accept_new_options=False,
            )
        section_filter, sprint_target_secs = _SPRINT_TARGETS[sprint_choice]
    else:
        sprint_target_secs = 0

    current_filter = (focus, subskill_filter or sprint_choice)
    if current_filter != drill_state["active_filter"]:
        drill_state["active_filter"] = current_filter
        drill_state["trap_filter"] = None
        drill_state["sprint"] = None
        _reset_active_item(drill_state)

    if focus == "5-Minute Blitz":
        sprint = drill_state.get("sprint")
        if not isinstance(sprint, dict):
            sprint = {
                "section": section_filter,
                "target_seconds": sprint_target_secs,
                "started_at": datetime.now(timezone.utc),
                "finished_at": None,
                "results": [],
                "seen_ids": [],
                "show_summary": False,
                "saved": False,
                "is_new_best": False,
            }
            drill_state["sprint"] = sprint
        now_utc = datetime.now(timezone.utc)
        elapsed_sprint = (now_utc - sprint["started_at"]).total_seconds()
        if elapsed_sprint >= sprint["target_seconds"] and not drill_state.get("submitted"):
            if sprint.get("finished_at") is None:
                sprint["finished_at"] = now_utc
            sprint["show_summary"] = True
        if sprint.get("show_summary"):
            _render_sprint_summary(db, user_id, profile, sprint, drill_state)
            return
        correct_count = sum(1 for r in sprint["results"] if r.get("is_correct"))
        answered_count = len(sprint["results"])
        timer_col, end_col = st.columns([0.82, 0.18], vertical_alignment="center", gap="small")
        with timer_col:
            _render_sprint_timer(
                sprint["started_at"],
                sprint["target_seconds"],
                correct_count,
                answered_count,
                sprint.get("finished_at"),
            )
        with end_col:
            if st.button("End Sprint", key="sprint_end_btn", use_container_width=True):
                sprint["finished_at"] = datetime.now(timezone.utc)
                sprint["show_summary"] = True
                _reset_active_item(drill_state)
                st.rerun()
    else:
        drill_state["sprint"] = None

    active_trap = drill_state.get("trap_filter")
    if active_trap:
        trap_col1, trap_col2 = st.columns(
            [0.78, 0.22], vertical_alignment="center", gap="small"
        )
        with trap_col1:
            st.info(f"Practicing trap: **{format_label(active_trap)}**")
        with trap_col2:
            if st.button(
                "Clear Trap Filter",
                key="drill_clear_trap_filter",
                use_container_width=True,
            ):
                st.session_state["drill_reset_mixed"] = True
                st.rerun()

    sprint_state = drill_state.get("sprint")
    exclude_ids = (
        set(sprint_state.get("seen_ids") or [])
        if isinstance(sprint_state, dict)
        else None
    )
    missed_only = focus == "Review Missed Questions"
    if drill_state["current_question"] is None:
        _pick_question(
            db,
            user_id,
            profile,
            drill_state,
            section_filter,
            subskill_filter,
            trap_filter=active_trap,
            missed_only=missed_only,
            exclude_ids=exclude_ids,
            elo_matched=isinstance(sprint_state, dict),
        )

    question: Question | None = drill_state.get("current_question")
    if question is None:
        if missed_only:
            st.success(
                "All caught up! You have no missed questions waiting for spaced review right now."
            )
            if st.button("Return to Mixed Practice", key="review_missed_return_mixed"):
                st.session_state["drill_reset_mixed"] = True
                st.rerun()
        else:
            st.info("No active drill questions match the selected filter right now.")
        return

    if drill_state.get("exhausted_pool"):
        st.info(
            "You have practiced every active question in this pool within the last 14 days — "
            "surfacing your least recently seen item for review."
        )

    nonce = drill_state["item_nonce"]
    submitted = bool(drill_state["submitted"])
    if not submitted and drill_state.get("started_at_mono") is None:
        drill_state["started_at_mono"] = time.monotonic()
    if isinstance(sprint_state, dict):
        q_num = len(sprint_state["results"]) + (0 if submitted else 1)
        correct_now = sum(1 for r in sprint_state["results"] if r.get("is_correct"))
        hud_progress = f"Blitz #{q_num} · {correct_now} correct"
    else:
        hud_progress = f"Question #{drill_state['session_index'] + 1}"
    hud_timer = (
        f"{drill_state['elapsed_seconds']}s / {question.target_seconds}s target"
        if submitted
        else f"Target {question.target_seconds}s"
    )
    if missed_only:
        hud_badge = (
            f"Spaced Review · {format_label(question.domain)} · {round(band_to_difficulty(question.band))}/10"
            if submitted
            else "Spaced Review"
        )
    else:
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
            tip_text = (
                "Tip: Set matching expressions equal or graph both equations in Desmos above to check intersections."
                if question.section == "math"
                else "Tip: Hover any choice and click ⊘ to cross out options that contradict the passage."
            )
            with st.expander("💡 Hint", expanded=False):
                st.markdown(
                    f'<div class="easysat-helper-tip">{tip_text}</div>',
                    unsafe_allow_html=True,
                )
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

    if submit_clicked:
        _handle_drill_submit(
            db,
            user_id,
            question,
            drill_state,
            sprint_state,
            selected_mcq,
            raw_spr,
        )


def _handle_drill_submit(
    db: EasySATDB,
    user_id: str,
    question: Question,
    drill_state: dict,
    sprint_state: dict | None,
    selected_mcq: str | None,
    raw_spr: str,
) -> None:
    valid, answer, is_correct, err = validate_and_grade_answer(
        question, selected_mcq, raw_spr
    )
    if not valid or answer is None:
        st.error(err or "Please provide a valid answer.")
        return

    now_dt = datetime.now(timezone.utc)
    started_mono = drill_state.get("started_at_mono")
    if isinstance(started_mono, (int, float)):
        raw_elapsed = max(1, round(time.monotonic() - started_mono))
    else:
        shown_at = drill_state.get("shown_at") or now_dt
        raw_elapsed = max(1, round((now_dt - shown_at).total_seconds()))
    elapsed_seconds = clamp_elapsed_seconds(raw_elapsed)
    cache = drill_state.get("db_cache")
    review_item_id = drill_state.get("review_item_id")
    record_kwargs: dict = {
        "user_id": user_id,
        "question": question,
        "selected_answer": answer,
        "is_correct": is_correct,
        "elapsed_seconds": elapsed_seconds,
        "review_item_id": review_item_id,
    }
    existing_due = None
    if isinstance(cache, dict):
        existing_due = next(
            (
                item
                for item in cache["review_queue"]
                if item.question_id == question.id
                or (review_item_id and item.id == review_item_id)
            ),
            None,
        )
        record_kwargs["current_state"] = cache["skills"].get(question.sub_skill)
        if cache.get("drill_count") is not None:
            record_kwargs["drill_count_after"] = cache["drill_count"] + 1
        record_kwargs["skills"] = cache["skills"]
        record_kwargs["recent_b13"] = cache["recent_b13"]
        record_kwargs["attempt_counts"] = (
            cache["rw_count"] + (1 if question.section == "rw" else 0),
            cache["math_count"] + (0 if question.section == "rw" else 1),
        )
        record_kwargs["skip_review_sync"] = bool(
            is_correct and review_item_id is None and existing_due is None
        )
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
        if not record_kwargs.get("skip_review_sync"):
            updated_review = update_review_item(
                existing_due, user_id, question, is_correct, now_dt
            )
            if updated_review is not None:
                cache["review_queue"] = [
                    item
                    for item in cache["review_queue"]
                    if item.id != updated_review.id
                    and item.question_id != updated_review.question_id
                ]
                if updated_review.status == "due":
                    cache["review_queue"].append(updated_review)
        missed_list = cache.get("missed_question_ids")
        if isinstance(missed_list, list):
            if question.id in missed_list:
                missed_list.remove(question.id)
            if not is_correct:
                missed_list.append(question.id)

    if isinstance(sprint_state, dict):
        sprint_state["results"].append(
            {
                "question_id": question.id,
                "sub_skill": question.sub_skill,
                "band": question.band,
                "is_correct": is_correct,
                "elapsed_seconds": elapsed_seconds,
            }
        )
        if question.id not in sprint_state["seen_ids"]:
            sprint_state["seen_ids"].append(question.id)
        if (now_dt - sprint_state["started_at"]).total_seconds() >= sprint_state["target_seconds"]:
            sprint_state["finished_at"] = now_dt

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
    drill_state["flag_saved"] = False
    st.rerun()
