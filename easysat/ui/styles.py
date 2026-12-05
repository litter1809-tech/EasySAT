"""Bluebook-inspired UI styles, HTML/SVG sanitization, and exam tool widgets."""

from __future__ import annotations

import html
import re

import streamlit as st
import streamlit.components.v1 as components

_ALLOWED_INLINE_TAG_RE = re.compile(
    r"&lt;(/?)(u|em|strong)&gt;",
    flags=re.IGNORECASE,
)
_ALLOWED_BR_TAG_RE = re.compile(
    r"&lt;br\s*(/?)&gt;",
    flags=re.IGNORECASE,
)

_DANGEROUS_SVG_BLOCK_RE = re.compile(
    r"<(script|foreignobject|iframe|object|embed)\b[^>]*>.*?</\1\s*>|"
    r"<(script|foreignobject|iframe|object|embed)\b[^>]*/?>",
    flags=re.IGNORECASE | re.DOTALL,
)
_EVENT_HANDLER_ATTR_RE = re.compile(
    r"""(?:^|[\s/])on[a-z0-9_-]*\s*=\s*(?:"[^"]*"|'[^']*'|[^\s/>]+)""",
    flags=re.IGNORECASE,
)
_UNSAFE_URI_TOKEN_RE = re.compile(
    r"(?:j\s*a\s*v\s*a\s*s\s*c\s*r\s*i\s*p\s*t|"
    r"v\s*b\s*s\s*c\s*r\s*i\s*p\s*t|"
    r"d\s*a\s*t\s*a)\s*:",
    flags=re.IGNORECASE,
)
_ANY_URI_ATTR_RE = re.compile(
    r"""\s+(?:xlink:)?(?:href|src)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s/>]+))""",
    flags=re.IGNORECASE,
)

DESMOS_CB_TESTING_URL = "https://www.desmos.com/testing/cb-sat-ap/graphing"
DESMOS_FALLBACK_URL = "https://www.desmos.com/calculator"


