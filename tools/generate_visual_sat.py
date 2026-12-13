"""Generate 80 deterministic matplotlib Digital SAT diagrams + validated seed JSON."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import random
import sys
from uuid import UUID

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from easysat.models import Question
from easysat.taxonomy import domain_for_subskill
from tools.content_pipeline.validator import validate_draft_batch

OUT_JSON = ROOT / "content" / "seed" / "visual_sat_80.json"

INK = "#0F172A"
BLUE = "#2563EB"
RED = "#DC2626"
GREEN = "#16A34A"
MUTED = "#64748B"


def _det_uuid4(seed_key: str) -> str:
    """Create a deterministic RFC-4122 UUIDv4 from seed_key."""
    raw = bytearray(hashlib.sha256(f"easysat-vis:{seed_key}".encode()).digest()[:16])
    raw[6] = (raw[6] & 0x0F) | 0x40
    raw[8] = (raw[8] & 0x3F) | 0x80
    return str(UUID(bytes=bytes(raw)))


def _new_fig(w: float = 5.2, h: float = 3.2):
    fig, ax = plt.subplots(figsize=(w, h), dpi=140)
    fig.patch.set_facecolor("#FFFFFF")
    ax.set_facecolor("#FFFFFF")
    ax.tick_params(colors=INK, labelsize=9)
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    for sp in ("left", "bottom"):
        ax.spines[sp].set_color(INK)
        ax.spines[sp].set_linewidth(1.1)
    ax.grid(True, linestyle="--", alpha=0.35, color=MUTED)
    return fig, ax


def _save_fig(fig, seed_key: str) -> str:
    rel = Path("assets") / "diagrams" / "sat" / f"{seed_key}.png"
    full = ROOT / rel
    full.parent.mkdir(parents=True, exist_ok=True)
    fig.tight_layout(pad=0.6)
    fig.savefig(full, facecolor="#FFFFFF", dpi=140)
    plt.close(fig)
    return rel.as_posix()


def _make_mcq(
    seed_key: str,
    section: str,
    sub_skill: str,
    band: int,
    stimulus_md: str,
    prompt_md: str,
    correct_text: str,
    distractors: list[tuple[str, str, str]],  # (text, trap_type, why_wrong)
    expl_core: str,
    expl_steps: str,
    image_rel: str,
    desmos_tip: str | None = None,
) -> dict:
    assert len(distractors) == 3
    rng = random.Random(seed_key)
    entries = [(correct_text, None, None, True)] + [(t, tt, ww, False) for t, tt, ww in distractors]
    rng.shuffle(entries)
    keys = ["A", "B", "C", "D"]
    choices = []
    corr_key = "A"
    for k, (txt, tt, ww, is_corr) in zip(keys, entries, strict=True):
        if is_corr:
            corr_key = k
        choices.append({"key": k, "text": txt, "trap_type": tt, "why_wrong": ww})
    return {
        "id": _det_uuid4(seed_key),
        "pool": "drill",
        "section": section,
        "domain": domain_for_subskill(sub_skill),
        "sub_skill": sub_skill,
        "band": band,
        "format": "mcq",
        "stimulus_md": stimulus_md,
        "svg_markup": None,
        "image_url": image_rel,
        "prompt_md": prompt_md,
        "choices": choices,
        "correct_answer": corr_key,
        "accepted_spr_answers": None,
        "explanation_core": expl_core,
        "explanation_steps": expl_steps,
        "desmos_tip": desmos_tip,
        "target_seconds": 85 if section == "math" else 75,
        "blueprint_tag": f"vis_{sub_skill}",
        "status": "active",
    }


# ---------------------------------------------------------------------------
# 1. Algebra: Linear Functions & Systems Graphs (16)
# ---------------------------------------------------------------------------
def build_algebra() -> list[dict]:
    qs: list[dict] = []
    # 8 linear graphs y = mx + b -> find equation
    lin_cases = [
        (2, -3, 4), (-2, 5, 4), (3, -4, 5), (-3, 6, 5),
        (0.5, 2, 5), (-0.5, 4, 6), (1.5, -3, 6), (-1.5, 3, 6),
    ]
    for i, (m, b, band) in enumerate(lin_cases, 1):
        sk = f"sat-vis-lin-{i:02d}"
        fig, ax = _new_fig()
        xs = np.linspace(-4, 6, 100)
        ax.plot(xs, m * xs + b, color=BLUE, linewidth=2.3)
        x_pts = [0, 2]
        y_pts = [b, m * 2 + b]
        ax.scatter(x_pts, y_pts, color=RED, zorder=5, s=36)
        for xp, yp in zip(x_pts, y_pts, strict=True):
            ax.annotate(f"({xp}, {yp:g})", (xp, yp), textcoords="offset points", xytext=(6, 6), fontsize=8.5, fontweight="bold", color=INK)
        ax.axhline(0, color=INK, linewidth=0.9)
        ax.axvline(0, color=INK, linewidth=0.9)
        ax.set_xlim(-4, 6)
        ax.set_ylim(-8, 10)
        ax.set_xlabel("x", fontweight="bold")
        ax.set_ylabel("y", fontweight="bold")
        ax.set_title("Linear Function f(x) in the xy-plane", fontsize=10, fontweight="bold", color=INK)
        img = _save_fig(fig, sk)

        def fmt_lin(sl: float, ic: float) -> str:
            s_part = f"{sl:g}x"
            b_part = f"+ {ic:g}" if ic >= 0 else f"- {abs(ic):g}"
            return f"$f(x) = {s_part} {b_part}$"

        ans = fmt_lin(m, b)
        dists = [
            (fmt_lin(-m, b), "sign_error", "Flips the sign of the slope."),
            (fmt_lin(m, -b), "sign_error", "Uses the opposite sign for the y-intercept."),
            (fmt_lin(b, m), "formula_misuse", "Swaps the slope and the y-intercept."),
        ]
        prompt = f"The graph of the linear function $f$ passes through $(0, {b:g})$ and $(2, {m * 2 + b:g})$ as shown. Which equation defines $f(x)$?"
        core = f"Use the y-intercept $(0, {b:g})$ and slope $m = ({m * 2 + b:g} - ({b:g})) / 2 = {m:g}$."
        steps = f"1. Read $b = {b:g}$ from $(0, {b:g})$.\n2. Compute slope $m = ({m * 2 + b:g} - ({b:g})) / (2 - 0) = {m:g}$.\n3. Write $f(x) = {m:g}x {'+' if b >= 0 else '-'} {abs(b):g}$."
        qs.append(_make_mcq(sk, "math", "linear_functions", band, "", prompt, ans, dists, core, steps, img,
                            desmos_tip="Plot the two labeled points in Desmos and test which equation passes through both."))

    # 8 systems of linear equations -> intersection (x0, y0), ask for x + y
    sys_cases = [
        (2, 3, 1, -2, 4), (3, 1, 2, -1, 5), (-1, 4, 2, -1, 5), (4, 2, 1, -1, 5),
        (1, 5, 2, -2, 6), (-2, 3, 1, -2, 6), (3, -2, -1, 2, 6), (2, -4, -2, 1, 7),
    ]
    for i, (x0, y0, m1, m2, band) in enumerate(sys_cases, 1):
        sk = f"sat-vis-sys-{i:02d}"
        b1 = y0 - m1 * x0
        b2 = y0 - m2 * x0
        fig, ax = _new_fig()
        xs = np.linspace(x0 - 4, x0 + 4, 100)
        ax.plot(xs, m1 * xs + b1, color=BLUE, linewidth=2.2, label="Line 1")
        ax.plot(xs, m2 * xs + b2, color=RED, linewidth=2.2, label="Line 2")
        ax.scatter([x0], [y0], color=INK, zorder=5, s=40)
        ax.annotate(f"({x0}, {y0})", (x0, y0), textcoords="offset points", xytext=(7, 7), fontsize=8.5, fontweight="bold")
        ax.axhline(0, color=INK, linewidth=0.9)
        ax.axvline(0, color=INK, linewidth=0.9)
        ax.set_xlabel("x", fontweight="bold")
        ax.set_ylabel("y", fontweight="bold")
        ax.set_title("System of Two Linear Equations", fontsize=10, fontweight="bold", color=INK)
        ax.legend(frameon=False, fontsize=8.5)
        img = _save_fig(fig, sk)

        s_xy = x0 + y0
        d1 = x0 - y0 if (x0 - y0) != s_xy else s_xy + 2
        d2 = x0 * y0 if (x0 * y0) not in (s_xy, d1) else s_xy - 2
        d3 = -s_xy if (-s_xy) not in (s_xy, d1, d2) else s_xy + 4
        prompt = f"The graph shows a system of two linear equations intersecting at the labeled point $(x, y) = ({x0}, {y0})$. What is the value of $x + y$?"
        core = f"The solution to a graphed system is the intersection point $({x0}, {y0})$, so $x + y = {s_xy}$."
        steps = f"1. Read intersection $(x, y) = ({x0}, {y0})$.\n2. Sum the coordinates: ${x0} + ({y0}) = {s_xy}$."
        dists = [
            (str(d1), "sign_error", "Subtracts or shifts the coordinates instead of adding them."),
            (str(d2), "formula_misuse", "Multiplies or miscombines the coordinates."),
            (str(d3), "sign_error", "Negates the sum of the coordinates."),
        ]
        qs.append(_make_mcq(sk, "math", "systems_linear_eq", band, "", prompt, str(s_xy), dists, core, steps, img,
                            desmos_tip="Click the intersection dot in Desmos to verify $(x, y)$ directly."))
    return qs


# ---------------------------------------------------------------------------
# 2. Advanced Math: Parabolas & Exponential Graphs (16)
# ---------------------------------------------------------------------------
def build_adv_math() -> list[dict]:
    qs: list[dict] = []
    # 8 parabolas y = a(x - h)^2 + k -> find y-intercept f(0)
    par_cases = [
        (1, 2, -3, 5), (2, -1, -5, 5), (-1, 3, 4, 5), (1, -3, 2, 6),
        (2, 2, -6, 6), (-2, 1, 5, 6), (1, 4, -7, 7), (-1, -2, 6, 7),
    ]
    for i, (a, h, k, band) in enumerate(par_cases, 1):
        sk = f"sat-vis-par-{i:02d}"
        fig, ax = _new_fig()
        xs = np.linspace(h - 3.5, h + 3.5, 200)
        ys = a * (xs - h) ** 2 + k
        y_int = a * (0 - h) ** 2 + k
        ax.plot(xs, ys, color=BLUE, linewidth=2.3)
        ax.scatter([h], [k], color=RED, zorder=5, s=38)
        ax.annotate(f"Vertex ({h}, {k})", (h, k), textcoords="offset points", xytext=(7, -12 if a > 0 else 8), fontsize=8.5, fontweight="bold", color=RED)
        ax.axhline(0, color=INK, linewidth=0.9)
        ax.axvline(0, color=INK, linewidth=0.9)
        ax.set_xlabel("x", fontweight="bold")
        ax.set_ylabel("y", fontweight="bold")
        ax.set_title("Quadratic Function y = a(x - h)^2 + k", fontsize=10, fontweight="bold", color=INK)
        img = _save_fig(fig, sk)

        cands = [k, a * h + k, -y_int, y_int + 2, y_int - 2]
        bad = [c for c in dict.fromkeys(cands) if c != y_int][:3]
        prompt = f"The parabola shown has vertex $({h}, {k})$ and leading coefficient $a = {a}$. What is the $y$-coordinate of its $y$-intercept?"
        core = f"Substitute $x = 0$ into vertex form $y = {a}(x - ({h}))^2 + ({k})$ to get $y = {y_int}$."
        steps = f"1. Write $f(x) = {a}(x - ({h}))^2 + ({k})$.\n2. Evaluate $f(0) = {a}({-h})^2 + ({k}) = {a * h * h} + ({k}) = {y_int}$."
        dists = [
            (str(bad[0]), "copied_constant", "Reads the vertex y-coordinate instead of evaluating at x = 0."),
            (str(bad[1]), "formula_misuse", "Forgets to square the horizontal offset (-h)."),
            (str(bad[2]), "sign_error", "Uses the wrong sign when combining terms."),
        ]
        qs.append(_make_mcq(sk, "math", "nonlinear_functions", band, "", prompt, str(y_int), dists, core, steps, img,
                            desmos_tip="Graph $y = a(x - h)^2 + k$ in Desmos and click the y-axis intersection."))

    # 8 exponential graphs y = a * b^x -> find value at x = 3
    exp_cases = [
        (2, 2, 4), (3, 2, 5), (5, 2, 5), (2, 3, 5),
        (4, 2, 5), (1, 3, 6), (3, 3, 6), (80, 0.5, 6),
    ]
    for i, (a, b, band) in enumerate(exp_cases, 1):
        sk = f"sat-vis-exp-{i:02d}"
        fig, ax = _new_fig()
        xs = np.linspace(0, 3.2, 150)
        ys = a * (b ** xs)
        ax.plot(xs, ys, color=BLUE, linewidth=2.3)
        ax.scatter([0, 1], [a, a * b], color=RED, zorder=5, s=36)
        ax.annotate(f"(0, {a:g})", (0, a), textcoords="offset points", xytext=(6, 5), fontsize=8.5, fontweight="bold")
        ax.annotate(f"(1, {a * b:g})", (1, a * b), textcoords="offset points", xytext=(6, 5), fontsize=8.5, fontweight="bold")
        ax.set_xlim(-0.2, 3.3)
        ax.set_xlabel("x", fontweight="bold")
        ax.set_ylabel("f(x)", fontweight="bold")
        ax.set_title("Exponential Function f(x) = a * b^x", fontsize=10, fontweight="bold", color=INK)
        img = _save_fig(fig, sk)

        val3 = a * (b ** 3)
        ans = f"{val3:g}"
        cands = [f"{a * (b ** 2):g}", f"{a + 3 * (a * b - a):g}", f"{a * b * 3:g}", f"{val3 * 2:g}"]
        bad = [c for c in dict.fromkeys(cands) if c != ans][:3]
        prompt = f"The exponential function $f(x) = a \\cdot b^x$ graphed above passes through $(0, {a:g})$ and $(1, {a * b:g})$. What is the value of $f(3)$?"
        core = f"From $(0, {a:g})$ and $(1, {a * b:g})$, $a = {a:g}$ and $b = {b:g}$, so $f(3) = {a:g}({b:g})^3 = {val3:g}$."
        steps = f"1. Identify $a = f(0) = {a:g}$.\n2. Find base $b = f(1)/f(0) = {a * b:g}/{a:g} = {b:g}$.\n3. Compute $f(3) = {a:g} \\times {b:g}^3 = {val3:g}$."
        dists = [
            (bad[0], "solved_wrong_target", "Computes f(2) instead of f(3)."),
            (bad[1], "formula_misuse", "Treats exponential change as linear repeated addition."),
            (bad[2], "arithmetic", "Multiplies by 3 instead of raising the base to the 3rd power."),
        ]
        qs.append(_make_mcq(sk, "math", "nonlinear_functions", band, "", prompt, ans, dists, core, steps, img,
                            desmos_tip="Enter $f(x) = a \\cdot b^x$ in Desmos and evaluate $f(3)$."))
    return qs


# ---------------------------------------------------------------------------
# 3. Problem-Solving & Data Analysis: Scatterplots & Boxplots (16)
# ---------------------------------------------------------------------------
def build_psda() -> list[dict]:
    qs: list[dict] = []
    # 8 scatterplots with line of best fit -> exact residual y_actual - y_pred at x = x_t
    scat_cases = [
        (2, 10, 5, 24, 5), (3, 5, 4, 14, 5), (-2, 30, 6, 21, 5), (4, 2, 3, 18, 6),
        (1.5, 8, 4, 11, 6), (-1.5, 25, 6, 19, 6), (2.5, 4, 4, 19, 6), (3, 10, 5, 20, 7),
    ]
    for i, (m, b, xt, ya, band) in enumerate(scat_cases, 1):
        sk = f"sat-vis-scat-{i:02d}"
        fig, ax = _new_fig()
        xs = np.array([1, 2, 3, 4, 5, 6, 7], dtype=float)
        ys = m * xs + b + np.array([1, -1.5, 0.8, -0.5, 1.2, -1.0, 0.5])
        ys[int(xt) - 1] = ya
        ax.scatter(xs, ys, color=BLUE, s=36, label="Observed Data")
        ax.scatter([xt], [ya], color=RED, s=55, zorder=6, label=f"Point ({xt}, {ya})")
        ax.plot(xs, m * xs + b, color=INK, linewidth=2.0, linestyle="--", label=f"Line y = {m:g}x + {b:g}")
        ax.set_xlabel("x", fontweight="bold")
        ax.set_ylabel("y", fontweight="bold")
        ax.set_title("Scatterplot with Line of Best Fit", fontsize=10, fontweight="bold", color=INK)
        ax.legend(frameon=False, fontsize=8)
        img = _save_fig(fig, sk)

        yp = m * xt + b
        resid = ya - yp
        ans = f"{resid:g}"
        cands = [f"{-resid:g}", f"{yp:g}", f"{ya:g}", f"{resid + 2:g}"]
        bad = [c for c in dict.fromkeys(cands) if c != ans][:3]
        prompt = f"The scatterplot above shows a line of best fit $y = {m:g}x + {b:g}$. For the highlighted data point $({xt}, {ya})$, what is the difference between the actual $y$-value and the predicted $y$-value (actual minus predicted)?"
        core = f"Predicted value at $x = {xt}$ is ${m:g}({xt}) + {b:g} = {yp:g}$, so actual minus predicted is ${ya} - {yp:g} = {resid:g}$."
        steps = f"1. Plug $x = {xt}$ into the line: $\\hat{{y}} = {m:g}({xt}) + {b:g} = {yp:g}$.\n2. Subtract: ${ya} - {yp:g} = {resid:g}$."
        dists = [
            (bad[0], "sign_error", "Computes predicted minus actual instead of actual minus predicted."),
            (bad[1], "solved_wrong_target", "Gives the predicted y-value rather than the residual."),
            (bad[2], "copied_constant", "Reads the observed y-value directly from the point."),
        ]
        qs.append(_make_mcq(sk, "math", "two_var_data", band, "", prompt, ans, dists, core, steps, img))

    # 8 side-by-side boxplots -> compare medians and ranges
    box_cases = [
        ([10, 20, 30, 40, 50], [15, 25, 35, 45, 55], "Group B has a greater median, and both groups have the same range", 5),
        ([10, 15, 25, 35, 60], [20, 25, 30, 35, 40], "Group A has a greater range, while Group B has a greater median", 5),
        ([5, 15, 25, 35, 45], [10, 20, 25, 30, 60], "Both groups have the same median, but Group B has a greater range", 5),
        ([12, 18, 28, 38, 42], [10, 22, 24, 30, 50], "Group A has a greater median, while Group B has a greater range", 6),
        ([20, 30, 40, 50, 70], [10, 20, 30, 40, 50], "Group A has both a greater median and a greater range", 5),
        ([15, 20, 25, 30, 35], [5, 15, 25, 35, 45], "Both groups have the same median, and Group B has twice the IQR", 6),
        ([10, 20, 40, 50, 60], [10, 30, 40, 45, 60], "Both groups have the same median and range, but Group A has a greater IQR", 6),
        ([10, 25, 30, 35, 70], [15, 20, 35, 50, 55], "Group B has a greater median and IQR, while Group A has a greater range", 7),
    ]
    for i, (g1, g2, ans, band) in enumerate(box_cases, 1):
        sk = f"sat-vis-box-{i:02d}"
        fig, ax = _new_fig()
        stats_list = [
            {"med": g1[2], "q1": g1[1], "q3": g1[3], "whislo": g1[0], "whishi": g1[4], "label": "Group A"},
            {"med": g2[2], "q1": g2[1], "q3": g2[3], "whislo": g2[0], "whishi": g2[4], "label": "Group B"},
        ]
        ax.bxp(stats_list, vert=False, showfliers=False,
               boxprops={"color": BLUE, "linewidth": 1.8},
               medianprops={"color": RED, "linewidth": 2.2},
               whiskerprops={"color": INK, "linewidth": 1.5},
               capprops={"color": INK, "linewidth": 1.5})
        ax.set_xlabel("Value", fontweight="bold")
        ax.set_title(f"Boxplots Comparing Group A and Group B (Dataset {i})", fontsize=10, fontweight="bold", color=INK)
        img = _save_fig(fig, sk)

        prompt = f"The boxplots above summarize Dataset {i} for Group A and Group B. Which statement accurately compares the two distributions?"
        core = f"Group A: median {g1[2]}, range {g1[4] - g1[0]}, IQR {g1[3] - g1[1]}. Group B: median {g2[2]}, range {g2[4] - g2[0]}, IQR {g2[3] - g2[1]}."
        steps = f"1. Read medians from the red vertical lines ({g1[2]} vs {g2[2]}).\n2. Compute ranges (max - min: {g1[4] - g1[0]} vs {g2[4] - g2[0]}) and IQRs (Q3 - Q1: {g1[3] - g1[1]} vs {g2[3] - g2[1]})."
        dists = [
            ("Group A has a larger mean than Group B, which can be read directly from the boxplots", "formula_misuse", "Boxplots show medians and quartiles, not exact means."),
            ("Group A and Group B have identical ranges and identical interquartile ranges", "misread_prompt", "Contradicts the whisker endpoints or box widths shown."),
            ("The minimum value of Group A is strictly greater than the median of Group B", "reverse_logic", "Misreads the left whisker relative to Group B's center line."),
        ]
        qs.append(_make_mcq(sk, "math", "one_var_data", band, "", prompt, ans, dists, core, steps, img))
    return qs


# ---------------------------------------------------------------------------
# 4. Geometry & Trigonometry: Right Triangles & Coordinate Circles (16)
# ---------------------------------------------------------------------------
def build_geom() -> list[dict]:
    qs: list[dict] = []
    # 8 right triangles -> exact sin/cos/tan ratio
    tri_cases = [
        (3, 4, 5, "sin", "3/5", ["4/5", "3/4", "5/3"], 4),
        (3, 4, 5, "cos", "4/5", ["3/5", "4/3", "5/4"], 4),
        (5, 12, 13, "sin", "5/13", ["12/13", "5/12", "13/5"], 5),
        (5, 12, 13, "tan", "5/12", ["12/5", "5/13", "12/13"], 5),
        (8, 15, 17, "cos", "15/17", ["8/17", "8/15", "17/15"], 5),
        (8, 15, 17, "sin", "8/17", ["15/17", "8/15", "17/8"], 6),
        (7, 24, 25, "tan", "7/24", ["24/7", "7/25", "24/25"], 6),
        (9, 40, 41, "cos", "40/41", ["9/41", "9/40", "41/40"], 7),
    ]
    for i, (opp, adj, hyp, fn, ans, bad, band) in enumerate(tri_cases, 1):
        sk = f"sat-vis-tri-{i:02d}"
        fig, ax = _new_fig(4.6, 3.2)
        ax.grid(False)
        for sp in ("left", "bottom"):
            ax.spines[sp].set_visible(False)
        ax.set_xticks([])
        ax.set_yticks([])
        # Draw scaled right triangle with right angle at (0,0), theta at (adj_s, 0)
        adj_s, opp_s = 4.0, 2.6
        ax.plot([0, adj_s, 0, 0], [0, 0, opp_s, 0], color=INK, linewidth=2.2)
        # Right angle box
        ax.plot([0.3, 0.3, 0], [0, 0.3, 0.3], color=INK, linewidth=1.4)
        ax.text(-0.35, opp_s / 2, f"{opp}", fontsize=11, fontweight="bold", color=BLUE, va="center")
        ax.text(adj_s / 2, -0.35, f"{adj}", fontsize=11, fontweight="bold", color=BLUE, ha="center")
        ax.text(adj_s / 2 + 0.35, opp_s / 2 + 0.25, f"{hyp}", fontsize=11, fontweight="bold", color=RED)
        ax.text(adj_s - 0.75, 0.22, "theta", fontsize=10, fontweight="bold", color=RED)
        ax.set_xlim(-0.8, adj_s + 0.8)
        ax.set_ylim(-0.7, opp_s + 0.7)
        ax.set_aspect("equal")
        ax.set_title("Right Triangle (Not Drawn to Scale)", fontsize=9.5, fontweight="bold", color=INK)
        img = _save_fig(fig, sk)

        prompt = f"In the right triangle shown above, the leg opposite angle $\\theta$ has length {opp}, the adjacent leg has length {adj}, and the hypotenuse has length {hyp}. What is the value of $\\{fn}(\\theta)$?"
        core = f"Using SOH-CAH-TOA on the labeled sides gives $\\{fn}(\\theta) = {ans}$."
        steps = f"1. Opposite = {opp}, Adjacent = {adj}, Hypotenuse = {hyp}.\n2. Apply the definition of $\\{fn}(\\theta)$ to obtain {ans}."
        dists = [
            (bad[0], "formula_misuse", "Uses the complementary trig ratio instead."),
            (bad[1], "formula_misuse", "Uses the wrong pair of triangle sides."),
            (bad[2], "reverse_logic", "Inverts the fraction (reciprocal)."),
        ]
        qs.append(_make_mcq(sk, "math", "right_triangles_trig", band, "", prompt, ans, dists, core, steps, img))

    # 8 coordinate circles (x - h)^2 + (y - k)^2 = r^2
    cir_cases = [
        (2, -3, 4, 5), (-3, 1, 5, 5), (4, 2, 3, 5), (-2, -4, 6, 6),
        (1, -5, 2, 5), (-4, 3, 4, 6), (3, 3, 5, 6), (-1, 2, 7, 7),
    ]
    for i, (h, k, r, band) in enumerate(cir_cases, 1):
        sk = f"sat-vis-cir-{i:02d}"
        fig, ax = _new_fig(4.4, 4.0)
        th = np.linspace(0, 2 * np.pi, 300)
        ax.plot(h + r * np.cos(th), k + r * np.sin(th), color=BLUE, linewidth=2.2)
        ax.scatter([h], [k], color=RED, zorder=5, s=36)
        ax.plot([h, h + r], [k, k], color=RED, linestyle="--", linewidth=1.6)
        ax.annotate(f"Center ({h}, {k})", (h, k), textcoords="offset points", xytext=(-20, -14), fontsize=8.5, fontweight="bold", color=RED)
        ax.annotate(f"r = {r}", (h + r / 2, k), textcoords="offset points", xytext=(-8, 6), fontsize=8.5, fontweight="bold", color=INK)
        ax.axhline(0, color=INK, linewidth=0.8)
        ax.axvline(0, color=INK, linewidth=0.8)
        ax.set_aspect("equal")
        ax.set_title("Circle in the xy-plane", fontsize=10, fontweight="bold", color=INK)
        img = _save_fig(fig, sk)

        def fmt_cir(hh: int, kk: int, rhs: int) -> str:
            xs = f"(x - {hh})^2" if hh > 0 else f"(x + {abs(hh)})^2"
            ys = f"(y - {kk})^2" if kk > 0 else f"(y + {abs(kk)})^2"
            return f"${xs} + {ys} = {rhs}$"

        ans = fmt_cir(h, k, r * r)
        dists = [
            (fmt_cir(h, k, r), "formula_misuse", "Forgets to square the radius r on the right-hand side."),
            (fmt_cir(-h, -k, r * r), "sign_error", "Uses the wrong signs inside (x - h) and (y - k)."),
            (fmt_cir(h, k, 2 * r), "formula_misuse", "Doubles the radius instead of squaring it."),
        ]
        prompt = f"The circle graphed above has center $({h}, {k})$ and radius $r = {r}$. Which equation represents this circle in the $xy$-plane?"
        core = f"Standard circle equation is $(x - h)^2 + (y - k)^2 = r^2$, with $h = {h}, k = {k}, r^2 = {r * r}$."
        steps = f"1. Substitute center $({h}, {k})$ into $(x - h)^2 + (y - k)^2$.\n2. Square the radius: $r^2 = {r}^2 = {r * r}$."
        qs.append(_make_mcq(sk, "math", "circles", band, "", prompt, ans, dists, core, steps, img,
                            desmos_tip="Type the equation into Desmos to confirm center and radius."))
    return qs


# ---------------------------------------------------------------------------
# 5. Reading & Writing: Command of Evidence (Quantitative) Charts (16)
# ---------------------------------------------------------------------------
def build_rw_quant() -> list[dict]:
    qs: list[dict] = []
    rw_cases = [
        ("Solar Panel Efficiency by Material", ["Silicon", "Perovskite", "CdTe", "Organic"], [22, 26, 19, 13], "Efficiency (%)",
         "A materials engineer claims that perovskite cells currently outperform traditional silicon cells in laboratory efficiency tests.",
         "Perovskite cells achieved 26% efficiency, exceeding silicon's 22% efficiency.",
         [("Organic cells reached 26% efficiency, matching perovskite.", "misread_prompt", "Organic cells are at 13%, not 26%."),
          ("Silicon outperformed every other tested material in the chart.", "reverse_logic", "Perovskite (26%) is higher than silicon (22%)."),
          ("CdTe cells showed higher efficiency than silicon cells.", "reverse_logic", "CdTe (19%) is lower than silicon (22%).")], 4),
        ("Urban Tree Canopy vs Summer Heat", ["0-10%", "11-25%", "26-40%", "41%+"], [38, 35, 32, 29], "Avg Temp (C)",
         "Urban planners argue that neighborhoods with higher tree canopy coverage experience cooler average summer temperatures.",
         "Neighborhoods with 41%+ canopy averaged 29 C, nine degrees cooler than the 38 C average in 0-10% canopy zones.",
         [("Areas with 41%+ canopy recorded the highest summer temperature at 38 C.", "reverse_logic", "Reverses the trend shown in the bars."),
          ("Temperature remained constant at 35 C across all canopy levels.", "misread_prompt", "Ignores the steady drop from 38 C to 29 C."),
          ("Canopy levels between 11-25% were cooler than 41%+ canopy zones.", "reverse_logic", "35 C is warmer than 29 C.")], 4),
        ("Battery Retention After 500 Cycles", ["Li-Ion", "LFP", "Sodium", "NiMH"], [84, 92, 78, 65], "Capacity Left (%)",
         "An automotive report asserts that LFP batteries retain more usable capacity after 500 charge cycles than standard Li-Ion cells.",
         "After 500 cycles, LFP cells retained 92% of original capacity compared with 84% for standard Li-Ion.",
         [("NiMH batteries retained the highest capacity of all chemistries at 92%.", "misread_prompt", "NiMH is lowest at 65%."),
          ("Standard Li-Ion retained more capacity than LFP.", "reverse_logic", "84% is lower than 92%."),
          ("Sodium batteries retained more capacity than both Li-Ion and LFP.", "reverse_logic", "Sodium is 78%, below both.")], 5),
        ("Pollinator Visits by Flower Color", ["Blue", "Yellow", "White", "Red"], [48, 36, 22, 14], "Visits / Hour",
         "Ecologists hypothesize that native bumblebees in this meadow visit blue flowers more frequently than any other color.",
         "Blue flowers received 48 visits per hour, outpacing yellow (36), white (22), and red (14).",
         [("Red flowers received the most visits per hour at 48.", "reverse_logic", "Red is lowest at 14 visits/hour."),
          ("White and yellow flowers received identical numbers of visits.", "misread_prompt", "Yellow is 36 while white is 22."),
          ("Bumblebees visited yellow flowers more often than blue flowers.", "reverse_logic", "36 is less than 48.")], 5),
        ("Public Transit Ridership Recovery", ["2020", "2021", "2022", "2023"], [42, 58, 74, 88], "% of 2019 Level",
         "City officials claim that transit ridership rebounded steadily every year from 2020 through 2023.",
         "Ridership rose continuously from 42% of 2019 levels in 2020 to 58% in 2021, 74% in 2022, and 88% in 2023.",
         [("Ridership surpassed 100% of 2019 levels by 2022.", "too_extreme", "2022 was 74%, and even 2023 was 88%."),
          ("Ridership declined between 2021 and 2022.", "reverse_logic", "It increased from 58% to 74%."),
          ("Ridership remained flat at 42% throughout the entire period.", "misread_prompt", "Ignores the steady yearly increase.")], 4),
        ("Crop Yield by Irrigation Method", ["Flood", "Sprinkler", "Drip", "Subsurface"], [5.2, 6.4, 8.1, 8.6], "Tons / Hectare",
         "Agronomists state that precision water delivery (drip and subsurface) produces substantially higher yields than traditional flood irrigation.",
         "Drip (8.1 tons/ha) and subsurface (8.6 tons/ha) both exceeded flood irrigation (5.2 tons/ha) by more than 2.8 tons/ha.",
         [("Flood irrigation produced the highest yield at 8.6 tons/ha.", "reverse_logic", "Flood is lowest at 5.2 tons/ha."),
          ("Sprinkler irrigation outperformed both drip and subsurface methods.", "reverse_logic", "Sprinkler is 6.4, below 8.1 and 8.6."),
          ("All four irrigation methods produced yields below 6.0 tons/ha.", "misread_prompt", "Three of four methods exceed 6.0.")], 5),
        ("Coral Bleaching by Water Temp", ["27 C", "28 C", "29 C", "30 C"], [4, 12, 38, 76], "Bleached Reef (%) ",
         "Marine biologists warn that coral bleaching accelerates sharply once reef temperatures rise above 28 C.",
         "Bleaching jumped from 12% at 28 C to 38% at 29 C and 76% at 30 C.",
         [("Bleaching decreased as water temperature rose from 28 C to 30 C.", "reverse_logic", "Bleaching rose sharply with temperature."),
          ("More than half the reef was already bleached at 27 C.", "too_extreme", "Only 4% was bleached at 27 C."),
          ("Temperature had no measurable effect on bleaching rates.", "misread_prompt", "Rates increased 19-fold from 4% to 76%.")], 5),
        ("Reading Comprehension by Medium", ["Print", "E-Ink", "Tablet", "Phone"], [86, 82, 74, 68], "Avg Score (%)",
         "Cognitive researchers propose that students score higher on long-form reading comprehension when using print rather than backlit screens.",
         "Students reading on print averaged 86%, outperforming both tablet (74%) and phone (68%) readers.",
         [("Phone readers achieved the highest comprehension score at 86%.", "reverse_logic", "Phone readers scored lowest at 68%."),
          ("Tablet readers outperformed print readers by 12 percentage points.", "reverse_logic", "Print beat tablet by 12 points."),
          ("E-Ink readers scored lower than phone readers.", "reverse_logic", "E-Ink (82%) beat phone (68%).")], 5),
        ("Wind Turbine Output by Hub Height", ["40 m", "60 m", "80 m", "100 m"], [1.4, 2.3, 3.5, 4.8], "Output (MW)",
         "Engineers contend that taller turbine towers capture stronger winds and generate significantly more power.",
         "Raising hub height from 40 m to 100 m increased average output more than threefold, from 1.4 MW to 4.8 MW.",
         [("A 40 m hub generated more power than a 100 m hub.", "reverse_logic", "1.4 MW is far less than 4.8 MW."),
          ("Output peaked at 60 m and declined at taller heights.", "misread_prompt", "Output rose at every step up to 100 m."),
          ("Hub height had virtually no impact on power output.", "misread_prompt", "Output more than tripled.")], 5),
        ("Soil Carbon After Cover Cropping", ["Year 0", "Year 2", "Year 4", "Year 6"], [1.8, 2.1, 2.6, 3.2], "Organic Carbon (%)",
         "Soil scientists conclude that continuous cover cropping progressively increases topsoil organic carbon over a six-year span.",
         "Topsoil organic carbon rose steadily from 1.8% at Year 0 to 3.2% by Year 6.",
         [("Organic carbon declined from 3.2% to 1.8% over six years.", "reverse_logic", "Reverses the time direction."),
          ("No increase occurred between Year 2 and Year 6.", "misread_prompt", "Carbon rose from 2.1% to 3.2%."),
          ("Organic carbon exceeded 5% by Year 4.", "too_extreme", "Year 4 was 2.6%.")], 5),
        ("Sleep Duration vs Reaction Time", ["5 hrs", "6 hrs", "7 hrs", "8 hrs"], [340, 295, 255, 240], "Reaction Time (ms)",
         "Neuroscientists report that getting less than seven hours of sleep slows human reaction times noticeably.",
         "Participants sleeping 5 hours averaged 340 ms—100 ms slower than the 240 ms average for 8-hour sleepers.",
         [("Five-hour sleepers had the fastest reaction time at 240 ms.", "reverse_logic", "5-hour sleepers were slowest at 340 ms."),
          ("Reaction time worsened as sleep increased from 5 to 8 hours.", "reverse_logic", "Lower ms means faster reactions."),
          ("Seven-hour and five-hour sleepers had identical reaction times.", "misread_prompt", "255 ms vs 340 ms.")], 6),
        ("Antibiotic Efficacy Against Strain X", ["Drug A", "Drug B", "Drug C", "Drug D"], [18, 44, 79, 91], "Survival Reduction (%)",
         "Microbiologists claim that Drug D is the most effective single-agent candidate against resistant Strain X.",
         "Drug D reduced bacterial survival by 91%, surpassing Drug C (79%), Drug B (44%), and Drug A (18%).",
         [("Drug A eliminated 91% of Strain X bacteria.", "misread_prompt", "Drug A was only 18%."),
          ("Drug B was more effective than Drug C.", "reverse_logic", "44% is lower than 79%."),
          ("None of the four drugs reduced survival by more than 50%.", "misread_prompt", "Both Drug C and Drug D exceeded 75%.")], 6),
        ("Freight Emissions by Transport Mode", ["Rail", "Barge", "Truck", "Air"], [22, 31, 105, 500], "g CO2 / ton-km",
         "Logistics analysts argue that shifting cargo from air freight to rail dramatically lowers carbon emissions per ton-kilometer.",
         "Rail emits 22 g CO2 per ton-km, less than one-twentieth of air freight's 500 g CO2 per ton-km.",
         [("Air freight is the lowest-emission option at 22 g CO2/ton-km.", "reverse_logic", "Air is highest at 500."),
          ("Trucking produces fewer emissions per ton-km than rail.", "reverse_logic", "Truck (105) is nearly 5x rail (22)."),
          ("Barge transport emits more CO2 than air freight.", "reverse_logic", "31 is far less than 500.")], 6),
        ("Enzyme Activity Across pH Levels", ["pH 3", "pH 5", "pH 7", "pH 9"], [12, 48, 95, 30], "Relative Rate (%)",
         "Biochemists hypothesize that this digestive enzyme operates optimally near neutral pH and loses activity in strongly acidic or alkaline environments.",
         "Activity peaked at 95% at pH 7, dropping sharply to 12% at pH 3 and 30% at pH 9.",
         [("The enzyme reached maximum activity at pH 3.", "reverse_logic", "pH 3 is the lowest rate (12%)."),
          ("Activity increased steadily as pH rose from 7 to 9.", "reverse_logic", "Activity dropped from 95% to 30%."),
          ("The enzyme performed identically at pH 5 and pH 7.", "misread_prompt", "48% vs 95%.")], 6),
        ("Desalination Energy by Technology", ["Thermal", "MED", "RO-Old", "RO-Modern"], [15.0, 9.5, 5.2, 2.8], "kWh / cubic meter",
         "Water engineers note that modern reverse osmosis (RO-Modern) cuts energy intensity dramatically compared with legacy thermal desalination.",
         "Modern reverse osmosis uses 2.8 kWh per cubic meter, less than one-fifth of thermal desalination's 15.0 kWh.",
         [("Thermal desalination is the most energy-efficient method at 2.8 kWh.", "reverse_logic", "Thermal is highest at 15.0 kWh."),
          ("RO-Modern consumes more energy than RO-Old.", "reverse_logic", "2.8 kWh is lower than 5.2 kWh."),
          ("MED uses more energy than legacy thermal desalination.", "reverse_logic", "9.5 is less than 15.0.")], 6),
        ("Microplastic Density by Ocean Depth", ["0 m", "500 m", "1000 m", "2000 m"], [14, 32, 21, 9], "Particles / m^3",
         "Oceanographers challenge the assumption that microplastics are most concentrated at the ocean surface, suggesting instead that mid-water depths accumulate higher densities.",
         "Particle density peaked at 32 particles/m^3 at 500 m depth, more than double the 14 particles/m^3 measured at the surface (0 m).",
         [("Microplastic density was highest at the 0 m surface layer.", "reverse_logic", "500 m (32) and 1000 m (21) both exceed 0 m (14)."),
          ("Density increased continuously all the way down to 2000 m.", "misread_prompt", "It fell from 32 at 500 m to 9 at 2000 m."),
          ("No microplastics were detected below 500 m.", "too_extreme", "Both 1000 m (21) and 2000 m (9) had particles.")], 7),
    ]
    for i, (title, cats, vals, ylabel, claim, ans, dists, band) in enumerate(rw_cases, 1):
        sk = f"sat-vis-rwq-{i:02d}"
        fig, ax = _new_fig(5.2, 3.0)
        bars = ax.bar(cats, vals, color=BLUE, width=0.55, edgecolor=INK, linewidth=0.8)
        for bar, v in zip(bars, vals, strict=True):
            ax.text(bar.get_x() + bar.get_width() / 2, v + max(vals) * 0.03, f"{v:g}",
                    ha="center", va="bottom", fontsize=8.5, fontweight="bold", color=INK)
        ax.set_ylim(0, max(vals) * 1.18)
        ax.set_ylabel(ylabel, fontweight="bold", color=INK)
        ax.set_title(title, fontsize=10, fontweight="bold", color=INK)
        img = _save_fig(fig, sk)

        prompt = "Which choice most effectively uses data from the graph to support the claim?"
        core = f"Directly verify the exact bar values in '{title}': {ans}"
        steps = f"1. Identify the claim's key comparison.\n2. Check each bar height in the chart to confirm: {ans}"
        qs.append(_make_mcq(sk, "rw", "command_evidence_quantitative", band, claim, prompt, ans, dists, core, steps, img))
    return qs


def main() -> None:
    questions = build_algebra() + build_adv_math() + build_psda() + build_geom() + build_rw_quant()
    assert len(questions) == 80, f"Expected 80, got {len(questions)}"
    report = validate_draft_batch(questions)
    assert not report.rejected, f"Rejected items: {report.rejected[:5]}"
    for q in report.passed:
        assert q.image_url and (ROOT / q.image_url).is_file(), f"Missing PNG: {q.image_url}"
    OUT_JSON.write_text(json.dumps(questions, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"VALIDATED & WROTE {len(questions)} visual Digital SAT questions to {OUT_JSON}")


if __name__ == "__main__":
    main()
