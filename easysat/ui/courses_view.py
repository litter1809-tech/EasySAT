"""Lightweight local Courses view: Core Courses (30 sub-skills) and Desmos Mastery."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import streamlit as st

from easysat.taxonomy import DOMAINS, SUBSKILLS, subskills_for_section
from easysat.ui.styles import escape_currency_dollars, format_math_blocks, render_desmos_drawer

_SEED_DIR = Path(__file__).resolve().parents[2] / "content" / "seed"
_LESSONS_PATH = _SEED_DIR / "micro_lessons.json"
_EXTRAS_PATH = _SEED_DIR / "course_extras.json"
_DESMOS_VIDEO_URL = "https://www.youtube.com/watch?v=e-O4nwVHQ-Y"

_DESMOS_SHORTCUTS: dict[str, str] = {
    "linear_eq_one_var": (
        "Graph $y = (\\text{left side of the equation})$ and $y = (\\text{right side of the equation})$ "
        "in Desmos, then click where the two lines cross to read $x$."
    ),
    "linear_functions": (
        "Add a table (**+** -> Table) with two points and run $y_1 \\sim mx_1 + b$ to read slope $m$ and intercept $b$."
    ),
    "linear_eq_two_var": (
        "Type $Ax + By = C$ directly into Desmos to check intercepts and compare slopes visually."
    ),
    "systems_linear_eq": (
        "Graph both equations on separate lines in Desmos and click their intersection point."
    ),
    "linear_inequalities": (
        "Type the inequality directly into Desmos to inspect the boundary line and shaded solution region."
    ),
    "nonlinear_functions": (
        "Graph the function in Desmos and click the vertex, $x$-intercepts, or $y$-intercept directly."
    ),
    "nonlinear_eq_systems": (
        "Graph both equations in Desmos and click every intersection point to read real solutions."
    ),
    "equivalent_expressions": (
        "Graph the original expression as $y = \\dots$ and test each choice as $y = \\dots$ to find the identical curve."
    ),
    "two_var_data": (
        "Click **+** -> Table, enter the points, and run $y_1 \\sim mx_1 + b$ (linear) or $y_1 \\sim ab^{x_1}$ (exponential)."
    ),
    "one_var_data": (
        "Enter $L = [\\dots]$ in Desmos, then run $\\text{mean}(L)$, $\\text{median}(L)$, or $\\text{stdev}(L)$."
    ),
    "circles": (
        "Type $(x - h)^2 + (y - k)^2 = r^2$ into Desmos to verify the center $(h, k)$ and radius $r$."
    ),
    "right_triangles_trig": (
        "Click the wrench icon to switch Desmos to **Degrees**, then evaluate $\\sin$, $\\cos$, or $\\tan$ directly."
    ),
}


@st.cache_data(show_spinner=False)
def _load_local_lessons() -> dict[str, dict[str, str]]:
    raw = json.loads(_LESSONS_PATH.read_text(encoding="utf-8"))
    return {
        item["sub_skill"]: item
        for item in raw
        if isinstance(item, dict) and item.get("sub_skill")
    }


@st.cache_data(show_spinner=False)
def _load_course_extras() -> dict[str, dict[str, Any]]:
    if not _EXTRAS_PATH.is_file():
        return {}
    return json.loads(_EXTRAS_PATH.read_text(encoding="utf-8"))


_DESMOS_LESSONS: tuple[dict[str, Any], ...] = (
    {
        "slug": "equations_systems",
        "title": "1. Graphing Equations, Inequalities & Systems",
        "sub_skill": "systems_linear_eq",
        "when_to_use_md": (
            "Use Desmos whenever an equation has fractions, decimals, absolute value, or two equations/inequalities together. "
            "**Do it by hand** only when a one-step equation like $2x + 3 = 11$ takes 3 seconds in your head."
        ),
        "desmos_moves_md": (
            "**Walkthrough 1 (Core Workflow — Systems & Equations):**\n"
            "1. Type $y = 3(x - 4) + 7$ on line 1 and $y = 2x + 9$ on line 2, then click the gray intersection dot to read $x$.\n"
            "2. For a system like $2x + 3y = 12$ and $x - y = 1$, type both lines as written and click their intersection $(x, y)$.\n\n"
            "**Walkthrough 2 (Hard 750+ Trick — Inequalities & Boundary Checks):**\n"
            "1. Graph $y > 2x - 1$ and $y \\le -x + 5$ together to see the double-shaded overlap.\n"
            "2. Plot candidate points like $(1, 3)$ on line 3; dashed lines ($<, >$) exclude points on the line, while solid lines ($\\le, \\ge$) include them."
        ),
        "checks": [
            {
                "difficulty": "Easy",
                "prompt": "If $y = 2x + 1$ and $y = -x + 7$, what intersection point does Desmos show?",
                "options": ["$(2, 5)$", "$(3, 4)$", "$(1, 3)$", "$(4, 3)$"],
                "answer": "$(2, 5)$",
                "desmos_solution": "Type $y = 2x + 1$ and $y = -x + 7$ on separate lines and click the intersection at $(2, 5)$.",
            },
            {
                "difficulty": "Medium",
                "prompt": "What are the $x$-coordinates of the intersection points of $y = 3|2x - 5| - 4$ and $y = 23$?",
                "options": ["$-2$ and $7$", "$-4$ and $9$", "$2$ and $7$", "$-1$ and $6$"],
                "answer": "$-2$ and $7$",
                "desmos_solution": "Graph $y = 3|2x - 5| - 4$ and $y = 23$, then click both intersection points at $(-2, 23)$ and $(7, 23)$.",
            },
            {
                "difficulty": "Hard",
                "prompt": "Which point lies inside the double-shaded region of $y > 2x - 1$ and $y \\le -x + 5$?",
                "options": ["$(1, 2)$", "$(3, 2)$", "$(0, -2)$", "$(4, 1)$"],
                "answer": "$(1, 2)$",
                "desmos_solution": "Graph both inequalities and plot $(1, 2)$; it sits strictly above the dashed line and below the solid line.",
            },
        ],
    },
    {
        "slug": "functions_stats",
        "title": "2. Function Notation, Transformations & List Statistics",
        "sub_skill": "one_var_data",
        "when_to_use_md": (
            "Use Desmos whenever you need to evaluate shifted functions like $g(x) = f(x - 3) + 4$ or compare mean, median, and standard deviation across data lists. "
            "**Do it by hand** for a simple 3-number average."
        ),
        "desmos_moves_md": (
            "**Walkthrough 1 (Core Workflow — List Statistics):**\n"
            "1. Define a list on line 1: $L = [12, 15, 18, 20, 25]$.\n"
            "2. Run $\\text{mean}(L)$, $\\text{median}(L)$, and $\\text{stdev}(L)$ on the next lines—or compare $L_1$ and $L_2$ side by side.\n\n"
            "**Walkthrough 2 (Hard 750+ Trick — Function Shifts):**\n"
            "1. Define $f(x) = 2x^2 - 8x + 11$ on line 1.\n"
            "2. Define $g(x) = f(x - 3) + 4$ on line 2, then evaluate $g(0)$ or click the new vertex directly."
        ),
        "checks": [
            {
                "difficulty": "Easy",
                "prompt": "Define $L = [10, 12, 14, 16, 28]$ in Desmos. What are $\\text{mean}(L)$ and $\\text{median}(L)$?",
                "options": [
                    "Mean $16$, median $14$",
                    "Mean $14$, median $16$",
                    "Mean $15$, median $14$",
                    "Mean $16$, median $15$",
                ],
                "answer": "Mean $16$, median $14$",
                "desmos_solution": "Enter $L = [10, 12, 14, 16, 28]$, then run $\\text{mean}(L) = 16$ and $\\text{median}(L) = 14$.",
            },
            {
                "difficulty": "Medium",
                "prompt": "Define $f(x) = 2x^2 - 8x + 11$ and $g(x) = f(x - 3) + 4$. What is $g(0)$?",
                "options": ["$57$", "$53$", "$15$", "$11$"],
                "answer": "$57$",
                "desmos_solution": "Type $f(x) = 2x^2 - 8x + 11$ and $g(x) = f(x - 3) + 4$ in Desmos, then type $g(0)$ to read $57$.",
            },
            {
                "difficulty": "Hard",
                "prompt": "Compare $A = [4, 5, 6, 7, 8]$ and $B = [4, 5, 6, 7, 28]$. Which changes more when $8$ becomes $28$?",
                "options": [
                    "Mean and standard deviation both increase; median stays $6$",
                    "Median increases; standard deviation stays the same",
                    "Mean stays $6$; median increases",
                    "Both mean and median increase by $4$",
                ],
                "answer": "Mean and standard deviation both increase; median stays $6$",
                "desmos_solution": "Enter both lists in Desmos: $\\text{median}(A) = \\text{median}(B) = 6$, while $\\text{mean}(B) = 10$ and $\\text{stdev}(B)$ jumps.",
            },
        ],
    },
    {
        "slug": "tables_regressions",
        "title": "3. Table & Custom Regressions",
        "sub_skill": "two_var_data",
        "when_to_use_md": (
            "Use Desmos whenever you are given $(x, y)$ points in a table or graph and asked for the equation, vertex form, circle, or predicted value. "
            "**Do it by hand** only if the $y$-intercept at $x = 0$ is already listed and you only need a quick slope."
        ),
        "desmos_moves_md": (
            "**Walkthrough 1 (Core Workflow — Linear & Exponential Tables):**\n"
            "1. Click **+** -> **Table** and enter your $(x_1, y_1)$ points.\n"
            "2. Run $y_1 \\sim mx_1 + b$ for a line, or $y_1 \\sim ab^{x_1}$ (with Log Mode if needed) for exponential growth/decay.\n\n"
            "**Walkthrough 2 (Hard 750+ Trick — Vertex Form & Circle Tables):**\n"
            "1. For a parabola given 3 points, run $y_1 \\sim a(x_1 - h)^2 + k$ or $y_1 \\sim ax_1^2 + bx_1 + c$.\n"
            "2. For a circle through 3 points, run $(x_1 - h)^2 + (y_1 - k)^2 \\sim r^2$ to read center $(h, k)$ and radius $r$."
        ),
        "checks": [
            {
                "difficulty": "Easy",
                "prompt": "A line passes through $(1, 5)$ and $(3, 11)$. Running $y_1 \\sim mx_1 + b$ gives:",
                "options": ["$m = 3, b = 2$", "$m = 2, b = 3$", "$m = 3, b = 5$", "$m = 4, b = 1$"],
                "answer": "$m = 3, b = 2$",
                "desmos_solution": "Enter $(1, 5)$ and $(3, 11)$ in a Desmos table and run $y_1 \\sim mx_1 + b$ to read $m = 3, b = 2$.",
            },
            {
                "difficulty": "Medium",
                "prompt": "An exponential curve passes through $(0, 4)$ and $(2, 36)$. Running $y_1 \\sim ab^{x_1}$ gives:",
                "options": ["$a = 4, b = 3$", "$a = 3, b = 4$", "$a = 4, b = 9$", "$a = 2, b = 6$"],
                "answer": "$a = 4, b = 3$",
                "desmos_solution": "Enter $(0, 4)$ and $(2, 36)$ in a table and run $y_1 \\sim ab^{x_1}$ to see $a = 4, b = 3$.",
            },
            {
                "difficulty": "Hard",
                "prompt": "A parabola passes through $(-1, 8)$, $(5, 8)$, and $(0, 1)$. Running $y_1 \\sim ax_1^2 + bx_1 + c$ gives what minimum $y$-value?",
                "options": ["$-1.8$", "$1$", "$-2.5$", "$0$"],
                "answer": "$-1.8$",
                "desmos_solution": "Enter the 3 points, run $y_1 \\sim ax_1^2 + bx_1 + c$ ($a = 0.7, b = -2.8, c = 1$), and click the vertex at $(2, -1.8)$.",
            },
        ],
    },
    {
        "slug": "unknown_constants",
        "title": "4. Solving Unknown Constants with ~ and List Constraints",
        "sub_skill": "nonlinear_eq_systems",
        "when_to_use_md": (
            "Use Desmos when a problem contains unknown constants ($k, a, b, c$) and asks for a value that makes an identity true for all $x$, or satisfies a constraint like $k > 0$. "
            "**Do it by hand** when matching a single coefficient takes one line."
        ),
        "desmos_moves_md": (
            "**Walkthrough 1 (Core Workflow — List Identity Regression):**\n"
            "1. Define a test list $x_1 = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]$ so Desmos checks 10 values at once.\n"
            "2. Run $5x_1^2 + mx_1 + 14 \\sim (ax_1 + b)(x_1 + 3) + 2$ and Desmos solves $a, b,$ and $m$ immediately.\n\n"
            "**Walkthrough 2 (Hard 750+ Trick — Positive/Negative Constraints):**\n"
            "1. When $k > 0$ is required, add a constraint block `{k > 0}` or test with a slider `k` restricted to `k > 0`.\n"
            "2. For $f(x) = kx - 4$ with $f(3) = 11$, run $11 \\sim k(3) - 4$ to solve $k = 5$ in one line."
        ),
        "checks": [
            {
                "difficulty": "Easy",
                "prompt": "If $f(x) = kx - 4$ and $f(3) = 11$, what does $11 \\sim k(3) - 4$ return for $k$?",
                "options": ["$k = 5$", "$k = 3$", "$k = 7$", "$k = 15$"],
                "answer": "$k = 5$",
                "desmos_solution": "Type $11 \\sim k(3) - 4$ in Desmos; it outputs $k = 5$ immediately.",
            },
            {
                "difficulty": "Medium",
                "prompt": "For what value of $k$ do $y = 4x + 1$ and $y = kx - 7$ have no intersection?",
                "options": ["$k = 4$", "$k = -4$", "$k = 1$", "$k = -7$"],
                "answer": "$k = 4$",
                "desmos_solution": "Graph $y = 4x + 1$ and $y = kx - 7$ with a slider for $k$; the lines become parallel at $k = 4$.",
            },
            {
                "difficulty": "Hard",
                "prompt": "With $x_1 = [1, 2, 3]$, running $2x_1^2 + kx_1 + 12 \\sim 2(x_1 + 3)(x_1 + 2)$ solves $k = $",
                "options": ["$10$", "$6$", "$5$", "$12$"],
                "answer": "$10$",
                "desmos_solution": "Type $x_1 = [1, 2, 3]$ and $2x_1^2 + kx_1 + 12 \\sim 2(x_1 + 3)(x_1 + 2)$ to read $k = 10$.",
            },
        ],
    },
    {
        "slug": "matched_list_regressions",
        "title": "5. Matched-List Regressions ([...] ~ [...])",
        "sub_skill": "linear_eq_two_var",
        "when_to_use_md": (
            "Use matched-list regressions whenever you want Desmos to solve two or more equations simultaneously without graphing, or chain percent/ratio conditions into one regression. "
            "**Do it by hand** when adding two short equations cancels a variable in one step."
        ),
        "desmos_moves_md": (
            "**Walkthrough 1 (Core Workflow — Two-Equation List Regression):**\n"
            "1. Rewrite $3x + 2y = 19$ and $2x + 3y = 16$ as one matched-list regression:\n"
            "2. Type $[3x + 2y, 2x + 3y] \\sim [19, 16]$ and Desmos immediately outputs $x = 5$ and $y = 2$.\n\n"
            "**Walkthrough 2 (Hard 750+ Trick — Percent Chains & Isolation):**\n"
            "1. For a price $p$ increased by $20\\%$ then discounted $15\\%$ to equal $\\$102$, run $p(1.20)(0.85) \\sim 102$ to get $p = 100$.\n"
            "2. For parallel/infinite-solution constant matching, put both coefficient matches into $[a_1, b_1] \\sim [a_2, b_2]$."
        ),
        "checks": [
            {
                "difficulty": "Easy",
                "prompt": "Typing $[x + y, x - y] \\sim [10, 4]$ in Desmos gives what values for $x$ and $y$?",
                "options": ["$x = 7, y = 3$", "$x = 6, y = 4$", "$x = 8, y = 2$", "$x = 5, y = 5$"],
                "answer": "$x = 7, y = 3$",
                "desmos_solution": "Type $[x + y, x - y] \\sim [10, 4]$ in Desmos to read $x = 7$ and $y = 3$.",
            },
            {
                "difficulty": "Medium",
                "prompt": "An item's price $p$ rises $20\\%$, then drops $15\\%$ to $\\$102$. Running $p(1.20)(0.85) \\sim 102$ gives:",
                "options": ["$p = 100$", "$p = 97$", "$p = 105$", "$p = 95$"],
                "answer": "$p = 100$",
                "desmos_solution": "Type $p(1.20)(0.85) \\sim 102$ in Desmos to read $p = 100$.",
            },
            {
                "difficulty": "Hard",
                "prompt": "Using $[3x + 2y, 2x + 3y] \\sim [19, 16]$, what is $x + y$?",
                "options": ["$7$", "$5$", "$8$", "$6$"],
                "answer": "$7$",
                "desmos_solution": "Run $[3x + 2y, 2x + 3y] \\sim [19, 16]$ ($x = 5, y = 2$), then type $x + y$ to read $7$.",
            },
        ],
    },
    {
        "slug": "circles_equiv_trig",
        "title": "6. Circle Geometry, Equivalent Expressions & Degrees/Radians",
        "sub_skill": "circles",
        "when_to_use_md": (
            "Use Desmos to read an unfactored circle's center and radius, verify equivalent algebraic expressions, or evaluate trig in Degrees without sign/mode slips. "
            "**Do it by hand** only when $(x - h)^2 + (y - k)^2 = r^2$ is already factored."
        ),
        "desmos_moves_md": (
            "**Walkthrough 1 (Core Workflow — Circles & Distance/Midpoint):**\n"
            "1. Type $x^2 - 6x + y^2 + 4y = 12$ directly into Desmos, then click its top/bottom edges to read center $(3, -2)$ and radius $5$.\n"
            "2. Use built-in $\\text{distance}((x_1, y_1), (x_2, y_2))$ and $\\text{midpoint}((x_1, y_1), (x_2, y_2))$ for coordinate geometry.\n\n"
            "**Walkthrough 2 (Hard 750+ Trick — Equivalent Expressions & Trig Mode):**\n"
            "1. Graph the prompt expression as $y = \\dots$ and each answer choice as $y = \\dots$; the identical overlapping curve is the answer.\n"
            "2. For trig, **always check the wrench icon**: switch to **Degrees** for degree angles ($30^\\circ, 45^\\circ$) and **Radians** for $\\pi$."
        ),
        "checks": [
            {
                "difficulty": "Easy",
                "prompt": "Graph $(x - 3)^2 + (y + 2)^2 = 25$ in Desmos. What are its center and radius?",
                "options": [
                    "Center $(3, -2)$, radius $5$",
                    "Center $(-3, 2)$, radius $5$",
                    "Center $(3, -2)$, radius $25$",
                    "Center $(-3, 2)$, radius $25$",
                ],
                "answer": "Center $(3, -2)$, radius $5$",
                "desmos_solution": "Type $(x - 3)^2 + (y + 2)^2 = 25$ in Desmos; the circle is centered at $(3, -2)$ with radius $5$.",
            },
            {
                "difficulty": "Medium",
                "prompt": "What does $\\text{distance}((1, 2), (7, 10))$ return in Desmos?",
                "options": ["$10$", "$8$", "$14$", "$6$"],
                "answer": "$10$",
                "desmos_solution": "Type $\\text{distance}((1, 2), (7, 10))$ in Desmos to read $10$ directly.",
            },
            {
                "difficulty": "Hard",
                "prompt": "In a right triangle with hypotenuse $12$ and angle $30^\\circ$, switching Desmos to Degrees and typing $12\\sin(30)$ gives:",
                "options": ["$6$", "$6\\sqrt{3}$", "$-11.86$", "$10.39$"],
                "answer": "$6$",
                "desmos_solution": "Set the wrench icon to **Degrees** (leaving it in Radians gives $-11.86$!) and evaluate $12\\sin(30) = 6$.",
            },
        ],
    },
)

_DESMOS_BY_SLUG: dict[str, dict[str, Any]] = {
    lesson["slug"]: lesson for lesson in _DESMOS_LESSONS
}

_SUBSKILL_TO_DESMOS_SLUG: dict[str, str] = {
    "linear_eq_one_var": "equations_systems",
    "systems_linear_eq": "equations_systems",
    "linear_inequalities": "equations_systems",
    "one_var_data": "functions_stats",
    "nonlinear_functions": "functions_stats",
    "two_var_data": "tables_regressions",
    "nonlinear_eq_systems": "unknown_constants",
    "linear_functions": "unknown_constants",
    "linear_eq_two_var": "matched_list_regressions",
    "percentages": "matched_list_regressions",
    "ratios_rates_proportions": "matched_list_regressions",
    "circles": "circles_equiv_trig",
    "equivalent_expressions": "circles_equiv_trig",
    "right_triangles_trig": "circles_equiv_trig",
}


def desmos_slug_for_subskill(sub_skill: str) -> str | None:
    """Return the matching Desmos Mastery module slug for a sub-skill, if any."""
    return _SUBSKILL_TO_DESMOS_SLUG.get(sub_skill)


def _render_lesson_action_buttons(
    sub_skill: str,
    *,
    practice_label: str,
    practice_key: str,
    blitz_key: str,
) -> None:
    btn_col1, btn_col2 = st.columns(2, gap="small")
    with btn_col1:
        if st.button(
            practice_label,
            type="primary",
            key=practice_key,
            use_container_width=True,
        ):
            st.session_state["drill_preset_subskill"] = sub_skill
            st.session_state["current_page"] = "Adaptive Drills"
            st.rerun()
    with btn_col2:
        if st.button(
            "5-Minute Speed Blitz on This Topic",
            type="secondary",
            key=blitz_key,
            use_container_width=True,
        ):
            st.session_state["drill_preset_blitz_subskill"] = sub_skill
            st.session_state["current_page"] = "Adaptive Drills"
            st.rerun()


@st.fragment
def _render_course_mastery_check(sub_skill: str, checks: list[dict[str, Any]]) -> None:
    for idx, chk in enumerate(checks):
        diff = chk.get("difficulty", f"Item {idx + 1}")
        st.markdown(f"**{diff} Check:**")
        if chk.get("stimulus_md"):
            st.markdown(format_math_blocks(escape_currency_dollars(chk["stimulus_md"])))
        st.markdown(format_math_blocks(escape_currency_dollars(chk["prompt_md"])))
        choice_labels = [
            f"{c['key']}. {escape_currency_dollars(c['text'], html_entity=False)}"
            for c in chk["choices"]
        ]
        selected = st.radio(
            f"{diff} Check options",
            choice_labels,
            index=None,
            key=f"course_chk_{sub_skill}_{idx}",
            label_visibility="collapsed",
        )
        if st.button("Check Answer", key=f"course_chk_btn_{sub_skill}_{idx}"):
            if selected is None:
                st.warning("Select an answer choice first.")
                continue
            picked_key = selected.split(".", 1)[0].strip()
            if picked_key == chk["correct_answer"]:
                st.success(f"Correct! {escape_currency_dollars(chk['explanation_core'])}")
            else:
                picked_obj = next((c for c in chk["choices"] if c["key"] == picked_key), None)
                why = (picked_obj or {}).get("why_wrong") or chk["explanation_core"]
                st.error(
                    f"Not quite — correct answer is **{chk['correct_answer']}**. "
                    f"{escape_currency_dollars(why)}"
                )
            if chk.get("desmos_tip"):
                st.info(f"**Desmos Speed Trick**\n\n{escape_currency_dollars(chk['desmos_tip'])}")


@st.fragment
def _render_desmos_quick_check(lesson: dict[str, Any]) -> None:
    slug = lesson["slug"]
    for idx, chk in enumerate(lesson["checks"]):
        diff = chk.get("difficulty", f"Check {idx + 1}")
        st.markdown(f"**Check {idx + 1} ({diff}):** {escape_currency_dollars(chk['prompt'])}")
        choice = st.radio(
            f"Check {idx + 1} options",
            chk["options"],
            index=None,
            key=f"desmos_chk_{slug}_{idx}",
            label_visibility="collapsed",
        )
        if st.button("Check Answer", key=f"desmos_chk_btn_{slug}_{idx}"):
            if choice is None:
                st.warning("Select an answer choice first.")
            elif choice == chk["answer"]:
                st.success(f"Correct! {escape_currency_dollars(chk['desmos_solution'])}")
            else:
                st.error(
                    f"Not quite — correct answer is {chk['answer']}. "
                    f"{escape_currency_dollars(chk['desmos_solution'])}"
                )


def _render_desmos_track(selected_slug: str) -> None:
    with st.container(border=True):
        st.markdown("**Recommended Video: The Last SAT Desmos Guide You'll Need**")
        st.caption(
            "Watch this complete walkthrough to master SAT Desmos workflows — sliders, tables, "
            "regressions, systems, and graphing tricks."
        )
        st.link_button(
            "Watch on YouTube: The Last SAT Desmos Guide You'll Need",
            _DESMOS_VIDEO_URL,
        )

    lesson = _DESMOS_BY_SLUG[selected_slug]
    sub_label = SUBSKILLS[lesson["sub_skill"]].label
    with st.container(border=True):
        st.subheader(lesson["title"])
        st.caption(f"Desmos Mastery · {sub_label}")

        st.markdown("### When to Use Desmos")
        st.markdown(escape_currency_dollars(lesson["when_to_use_md"]))

        st.markdown("### Exact Desmos Moves")
        st.markdown(escape_currency_dollars(lesson["desmos_moves_md"]))

        st.markdown("### Live Desmos Sandbox")
        render_desmos_drawer(key_prefix=f"course_desmos_{selected_slug}_")
        with st.expander("Desmos Keyboard Shortcuts", expanded=False):
            st.markdown(
                "- `sqrt` -> $\\sqrt{\\phantom{x}}$ (square root)\n"
                "- `~` -> regression / solve symbol (e.g., $y_1 \\sim mx_1 + b$)\n"
                "- `x1 = [1...10]` -> creates a 10-point test list for identity checks\n"
                "- `abs(...)` -> $|\\dots|$ (absolute value)\n"
                "- `mean(L)`, `median(L)`, `stdev(L)` -> instant list statistics\n"
                "- `distance((x1, y1), (x2, y2))`, `midpoint((x1, y1), (x2, y2))` -> coordinate geometry"
            )

        st.markdown("### Quick Practice Check")
        _render_desmos_quick_check(lesson)

        _render_lesson_action_buttons(
            lesson["sub_skill"],
            practice_label="Practice This Sub-skill",
            practice_key=f"courses_desmos_practice_{selected_slug}",
            blitz_key=f"courses_desmos_blitz_{selected_slug}",
        )


def render_courses() -> None:
    """Render local from-scratch SAT topic lessons and Desmos Mastery with zero database reads."""
    st.header("Courses")
    st.caption(
        "Learn every Digital SAT Reading & Writing, Math, and Desmos workflow from scratch, "
        "then jump straight into practice."
    )

    preset_sub = st.session_state.pop("courses_preset_subskill", None)
    if isinstance(preset_sub, str) and preset_sub in SUBSKILLS:
        sec_code = SUBSKILLS[preset_sub].section
        st.session_state["courses_section"] = (
            "Reading & Writing" if sec_code == "rw" else "Math"
        )
        st.session_state[f"courses_topic_{sec_code}"] = preset_sub

    preset_desmos = st.session_state.pop("courses_preset_desmos", None)
    if isinstance(preset_desmos, str) and preset_desmos in _DESMOS_BY_SLUG:
        st.session_state["courses_section"] = "Desmos Mastery"
        st.session_state["courses_topic_desmos"] = preset_desmos

    col_sec, col_topic = st.columns([0.38, 0.62], gap="medium")
    with col_sec:
        section_label = st.selectbox(
            "Section",
            ["Reading & Writing", "Math", "Desmos Mastery"],
            key="courses_section",
            accept_new_options=False,
        )

    if section_label == "Desmos Mastery":
        with col_topic:
            selected_slug = st.selectbox(
                "Desmos Topic",
                [item["slug"] for item in _DESMOS_LESSONS],
                format_func=lambda s: _DESMOS_BY_SLUG[s]["title"],
                key="courses_topic_desmos",
                accept_new_options=False,
            )
        _render_desmos_track(selected_slug)
        return

    lessons = _load_local_lessons()
    extras = _load_course_extras()
    sec_code = "rw" if section_label == "Reading & Writing" else "math"
    topic_slugs = subskills_for_section(sec_code)

    with col_topic:
        selected_subskill = st.selectbox(
            "Topic",
            topic_slugs,
            format_func=lambda s: f"{SUBSKILLS[s].label} ({DOMAINS[SUBSKILLS[s].domain].label})",
            key=f"courses_topic_{sec_code}",
            accept_new_options=False,
        )

    spec = SUBSKILLS[selected_subskill]
    lesson = lessons.get(selected_subskill)
    if lesson is None:
        st.info("Lesson content for this topic is coming soon.")
        return
    extra = extras.get(selected_subskill) or {}

    with st.container(border=True):
        st.subheader(f"{spec.label}: {lesson['title']}")
        st.caption(f"{section_label} · {DOMAINS[spec.domain].label}")

        st.markdown("### Core Concept Breakdown")
        st.markdown(escape_currency_dollars(lesson["rule_summary_md"]))
        if extra.get("module_guidance"):
            st.markdown(escape_currency_dollars(extra["module_guidance"]))

        st.markdown("### Step-by-Step Examples")
        st.markdown(f"**Example 1 (Standard Foundation):**\n\n{escape_currency_dollars(lesson['worked_example_md'])}")
        hard_ex = extra.get("hard_example")
        if isinstance(hard_ex, dict):
            st.markdown("**Example 2 (Hard 750+ Twist):**")
            if hard_ex.get("stimulus_md"):
                st.markdown(format_math_blocks(escape_currency_dollars(hard_ex["stimulus_md"])))
            st.markdown(format_math_blocks(escape_currency_dollars(hard_ex["prompt_md"])))
            st.markdown(format_math_blocks(escape_currency_dollars(hard_ex["explanation_steps"])))
            if hard_ex.get("desmos_tip"):
                st.info(f"**Desmos Speed Trick**\n\n{escape_currency_dollars(hard_ex['desmos_tip'])}")

        st.markdown("### Watch Out For")
        st.warning(escape_currency_dollars(lesson["common_trap_md"]))

        if selected_subskill in _DESMOS_SHORTCUTS:
            st.info(f"**Desmos Speed Trick**\n\n{_DESMOS_SHORTCUTS[selected_subskill]}")

        checks = extra.get("checks") or []
        if checks:
            st.markdown("### 3-Question Mini Mastery Check")
            _render_course_mastery_check(selected_subskill, checks)

        _render_lesson_action_buttons(
            selected_subskill,
            practice_label="Practice This Topic",
            practice_key=f"courses_practice_{selected_subskill}",
            blitz_key=f"courses_blitz_{selected_subskill}",
        )