def inject_exam_css() -> None:
    """Inject Bluebook-inspired high-contrast exam CSS into the Streamlit page."""
    st.markdown(
        """
        <style>
        .block-container {
            padding-top: 1.5rem;
            padding-bottom: 2.5rem;
            max-width: 1120px;
        }
        .easysat-card {
            background-color: #FFFFFF;
            border: 1px solid #CBD5E1;
            border-radius: 10px;
            padding: 1.25rem 1.4rem;
            margin-bottom: 1rem;
            box-shadow: 0 1px 2px rgba(15, 23, 42, 0.05);
        }
        .easysat-stimulus {
            background-color: #FFFFFF;
            border-left: 4px solid #1E3A5F;
            padding: 0.9rem 1.15rem;
            line-height: 1.65;
            font-size: 1.01rem;
            color: #0F172A;
        }
        .easysat-stimulus u {
            text-decoration: underline;
            text-underline-offset: 3px;
            text-decoration-thickness: 1.5px;
        }
        .easysat-svg {
            display: flex;
            justify-content: center;
            padding: 0.75rem 0;
        }
        .easysat-svg svg {
            max-width: 100%;
            height: auto;
        }
        .easysat-badge {
            display: inline-block;
            padding: 0.2rem 0.55rem;
            border-radius: 999px;
            font-size: 0.8rem;
            font-weight: 600;
            background-color: #E2E8F0;
            color: #1E3A5F;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def sanitize_stimulus_html(text: str) -> str:
    """Escape HTML, then restore strictly plain <u>, <em>, <strong>, and <br> tags."""
    if not text:
        return ""
    escaped = html.escape(text, quote=False)
    restored = _ALLOWED_INLINE_TAG_RE.sub(
        lambda m: f"<{m.group(1)}{m.group(2).lower()}>",
        escaped,
    )
    return _ALLOWED_BR_TAG_RE.sub(
        lambda m: "<br/>" if m.group(1) else "<br>",
        restored,
    )


def _strip_unsafe_uri_attr(match: re.Match[str]) -> str:
    raw_val = match.group(1) or match.group(2) or match.group(3) or ""
    decoded = html.unescape(raw_val)
    compact = re.sub(r"[\x00-\x20]+", "", decoded)
    if re.search(r"(?:javascript|vbscript|data):", compact, flags=re.IGNORECASE):
        return ""
    return match.group(0)


def sanitize_svg(svg_markup: str) -> str:
    """Strip scripts, foreignObject/iframe tags, on* handlers, and unsafe URI schemes."""
    if not svg_markup:
        return ""
    clean = svg_markup
    while True:
        next_clean = _DANGEROUS_SVG_BLOCK_RE.sub("", clean)
        if next_clean == clean:
            break
        clean = next_clean
    clean = _EVENT_HANDLER_ATTR_RE.sub(" ", clean)
    clean = _ANY_URI_ATTR_RE.sub(_strip_unsafe_uri_attr, clean)
    clean = _UNSAFE_URI_TOKEN_RE.sub("", clean)
    return clean.strip()


def render_svg(svg_markup: str) -> None:
    """Render sanitized inline SVG diagram markup safely."""
    clean = sanitize_svg(svg_markup)
    if not clean or "<svg" not in clean.lower():
        return
    st.html(f'<div class="easysat-svg">{clean}</div>')


def render_desmos_drawer(key_prefix: str = "") -> None:
    """Render a collapsible Desmos Graphing Calculator drawer with fallback link."""
    with st.expander("Desmos Graphing Calculator", expanded=False):
        use_fallback = st.toggle(
            "Use standard Desmos embed fallback",
            value=False,
            key=f"{key_prefix}desmos_fallback",
        )
        embed_url = DESMOS_FALLBACK_URL if use_fallback else DESMOS_CB_TESTING_URL
        components.iframe(embed_url, height=460, scrolling=True)
        st.link_button("Open Desmos in New Tab", DESMOS_FALLBACK_URL)
        st.caption(
            "If the official College Board testing embed is blocked by your browser or network, "
            "toggle the fallback embed above or open Desmos in a new tab."
        )


def render_math_reference_sheet() -> None:
    """Render the official Digital SAT Math Reference Sheet inside an expander."""
    with st.expander("SAT Math Reference Sheet", expanded=False):
        col_left, col_right = st.columns(2)
        with col_left:
            st.markdown(
                """
**Plane Geometry**
- Circle: $A = \\pi r^2$, $\\;C = 2\\pi r$
- Rectangle: $A = lw$
- Triangle: $A = \\frac{1}{2}bh$
- Pythagorean Theorem: $c^2 = a^2 + b^2$

**Special Right Triangles**
- $30^\\circ\\text{--}60^\\circ\\text{--}90^\\circ$: sides $x,\\; x\\sqrt{3},\\; 2x$
- $45^\\circ\\text{--}45^\\circ\\text{--}90^\\circ$: sides $s,\\; s,\\; s\\sqrt{2}$
"""
            )
        with col_right:
            st.markdown(
                """
**Solid Volumes**
- Rectangular Prism: $V = lwh$
- Cylinder: $V = \\pi r^2 h$
- Sphere: $V = \\frac{4}{3}\\pi r^3$
- Cone: $V = \\frac{1}{3}\\pi r^2 h$
- Pyramid: $V = \\frac{1}{3}lwh$

**Angle & Circle Facts**
- Circle arc: $360^\\circ = 2\\pi\\text{ rad}$; Triangle angle sum: $180^\\circ$
"""
            )


def render_countdown_timer(remaining_seconds: int) -> None:
    """Render a lightweight client-side JS countdown widget initialized from UTC seconds."""
    initial = max(0, int(remaining_seconds))
    widget_id = f"easysat-timer-{initial}"
    components.html(
        f"""
        <div id="{widget_id}" style="
            font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
            font-size: 1rem;
            font-weight: 700;
            padding: 0.45rem 0.85rem;
            border-radius: 8px;
            display: inline-block;
            border: 1px solid #CBD5E1;
            background: {'#FEE2E2' if initial <= 300 else '#EFF6FF'};
            color: {'#991B1B' if initial <= 300 else '#1E3A5F'};
        "></div>
        <script>
        (function() {{
            let rem = {initial};
            const el = document.getElementById("{widget_id}");
            function render() {{
                const mins = Math.floor(rem / 60);
                const secs = rem % 60;
                const mm = String(mins).padStart(2, "0");
                const ss = String(secs).padStart(2, "0");
                if (rem <= 0) {{
                    el.style.background = "#FEE2E2";
                    el.style.color = "#991B1B";
                    el.textContent = "Time Remaining: 00:00 (Expired)";
                }} else {{
                    if (rem <= 300) {{
                        el.style.background = "#FEE2E2";
                        el.style.color = "#991B1B";
                    }}
                    el.textContent = "Time Remaining: " + mm + ":" + ss;
                }}
            }}
            render();
            if (rem > 0) {{
                const timer = setInterval(function() {{
                    rem = Math.max(0, rem - 1);
                    render();
                    if (rem <= 0) clearInterval(timer);
                }}, 1000);
            }}
        }})();
        </script>
        """,
        height=48,
    )
