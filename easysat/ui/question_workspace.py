"""Shared Bluebook-style question workspace, MCQ/SPR fragments, and answer grading."""

from __future__ import annotations

from collections.abc import Callable
import html
from pathlib import Path

import streamlit as st

from easysat.models import Question
from easysat.spr import is_spr_correct, parse_spr
from easysat.ui.styles import (
    escape_currency_dollars,
    format_math_blocks,
    render_desmos_drawer,
    render_math_reference_sheet,
    render_stimulus,
    render_svg,
)


_REPO_ROOT = Path(__file__).resolve().parents[2]


def resolve_image_source(image_url: str | None) -> str | None:
    """Resolve an HTTPS URL or repo-relative diagram path safely."""
    if not image_url:
        return None
    raw = str(image_url).strip()
    if not raw:
        return None
    if raw.startswith(("http://", "https://")):
        return raw
    candidate = (_REPO_ROOT / raw).resolve()
    if candidate.is_file():
        return str(candidate)
    return None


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

    image_src = resolve_image_source(getattr(question, "image_url", None))
    has_left_stimulus = bool(question.stimulus_md.strip() or question.svg_markup or image_src)
    col_left, col_right = st.columns([1.1, 1], gap="large")
    with col_left:
        with st.container(key=f"question_left_card_{key_prefix}", border=True):
            if has_left_stimulus:
                if image_src:
                    st.image(image_src, use_container_width=True)
                if question.stimulus_md.strip():
                    render_stimulus(question.stimulus_md)
                if question.svg_markup:
                    render_svg(question.svg_markup)
            else:
                prompt_text = escape_currency_dollars(question.prompt_md)
                st.markdown(format_math_blocks(prompt_text))

    with col_right:
        if has_left_stimulus:
            prompt_text = escape_currency_dollars(question.prompt_md)
            st.markdown(format_math_blocks(prompt_text))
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
