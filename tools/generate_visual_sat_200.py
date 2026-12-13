"""Generate 200 hard (Band 6-7, 8.5/10-10/10) deterministic matplotlib Digital SAT diagram questions."""

from __future__ import annotations

import hashlib
import json
import math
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

from easysat.taxonomy import domain_for_subskill
from tools.content_pipeline.validator import validate_draft_batch

OUT_JSON = ROOT / "content" / "seed" / "visual_sat_200_b67.json"

INK = "#0F172A"
BLUE = "#2563EB"
RED = "#DC2626"
GREEN = "#16A34A"
AMBER = "#D97706"
MUTED = "#64748B"


def _det_uuid4(seed_key: str) -> str:
    raw = bytearray(hashlib.sha256(f"easysat-vis2:{seed_key}".encode()).digest()[:16])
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
    rel = Path("assets") / "diagrams" / "sat2" / f"{seed_key}.png"
    full = ROOT / rel
    if full.is_file() and full.stat().st_size > 1000:
        plt.close(fig)
        return rel.as_posix()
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
    distractors: list[tuple[str, str, str]],
    expl_core: str,
    expl_steps: str,
    image_rel: str,
    desmos_tip: str | None = None,
) -> dict:
    assert band in (6, 7)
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
        "target_seconds": 95 if section == "math" else 80,
        "blueprint_tag": f"vis2_{sub_skill}",
        "status": "active",
    }


def _pick3_tuples(ans: str, cands: list[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
    seen = {ans}
    out = []
    for txt, tt, ww in cands:
        if txt not in seen:
            seen.add(txt)
            out.append((txt, tt, ww))
        if len(out) == 3:
            break
    assert len(out) == 3, f"Need 3 distinct distractors for {ans}, got {out}"
    return out


# ---------------------------------------------------------------------------
# 1. Algebra (40): Linear Inequalities (20) + Perpendicular Lines (20)
# ---------------------------------------------------------------------------
def build_algebra() -> list[dict]:
    qs: list[dict] = []
    # 20 shaded linear inequality systems: y >= m1 x + b1 and y <= m2 x + b2
    ineq_cases = [
        (1, -2, -1, 4, 6), (2, -3, -1, 5, 6), (1, -1, -2, 6, 6), (0.5, -2, -1, 3, 6),
        (1, 0, -1, 6, 6), (2, -4, -0.5, 4, 7), (1, -3, -2, 5, 7), (1.5, -2, -1, 4, 7),
        (2, -1, -1, 6, 6), (0.5, -1, -2, 5, 6), (1, -4, -1, 2, 6), (3, -5, -1, 4, 7),
        (1, 1, -2, 7, 7), (2, -2, -2, 6, 6), (0.5, 0, -1.5, 6, 7), (1.5, -3, -0.5, 5, 7),
        (2, -5, -1, 3, 6), (1, -2, -3, 6, 7), (0.5, -3, -1, 4, 6), (2, 0, -1, 8, 7),
    ]
    for i, (m1, b1, m2, b2, band) in enumerate(ineq_cases, 1):
        sk = f"sat2-alg-ineq-{i:02d}"
        fig, ax = _new_fig()
        xs = np.linspace(-4, 6, 200)
        y1 = m1 * xs + b1
        y2 = m2 * xs + b2
        ax.plot(xs, y1, color=BLUE, linewidth=2.2, label=f"y = {m1:g}x {'+' if b1 >= 0 else '-'} {abs(b1):g}")
        ax.plot(xs, y2, color=RED, linewidth=2.2, label=f"y = {m2:g}x {'+' if b2 >= 0 else '-'} {abs(b2):g}")
        ax.fill_between(xs, y1, y2, where=(y2 >= y1), color=BLUE, alpha=0.18, label="Solution Region")
        ax.axhline(0, color=INK, linewidth=0.9)
        ax.axvline(0, color=INK, linewidth=0.9)
        ax.set_xlim(-4, 6)
        ax.set_ylim(-6, 9)
        ax.set_xlabel("x", fontweight="bold")
        ax.set_ylabel("y", fontweight="bold")
        ax.set_title("System of Linear Inequalities", fontsize=10, fontweight="bold", color=INK)
        ax.legend(frameon=False, fontsize=8)
        img = _save_fig(fig, sk)

        def s_eq(m: float, b: float, op: str) -> str:
            return f"y {op} {m:g}x {'+' if b >= 0 else '-'} {abs(b):g}"

        ans = f"${s_eq(m1, b1, '\\ge')}$ and ${s_eq(m2, b2, '\\le')}$"
        dists = [
            (f"${s_eq(m1, b1, '\\le')}$ and ${s_eq(m2, b2, '\\ge')}$", "reverse_logic", "Reverses both inequality signs, shading outside the region."),
            (f"${s_eq(m1, b1, '\\ge')}$ and ${s_eq(m2, b2, '\\ge')}$", "sign_error", "Shades above both lines instead of below the red line."),
            (f"${s_eq(m1, b1, '\\le')}$ and ${s_eq(m2, b2, '\\le')}$", "sign_error", "Shades below both lines instead of above the blue line."),
        ]
        prompt = f"The shaded region in System {i} above (including both solid boundary lines) represents the solution set to which system of inequalities?"
        core = f"The shaded region lies ABOVE the blue line (${s_eq(m1, b1, '\\ge')}$) and BELOW the red line (${s_eq(m2, b2, '\\le')}$)."
        steps = f"1. Solid lines mean $\\ge$ or $\\le$.\n2. Shading above blue gives ${s_eq(m1, b1, '\\ge')}$.\n3. Shading below red gives ${s_eq(m2, b2, '\\le')}$."
        qs.append(_make_mcq(sk, "math", "linear_inequalities", band, "", prompt, ans, dists, core, steps, img,
                            desmos_tip="Test a point inside the shaded region (like (0, 0) if inside) against each choice."))

    # 20 perpendicular line graphs -> find y-intercept of perpendicular line through (x0, y0)
    perp_cases = [
        (2, 1, 4, 3, 6), (-2, 4, 2, 5, 6), (0.5, -1, 2, 6, 6), (-0.5, 3, 2, 1, 6),
        (4, -2, 4, 5, 7), (-4, 6, 4, 2, 7), (2, -3, 6, 1, 6), (-2, -1, 4, 7, 7),
        (0.5, 2, 4, 3, 6), (-0.5, -2, 2, 8, 7), (1, 3, 3, 4, 6), (-1, 5, 2, 1, 6),
        (2, 0, 2, 4, 6), (-2, 2, 6, 3, 7), (0.25, 1, 1, 7, 7), (-0.25, 4, 2, -1, 7),
        (5, -4, 5, 3, 7), (-5, 3, 5, 4, 7), (2, 5, 4, -1, 6), (-2, -3, 2, 9, 7),
    ]
    for i, (m, b, x0, y0, band) in enumerate(perp_cases, 1):
        sk = f"sat2-alg-perp-{i:02d}"
        m_perp = -1.0 / m
        b_perp = round(y0 - m_perp * x0, 2)
        fig, ax = _new_fig()
        xs = np.linspace(-2, 8, 120)
        ax.plot(xs, m * xs + b, color=BLUE, linewidth=2.2, label=f"Line L: y = {m:g}x {'+' if b >= 0 else '-'} {abs(b):g}")
        ax.scatter([x0], [y0], color=RED, zorder=5, s=42)
        ax.annotate(f"P({x0}, {y0})", (x0, y0), textcoords="offset points", xytext=(7, 6), fontsize=8.5, fontweight="bold", color=RED)
        ax.axhline(0, color=INK, linewidth=0.9)
        ax.axvline(0, color=INK, linewidth=0.9)
        ax.set_xlim(-2, 8)
        ax.set_ylim(-6, 12)
        ax.set_xlabel("x", fontweight="bold")
        ax.set_ylabel("y", fontweight="bold")
        ax.set_title("Line L and Point P in the xy-plane", fontsize=10, fontweight="bold", color=INK)
        ax.legend(frameon=False, fontsize=8.5)
        img = _save_fig(fig, sk)

        ans = f"{b_perp:g}"
        dists = _pick3_tuples(ans, [
            (f"{round(y0 - m * x0, 2):g}", "formula_misuse", "Uses the parallel slope instead of the negative reciprocal."),
            (f"{round(y0 + m_perp * x0, 2):g}", "sign_error", "Uses +1/m instead of -1/m for the perpendicular slope."),
            (f"{b:g}", "copied_constant", "Copies the y-intercept of Line L."),
            (f"{round(b_perp + 2, 2):g}", "arithmetic", "Arithmetic slip when solving for b."),
            (f"{round(b_perp - 2, 2):g}", "arithmetic", "Arithmetic slip when solving for b."),
        ])
        prompt = f"Line $M$ is perpendicular to Line $L$ ($y = {m:g}x {'+' if b >= 0 else '-'} {abs(b):g}$) shown above and passes through point $P({x0}, {y0})$. What is the $y$-intercept of Line $M$?"
        core = f"Perpendicular slope is $m_\\perp = -1/{m:g} = {m_perp:g}$; substituting $({x0}, {y0})$ gives $b = {y0} - ({m_perp:g})({x0}) = {b_perp:g}$."
        steps = f"1. Negative reciprocal slope: $m_\\perp = {m_perp:g}$.\n2. Plug $P({x0}, {y0})$ into $y = {m_perp:g}x + b$.\n3. Solve $b = {b_perp:g}$."
        qs.append(_make_mcq(sk, "math", "linear_eq_two_var", band, "", prompt, ans, dists, core, steps, img,
                            desmos_tip="Graph $y = m_\\perp(x - x_0) + y_0$ in Desmos and read the y-intercept."))
    return qs


# ---------------------------------------------------------------------------
# 2. Advanced Math (50): Cubics (20), Quad-Line (15), Shifted Exp (15)
# ---------------------------------------------------------------------------
def build_adv_math() -> list[dict]:
    qs: list[dict] = []
    # 20 Cubic factored graphs f(x) = a(x - r1)(x - r2)(x - r3) -> find f(0)
    cub_cases = [
        (1, -2, 1, 3, 6), (-1, -2, 1, 3, 6), (1, -3, -1, 2, 6), (2, -1, 1, 2, 6),
        (-1, -3, 1, 2, 6), (1, -2, -1, 4, 7), (-2, -1, 1, 2, 7), (1, -4, 1, 2, 6),
        (1, -1, 2, 3, 6), (-1, -1, 2, 3, 7), (2, -2, 1, 2, 7), (1, -3, 1, 3, 6),
        (-1, -2, 2, 3, 7), (1, -1, 1, 4, 6), (2, -1, 2, 3, 7), (-1, -4, -1, 1, 7),
        (1, -2, 2, 4, 7), (-2, -2, 1, 1, 7), (1, -3, -2, 1, 6), (-1, -3, -1, 2, 7),
    ]
    for i, (a, r1, r2, r3, band) in enumerate(cub_cases, 1):
        sk = f"sat2-adv-cub-{i:02d}"
        fig, ax = _new_fig()
        xs = np.linspace(r1 - 0.8, r3 + 0.8, 250)
        ys = a * (xs - r1) * (xs - r2) * (xs - r3)
        y0 = a * (-r1) * (-r2) * (-r3)
        ax.plot(xs, ys, color=BLUE, linewidth=2.3)
        ax.axhline(0, color=INK, linewidth=0.9)
        ax.axvline(0, color=INK, linewidth=0.9)
        ax.scatter([r1, r2, r3], [0, 0, 0], color=RED, zorder=5, s=36)
        ax.set_xlabel("x", fontweight="bold")
        ax.set_ylabel("f(x)", fontweight="bold")
        ax.set_title("Cubic Polynomial Function f(x)", fontsize=10, fontweight="bold", color=INK)
        img = _save_fig(fig, sk)

        ans = f"{y0}"
        dists = _pick3_tuples(ans, [
            (f"{-y0}", "sign_error", "Flips the sign when multiplying three negative roots."),
            (f"{a * (r1 + r2 + r3)}", "formula_misuse", "Adds the roots instead of multiplying them."),
            (f"{y0 // a if a != 1 else y0 + 4}", "copied_constant", "Forgets the leading coefficient a."),
            (f"{y0 + 2}", "arithmetic", "Arithmetic slip in evaluating f(0)."),
            (f"{y0 - 2}", "arithmetic", "Arithmetic slip in evaluating f(0)."),
        ])
        prompt = f"The cubic polynomial $f(x) = {a}(x - ({r1}))(x - ({r2}))(x - ({r3}))$ is graphed above with $x$-intercepts at ${r1}, {r2}, {r3}$. What is the value of $f(0)$?"
        core = f"Evaluate $f(0) = {a}({-r1})({-r2})({-r3}) = {y0}$."
        steps = f"1. Substitute $x = 0$ into each factor: $({-r1})({-r2})({-r3}) = {-r1 * r2 * r3}$.\n2. Multiply by $a = {a}$ to get ${y0}$."
        qs.append(_make_mcq(sk, "math", "nonlinear_functions", band, "", prompt, ans, dists, core, steps, img))

    # 15 Quadratic-Line intersections -> sum of x-coordinates of intersections
    ql_cases = [
        (1, 3, 6), (-1, 4, 6), (0, 5, 6), (-2, 3, 6), (2, 6, 7),
        (-3, 2, 7), (1, 5, 6), (-2, 4, 6), (-1, 6, 7), (2, 5, 6),
        (-4, 1, 7), (0, 4, 6), (-3, 5, 7), (1, 6, 7), (-2, 6, 7),
    ]
    for i, (x1, x2, band) in enumerate(ql_cases, 1):
        sk = f"sat2-adv-ql-{i:02d}"
        # y = x^2 and y = (x1 + x2)x - x1*x2 intersect at x1 and x2
        m_l = x1 + x2
        b_l = -x1 * x2
        fig, ax = _new_fig()
        xs = np.linspace(min(x1, 0) - 1.5, max(x2, 0) + 1.5, 250)
        ax.plot(xs, xs ** 2, color=BLUE, linewidth=2.2, label="y = x^2")
        ax.plot(xs, m_l * xs + b_l, color=RED, linewidth=2.2, label=f"y = {m_l}x {'+' if b_l >= 0 else '-'} {abs(b_l)}")
        ax.scatter([x1, x2], [x1 ** 2, x2 ** 2], color=INK, zorder=5, s=36)
        ax.set_xlabel("x", fontweight="bold")
        ax.set_ylabel("y", fontweight="bold")
        ax.set_title("Quadratic-Linear System", fontsize=10, fontweight="bold", color=INK)
        ax.legend(frameon=False, fontsize=8.5)
        img = _save_fig(fig, sk)

        s_x = x1 + x2
        ans = f"{s_x}"
        dists = _pick3_tuples(ans, [
            (f"{-s_x}", "sign_error", "Uses -m instead of +m for the sum of solutions."),
            (f"{x1 * x2}", "solved_wrong_target", "Computes the product of the x-coordinates instead of the sum."),
            (f"{abs(x2 - x1)}", "formula_misuse", "Computes the difference between x-coordinates."),
            (f"{s_x + 2}", "arithmetic", "Misreads one of the intersection coordinates."),
        ])
        prompt = f"The parabola $y = x^2$ and the line $y = {m_l}x {'+' if b_l >= 0 else '-'} {abs(b_l)}$ intersect at two points as shown above. What is the sum of the $x$-coordinates of the two intersection points?"
        core = f"Setting $x^2 = {m_l}x {'+' if b_l >= 0 else '-'} {abs(b_l)}$ gives $x^2 - {m_l}x {'+' if -b_l >= 0 else '-'} {abs(b_l)} = 0$, whose solutions sum to ${s_x}$."
        steps = f"1. Equate $x^2 = {m_l}x {'+' if b_l >= 0 else '-'} {abs(b_l)}$.\n2. Factor $(x - ({x1}))(x - ({x2})) = 0$.\n3. Sum ${x1} + {x2} = {s_x}$."
        qs.append(_make_mcq(sk, "math", "nonlinear_eq_systems", band, "", prompt, ans, dists, core, steps, img,
                            desmos_tip="Click both intersection dots in Desmos and add their x-values."))

    # 15 Shifted exponential y = a * 2^x + c -> find asymptote c and f(2)
    sexp_cases = [
        (2, -3, 6), (3, -5, 6), (4, -2, 6), (1, 4, 6), (2, 5, 6),
        (5, -6, 7), (3, 2, 6), (4, -7, 7), (2, -8, 7), (6, -4, 7),
        (1, -5, 6), (3, -9, 7), (5, 3, 7), (2, 6, 6), (4, -10, 7),
    ]
    for i, (a, c_shift, band) in enumerate(sexp_cases, 1):
        sk = f"sat2-adv-sexp-{i:02d}"
        fig, ax = _new_fig()
        xs = np.linspace(-2.5, 2.5, 200)
        ys = a * (2.0 ** xs) + c_shift
        ax.plot(xs, ys, color=BLUE, linewidth=2.3)
        ax.axhline(c_shift, color=RED, linestyle="--", linewidth=1.4, label=f"Asymptote y = {c_shift}")
        ax.scatter([0], [a + c_shift], color=INK, zorder=5, s=36)
        ax.annotate(f"(0, {a + c_shift})", (0, a + c_shift), textcoords="offset points", xytext=(7, 5), fontsize=8.5, fontweight="bold")
        ax.set_xlabel("x", fontweight="bold")
        ax.set_ylabel("f(x)", fontweight="bold")
        ax.set_title("Shifted Exponential Function", fontsize=10, fontweight="bold", color=INK)
        ax.legend(frameon=False, fontsize=8.5)
        img = _save_fig(fig, sk)

        f2 = a * 4 + c_shift
        ans = f"{f2}"
        dists = _pick3_tuples(ans, [
            (f"{a * 4}", "copied_constant", "Forgets to add the vertical shift c."),
            (f"{a * 2 + c_shift}", "solved_wrong_target", "Computes f(1) instead of f(2)."),
            (f"{(a + c_shift) * 4}", "formula_misuse", "Multiplies the entire y-intercept by 4 instead of only a."),
            (f"{f2 + 2}", "arithmetic", "Arithmetic slip."),
        ])
        prompt = f"The exponential function $f(x) = a(2)^x + c$ graphed above has horizontal asymptote $y = {c_shift}$ and $y$-intercept $(0, {a + c_shift})$. What is the value of $f(2)$?"
        core = f"With $c = {c_shift}$ and $a + c = {a + c_shift}$, we get $a = {a}$, so $f(2) = {a}(4) + ({c_shift}) = {f2}$."
        steps = f"1. Read $c = {c_shift}$ from the asymptote.\n2. Solve $a + ({c_shift}) = {a + c_shift} \\implies a = {a}$.\n3. Evaluate $f(2) = {a}(2^2) + ({c_shift}) = {f2}$."
        qs.append(_make_mcq(sk, "math", "nonlinear_functions", band, "", prompt, ans, dists, core, steps, img))
    return qs


# ---------------------------------------------------------------------------
# 3. PSDA (40): Frequency Histograms (20) + Conditional Probability Bars (20)
# ---------------------------------------------------------------------------
def build_psda() -> list[dict]:
    qs: list[dict] = []
    # 20 frequency histograms -> exact median interval
    hist_cases = [
        ([2, 5, 10, 6, 2], "20-29", 6), ([1, 3, 4, 9, 8], "30-39", 6), ([9, 8, 4, 2, 2], "10-19", 6),
        ([3, 6, 12, 3, 1], "20-29", 6), ([2, 2, 6, 10, 5], "30-39", 6), ([10, 7, 5, 2, 1], "10-19", 7),
        ([1, 4, 8, 8, 4], "20-29", 7), ([4, 7, 5, 5, 4], "20-29", 6), ([2, 3, 5, 8, 7], "30-39", 7),
        ([6, 8, 6, 3, 2], "10-19", 7), ([1, 2, 3, 9, 10], "30-39", 6), ([8, 6, 5, 4, 2], "10-19", 6),
        ([2, 6, 9, 5, 3], "20-29", 6), ([3, 3, 4, 11, 4], "30-39", 7), ([5, 9, 6, 3, 2], "10-19", 7),
        ([1, 5, 11, 6, 2], "20-29", 6), ([2, 4, 5, 7, 7], "30-39", 7), ([7, 7, 5, 4, 2], "10-19", 7),
        ([3, 5, 9, 6, 2], "20-29", 6), ([1, 3, 6, 10, 5], "30-39", 7),
    ]
    bins = ["0-9", "10-19", "20-29", "30-39", "40-49"]
    for i, (counts, ans_bin, band) in enumerate(hist_cases, 1):
        sk = f"sat2-psda-hist-{i:02d}"
        fig, ax = _new_fig()
        bars = ax.bar(bins, counts, color=BLUE, edgecolor=INK, width=0.85)
        for b_rect, c in zip(bars, counts, strict=True):
            ax.text(b_rect.get_x() + b_rect.get_width() / 2, c + 0.3, str(c), ha="center", fontsize=8.5, fontweight="bold", color=INK)
        ax.set_ylim(0, max(counts) + 2.5)
        ax.set_xlabel("Score Interval", fontweight="bold")
        ax.set_ylabel("Frequency", fontweight="bold")
        ax.set_title(f"Frequency Histogram (n = {sum(counts)}, Sample {i})", fontsize=10, fontweight="bold", color=INK)
        img = _save_fig(fig, sk)

        n_tot = sum(counts)
        med_pos = (n_tot + 1) // 2
        dists = _pick3_tuples(ans_bin, [
            (b_lbl, "misread_prompt", f"Cumulative count does not contain the {med_pos}th ordered value.")
            for b_lbl in bins if b_lbl != ans_bin
        ])
        prompt = f"The histogram above (Sample {i}) displays {n_tot} test scores grouped into five intervals. Which interval contains the median score?"
        core = f"With $n = {n_tot}$, the median is the {med_pos}th ordered value, which falls in interval {ans_bin}."
        steps = f"1. Total count $n = {n_tot}$, so median position is ({n_tot} + 1)/2 = {med_pos}.\n2. Sum bar heights from left until reaching {med_pos}: interval {ans_bin}."
        qs.append(_make_mcq(sk, "math", "one_var_data", band, "", prompt, ans_bin, dists, core, steps, img))

    # 20 grouped bar charts -> conditional probability P(Pass | Group A)
    cond_cases = [
        (12, 8, 15, 5, 6), (18, 6, 10, 10, 6), (15, 10, 12, 8, 6), (21, 9, 14, 6, 6),
        (16, 4, 12, 12, 6), (9, 11, 16, 4, 7), (14, 6, 18, 12, 7), (24, 6, 15, 15, 6),
        (10, 15, 20, 5, 7), (18, 12, 14, 16, 7), (20, 5, 10, 15, 6), (12, 18, 18, 12, 7),
        (27, 3, 15, 5, 6), (15, 5, 10, 20, 6), (8, 12, 16, 14, 7), (22, 8, 12, 18, 7),
        (16, 9, 20, 5, 6), (14, 11, 18, 7, 7), (25, 5, 12, 8, 6), (18, 7, 15, 10, 7),
    ]
    for i, (a_yes, a_no, b_yes, b_no, band) in enumerate(cond_cases, 1):
        sk = f"sat2-psda-cond-{i:02d}"
        fig, ax = _new_fig()
        x = np.arange(2)
        w = 0.34
        b1 = ax.bar(x - w / 2, [a_yes, b_yes], w, label="Yes", color=BLUE, edgecolor=INK)
        b2 = ax.bar(x + w / 2, [a_no, b_no], w, label="No", color=RED, edgecolor=INK)
        for rect in list(b1) + list(b2):
            h = int(rect.get_height())
            ax.text(rect.get_x() + rect.get_width() / 2, h + 0.5, str(h), ha="center", fontsize=8.5, fontweight="bold", color=INK)
        ax.set_xticks(x)
        ax.set_xticklabels(["Group A", "Group B"])
        ax.set_ylim(0, max(a_yes, a_no, b_yes, b_no) + 5)
        ax.set_ylabel("Number of Participants", fontweight="bold")
        ax.set_title(f"Survey Responses by Group (Study {i})", fontsize=10, fontweight="bold", color=INK)
        ax.legend(frameon=False, fontsize=8.5)
        img = _save_fig(fig, sk)

        a_tot = a_yes + a_no
        tot = a_tot + b_yes + b_no
        pct = round(100.0 * a_yes / a_tot, 1)
        ans = f"{pct:g}%"
        dists = _pick3_tuples(ans, [
            (f"{round(100.0 * a_yes / tot, 1):g}%", "misread_prompt", "Divides by the grand total instead of the Group A total."),
            (f"{round(100.0 * a_yes / (a_yes + b_yes), 1):g}%", "reverse_logic", "Computes P(Group A | Yes) instead of P(Yes | Group A)."),
            (f"{round(100.0 * a_no / a_tot, 1):g}%", "solved_wrong_target", "Computes the No percentage instead of Yes."),
            (f"{round(pct + 5, 1):g}%", "arithmetic", "Arithmetic slip."),
        ])
        prompt = f"In Study {i} shown above, if one participant is selected at random from Group A, what is the probability (as a percent) that the participant answered Yes?"
        core = f"Conditioned on Group A (total {a_tot}), {a_yes} answered Yes: ${a_yes}/{a_tot} = {pct:g}\\%$."
        steps = f"1. Group A total = ${a_yes} + {a_no} = {a_tot}$.\n2. $P(\\text{{Yes}} \\mid \\text{{Group A}}) = {a_yes}/{a_tot} = {pct:g}\\%$."
        qs.append(_make_mcq(sk, "math", "probability", band, "", prompt, ans, dists, core, steps, img))
    return qs


# ---------------------------------------------------------------------------
# 4. Geometry & Trig (40): Similar Triangles (20) + Circle Sectors (20)
# ---------------------------------------------------------------------------
def build_geom() -> list[dict]:
    qs: list[dict] = []
    # 20 similar triangles (DE || BC) -> solve for BC given AD, DB, DE
    sim_cases = [
        (4, 4, 5, 6), (3, 6, 4, 6), (5, 5, 6, 6), (4, 8, 3, 6), (6, 3, 8, 6),
        (2, 6, 5, 7), (4, 6, 6, 7), (3, 9, 5, 7), (5, 10, 4, 6), (6, 6, 7, 6),
        (8, 4, 10, 7), (3, 3, 9, 6), (2, 8, 4, 7), (5, 15, 3, 7), (4, 12, 5, 7),
        (6, 9, 8, 7), (9, 3, 12, 7), (3, 12, 4, 7), (4, 4, 11, 6), (5, 5, 9, 6),
    ]
    for i, (ad, db, de, band) in enumerate(sim_cases, 1):
        sk = f"sat2-geo-sim-{i:02d}"
        ab = ad + db
        bc = de * ab / ad
        fig, ax = _new_fig(4.6, 3.3)
        ax.grid(False)
        for sp in ("left", "bottom"):
            ax.spines[sp].set_visible(False)
        ax.set_xticks([])
        ax.set_yticks([])
        # Draw big triangle ABC with A at top (2, 3), B at (0, 0), C at (4, 0)
        frac = ad / ab
        dx1, dy1 = 2 - 2 * frac, 3 - 3 * frac
        dx2, dy2 = 2 + 2 * frac, 3 - 3 * frac
        ax.plot([2, 0, 4, 2], [3, 0, 0, 3], color=INK, linewidth=2.2)
        ax.plot([dx1, dx2], [dy1, dy2], color=BLUE, linewidth=2.2)
        ax.text(2, 3.15, "A", ha="center", fontweight="bold", fontsize=10)
        ax.text(-0.2, -0.2, "B", ha="center", fontweight="bold", fontsize=10)
        ax.text(4.2, -0.2, "C", ha="center", fontweight="bold", fontsize=10)
        ax.text(dx1 - 0.28, dy1, "D", fontweight="bold", fontsize=9.5, color=BLUE)
        ax.text(dx2 + 0.12, dy2, "E", fontweight="bold", fontsize=9.5, color=BLUE)
        ax.text((2 + dx1) / 2 - 0.35, (3 + dy1) / 2, f"{ad}", fontweight="bold", color=RED, fontsize=9.5)
        ax.text(dx1 / 2 - 0.35, dy1 / 2, f"{db}", fontweight="bold", color=RED, fontsize=9.5)
        ax.text(2, dy1 + 0.12, f"DE = {de}", ha="center", fontweight="bold", color=BLUE, fontsize=9.5)
        ax.text(2, -0.35, "BC = x", ha="center", fontweight="bold", color=RED, fontsize=10)
        ax.set_xlim(-0.6, 4.6)
        ax.set_ylim(-0.6, 3.5)
        ax.set_title("Similar Triangles (DE parallel to BC)", fontsize=9.5, fontweight="bold", color=INK)
        img = _save_fig(fig, sk)

        ans = f"{bc:g}"
        dists = _pick3_tuples(ans, [
            (f"{de * db / ad:g}", "formula_misuse", "Uses DB/AD instead of full side AB/AD."),
            (f"{de + db:g}", "formula_misuse", "Adds DB to DE instead of scaling proportionally."),
            (f"{bc / 2:g}", "arithmetic", "Halves the scale factor."),
            (f"{bc + 2:g}", "arithmetic", "Arithmetic slip."),
        ])
        prompt = f"In the figure above, segment $DE$ is parallel to $BC$, with $AD = {ad}$, $DB = {db}$, and $DE = {de}$. What is the length $x$ of segment $BC$?"
        core = f"By similarity $\\triangle ADE \\sim \\triangle ABC$, $BC/DE = AB/AD = ({ad}+{db})/{ad}$, giving $BC = {bc:g}$."
        steps = f"1. Full side $AB = AD + DB = {ad} + {db} = {ab}$.\n2. Scale factor $= {ab}/{ad} = {ab / ad:g}$.\n3. $BC = {de} \\times {ab / ad:g} = {bc:g}$."
        qs.append(_make_mcq(sk, "math", "lines_angles_triangles", band, "", prompt, ans, dists, core, steps, img))

    # 20 Circle sector area / arc length diagrams
    sec_cases = [
        (6, 60, "area", 6), (6, 90, "area", 6), (8, 90, "area", 6), (12, 30, "area", 6),
        (10, 72, "area", 7), (9, 120, "area", 6), (12, 60, "area", 6), (6, 120, "area", 6),
        (12, 150, "area", 7), (10, 144, "area", 7),
        (6, 60, "arc", 6), (9, 120, "arc", 6), (12, 45, "arc", 6), (8, 90, "arc", 6),
        (10, 72, "arc", 7), (15, 72, "arc", 7), (12, 120, "arc", 6), (18, 40, "arc", 7),
        (12, 150, "arc", 7), (9, 80, "arc", 7),
    ]
    for i, (rad, deg, mode, band) in enumerate(sec_cases, 1):
        sk = f"sat2-geo-sec-{i:02d}"
        fig, ax = _new_fig(4.2, 3.8)
        ax.grid(False)
        for sp in ("left", "bottom"):
            ax.spines[sp].set_visible(False)
        ax.set_xticks([])
        ax.set_yticks([])
        th_full = np.linspace(0, 2 * np.pi, 300)
        ax.plot(np.cos(th_full), np.sin(th_full), color=INK, linewidth=2.0)
        th_sec = np.linspace(0, math.radians(deg), 120)
        xs_s = np.concatenate([[0], np.cos(th_sec), [0]])
        ys_s = np.concatenate([[0], np.sin(th_sec), [0]])
        ax.fill(xs_s, ys_s, color=BLUE, alpha=0.25)
        ax.plot(xs_s, ys_s, color=BLUE, linewidth=2.0)
        ax.text(0.45, -0.14, f"r = {rad}", fontsize=10, fontweight="bold", color=INK)
        ax.text(0.22, 0.22, f"{deg} deg", fontsize=9.5, fontweight="bold", color=RED)
        ax.set_xlim(-1.25, 1.25)
        ax.set_ylim(-1.25, 1.25)
        ax.set_aspect("equal")
        ax.set_title("Shaded Circle Sector", fontsize=10, fontweight="bold", color=INK)
        img = _save_fig(fig, sk)

        frac = deg / 360.0
        if mode == "area":
            coef = round(frac * rad * rad, 2)
            ans = f"${coef:g}\\pi$"
            dists = _pick3_tuples(ans, [
                (f"${round(frac * 2 * rad, 2):g}\\pi$", "formula_misuse", "Computes arc length instead of sector area."),
                (f"${rad * rad}\\pi$", "copied_constant", "Gives the full circle area instead of the sector."),
                (f"${round(coef * 2, 2):g}\\pi$", "arithmetic", "Doubles the sector area."),
                (f"${round(coef / 2, 2):g}\\pi$", "arithmetic", "Halves the sector area."),
            ])
            prompt = f"The circle above has radius $r = {rad}$ and a shaded sector with central angle ${deg}^\\circ$. What is the area of the shaded sector?"
            core = f"Sector area $= ({deg}/360) \\pi ({rad}^2) = {coef:g}\\pi$."
            steps = f"1. Fraction of circle $= {deg}/360$.\n2. Multiply by $\\pi r^2 = {rad * rad}\\pi$ to get ${coef:g}\\pi$."
        else:
            coef = round(frac * 2 * rad, 2)
            ans = f"${coef:g}\\pi$"
            dists = _pick3_tuples(ans, [
                (f"${round(frac * rad * rad, 2):g}\\pi$", "formula_misuse", "Computes sector area instead of arc length."),
                (f"${2 * rad}\\pi$", "copied_constant", "Gives the full circumference instead of the arc."),
                (f"${round(coef / 2, 2):g}\\pi$", "formula_misuse", "Forgets the factor of 2 in 2*pi*r."),
                (f"${round(coef * 2, 2):g}\\pi$", "arithmetic", "Doubles the arc length."),
            ])
            prompt = f"The circle above has radius $r = {rad}$ and a shaded sector with central angle ${deg}^\\circ$. What is the length of the arc bounding the shaded sector?"
            core = f"Arc length $= ({deg}/360)(2\\pi \\cdot {rad}) = {coef:g}\\pi$."
            steps = f"1. Fraction of circle $= {deg}/360$.\n2. Multiply by circumference $2\\pi({rad}) = {2 * rad}\\pi$ to get ${coef:g}\\pi$."
        qs.append(_make_mcq(sk, "math", "circles", band, "", prompt, ans, dists, core, steps, img))
    return qs


# ---------------------------------------------------------------------------
# 5. Reading & Writing (30): Dual-Series Quantitative Command of Evidence (Band 6-7)
# ---------------------------------------------------------------------------
def build_rw_dual() -> list[dict]:
    qs: list[dict] = []
    # 30 dual-series line charts comparing Series A vs Series B across 4 periods
    topics = [
        ("EV vs Hybrid Sales", "Units (thousands)", "Electric Vehicles", "Hybrids", [20, 38, 65, 98], [45, 50, 54, 58], 6),
        ("Solar vs Coal Generation", "TWh", "Solar", "Coal", [15, 30, 52, 84], [90, 80, 68, 52], 6),
        ("Remote vs In-Office Hiring", "Job Postings (k)", "Remote", "In-Office", [12, 44, 52, 48], [88, 56, 48, 52], 6),
        ("Organic vs Conventional Yield", "Bushels/Acre", "Organic", "Conventional", [42, 48, 56, 62], [70, 71, 70, 72], 6),
        ("Urban vs Rural Broadband", "Access (%)", "Urban", "Rural", [82, 87, 92, 96], [48, 55, 66, 78], 6),
        ("Audiobook vs Print Revenue", "Index", "Audiobook", "Print", [10, 18, 29, 44], [80, 79, 77, 76], 6),
        ("Native vs Invasive Bees", "Colonies/km^2", "Native", "Invasive", [60, 52, 41, 28], [10, 22, 39, 58], 7),
        ("mRNA vs Traditional Vaccine Trial", "Efficacy (%)", "mRNA", "Traditional", [88, 91, 93, 94], [62, 65, 66, 68], 6),
        ("High-Speed Rail vs Short-Haul Air", "Passengers (M)", "Rail", "Air", [14, 24, 38, 52], [48, 42, 34, 26], 6),
        ("Battery Cost: LFP vs NMC", "Dollars/kWh", "LFP", "NMC", [160, 125, 95, 72], [210, 180, 155, 138], 7),
        ("Glacier Mass: Alpine vs Arctic", "Index", "Alpine", "Arctic", [100, 88, 74, 58], [100, 95, 89, 82], 7),
        ("Antibiotic Use: Clinic A vs B", "Doses/1000", "Clinic A", "Clinic B", [75, 60, 46, 32], [72, 70, 69, 68], 6),
        ("LED vs Fluorescent Efficiency", "Lumens/W", "LED", "Fluorescent", [80, 110, 145, 180], [75, 78, 80, 81], 6),
        ("Wheat vs Rice Drought Tolerance", "Survival (%)", "Wheat", "Rice", [84, 78, 72, 66], [82, 64, 42, 20], 7),
        ("Youth vs Senior Voter Turnout", "Turnout (%)", "Youth", "Senior", [38, 46, 52, 58], [72, 73, 74, 75], 6),
        ("Desalination vs Aquifer Supply", "Million m^3", "Desalination", "Aquifer", [12, 22, 36, 54], [95, 86, 74, 60], 7),
        ("AI Code Review vs Manual Latency", "Minutes", "AI-Assisted", "Manual", [42, 28, 18, 11], [45, 44, 46, 45], 6),
        ("Bike Lanes vs Car Commutes", "Trips (k/day)", "Bike", "Car", [18, 29, 44, 62], [120, 114, 106, 98], 6),
        ("Coral Cover: Protected vs Open", "Cover (%)", "Protected", "Open", [32, 36, 42, 49], [34, 28, 21, 15], 7),
        ("Wind vs Nuclear Capacity", "GW", "Wind", "Nuclear", [28, 46, 68, 94], [62, 62, 61, 60], 6),
        ("Cloud vs On-Prem Spend", "Billion USD", "Cloud", "On-Prem", [25, 45, 72, 105], [85, 80, 74, 68], 6),
        ("Telehealth vs Clinic Visits", "Visits (k)", "Telehealth", "Clinic", [8, 42, 38, 44], [92, 58, 66, 64], 7),
        ("Bioplastic vs PET Packaging", "Market Share (%)", "Bioplastic", "PET", [4, 9, 16, 26], [96, 91, 84, 74], 6),
        ("Tidal vs Geothermal Output", "GWh", "Tidal", "Geothermal", [6, 14, 26, 42], [40, 44, 48, 52], 7),
        ("E-Book vs Hardcover Library Loans", "Loans (k)", "E-Book", "Hardcover", [30, 48, 68, 86], [70, 64, 58, 54], 6),
        ("Heat Pump vs Furnace Installs", "Units (k)", "Heat Pump", "Furnace", [22, 38, 58, 82], [68, 60, 50, 40], 6),
        ("Satellite vs Fiber Latency", "ms", "Satellite", "Fiber", [68, 48, 34, 24], [14, 13, 12, 11], 7),
        ("Lab-Grown vs Mined Diamonds", "Share (%)", "Lab-Grown", "Mined", [8, 18, 34, 52], [92, 82, 66, 48], 6),
        ("Vertical vs Open-Field Lettuce", "kg / m^2", "Vertical", "Open-Field", [18, 28, 40, 56], [12, 12, 13, 13], 7),
        ("Autonomous vs Human Fleet Safety", "Incidents/M mi", "Autonomous", "Human", [4.8, 3.2, 2.1, 1.4], [3.6, 3.5, 3.6, 3.5], 7),
    ]
    years = ["2020", "2021", "2022", "2023"]
    for i, (title, ylabel, l1, l2, v1, v2, band) in enumerate(topics, 1):
        sk = f"sat2-rwq-dual-{i:02d}"
        fig, ax = _new_fig(5.2, 3.1)
        ax.plot(years, v1, color=BLUE, marker="o", linewidth=2.3, label=l1)
        ax.plot(years, v2, color=RED, marker="s", linestyle="--", linewidth=2.2, label=l2)
        ax.set_ylabel(ylabel, fontweight="bold", color=INK)
        ax.set_title(title, fontsize=10, fontweight="bold", color=INK)
        ax.legend(frameon=False, fontsize=8.5)
        img = _save_fig(fig, sk)

        d1 = v1[-1] - v1[0]
        d2 = v2[-1] - v2[0]
        dir1 = "increased" if d1 > 0 else "decreased"
        dir2 = "increased" if d2 > 0 else "decreased"
        claim = f"An analyst argues that between 2020 and 2023, {l1} experienced a much larger net shift in {ylabel.lower()} than {l2}."
        ans = f"From 2020 to 2023, {l1} {dir1} by {abs(d1):g} (from {v1[0]:g} to {v1[-1]:g}), whereas {l2} {dir2} by only {abs(d2):g}."
        dists = [
            (f"{l2} changed by a larger absolute amount than {l1} between 2020 and 2023.", "reverse_logic", f"|{d2:g}| is smaller than |{d1:g}|."),
            (f"Both {l1} and {l2} remained completely flat at {v1[0]:g} throughout all four years.", "misread_prompt", "Ignores the clear multi-year change shown."),
            (f"{l1} ended 2023 at {v2[-1]:g}, matching {l2}'s 2020 starting value of {v2[0]:g}.", "misread_prompt", "Confuses the two series endpoints."),
        ]
        prompt = "Which choice most effectively uses data from the graph to evaluate the analyst's argument?"
        core = f"Compare net changes (2023 minus 2020): {l1} changed by {d1:+g} vs {l2} by {d2:+g}."
        steps = f"1. {l1}: {v1[0]:g} to {v1[-1]:g} (net {d1:+g}).\n2. {l2}: {v2[0]:g} to {v2[-1]:g} (net {d2:+g})."
        qs.append(_make_mcq(sk, "rw", "command_evidence_quantitative", band, claim, prompt, ans, dists, core, steps, img))
    return qs


def main() -> None:
    questions = build_algebra() + build_adv_math() + build_psda() + build_geom() + build_rw_dual()
    assert len(questions) == 200, f"Expected 200, got {len(questions)}"
    report = validate_draft_batch(questions)
    assert not report.rejected, f"Rejected items: {report.rejected[:5]}"
    for q in report.passed:
        assert q.band in (6, 7), f"Expected band 6-7: {q.id}"
        assert q.image_url and (ROOT / q.image_url).is_file(), f"Missing PNG: {q.image_url}"
    OUT_JSON.write_text(json.dumps(questions, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"VALIDATED & WROTE {len(questions)} Band 6-7 visual Digital SAT questions to {OUT_JSON}")


if __name__ == "__main__":
    main()
