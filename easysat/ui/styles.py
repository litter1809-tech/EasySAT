"""Bluebook-inspired UI styles, HTML/SVG sanitization, and exam tool widgets."""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET

import streamlit as st

_ALLOWED_INLINE_TAG_RE = re.compile(
    r"&lt;(/?)(u|em|strong)&gt;",
    flags=re.IGNORECASE,
)
_ALLOWED_BR_TAG_RE = re.compile(
    r"&lt;br\s*(/?)&gt;",
    flags=re.IGNORECASE,
)

_SVG_NAMESPACE = "http://www.w3.org/2000/svg"
_DOCTYPE_OR_ENTITY_RE = re.compile(r"<!(?:DOCTYPE|ENTITY)\b", flags=re.IGNORECASE)
_URL_FUNC_RE = re.compile(r"url\s*\(", flags=re.IGNORECASE)
_SAFE_LOCAL_REF_RE = re.compile(r"none|url\(#[-A-Za-z0-9_]+\)")

_ALLOWED_SVG_TAGS = frozenset(
    {
        "svg",
        "g",
        "path",
        "line",
        "rect",
        "circle",
        "ellipse",
        "polygon",
        "polyline",
        "text",
        "tspan",
        "defs",
        "marker",
        "title",
        "desc",
    }
)
_ALLOWED_SVG_ATTRS = frozenset(
    {
        "viewBox",
        "width",
        "height",
        "preserveAspectRatio",
        "id",
        "class",
        "role",
        "aria-label",
        "aria-hidden",
        "focusable",
        "x",
        "y",
        "x1",
        "y1",
        "x2",
        "y2",
        "cx",
        "cy",
        "r",
        "rx",
        "ry",
        "d",
        "points",
        "dx",
        "dy",
        "transform",
        "fill",
        "fill-opacity",
        "fill-rule",
        "stroke",
        "stroke-width",
        "stroke-dasharray",
        "stroke-dashoffset",
        "stroke-linecap",
        "stroke-linejoin",
        "stroke-opacity",
        "opacity",
        "vector-effect",
        "font-family",
        "font-size",
        "font-style",
        "font-weight",
        "text-anchor",
        "dominant-baseline",
        "alignment-baseline",
        "letter-spacing",
        "refX",
        "refY",
        "markerWidth",
        "markerHeight",
        "markerUnits",
        "orient",
        "marker-end",
        "marker-start",
        "marker-mid",
    }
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


def render_stimulus(stimulus_md: str) -> None:
    """Render sanitized passage/stimulus HTML inside the Bluebook stimulus container."""
    if not stimulus_md.strip():
        return
    clean = sanitize_stimulus_html(stimulus_md)
    st.markdown(
        f'<div class="easysat-stimulus">\n\n{clean}\n\n</div>',
        unsafe_allow_html=True,
    )


def _local_svg_tag(tag: str) -> str | None:
    if tag.startswith("{"):
        ns, local = tag[1:].split("}", 1)
        if ns != _SVG_NAMESPACE:
            return None
        return local.lower()
    return tag.lower()


def _sanitize_svg_element(src: ET.Element, *, is_root: bool = False) -> ET.Element | None:
    tag_name = _local_svg_tag(src.tag)
    if tag_name is None or tag_name not in _ALLOWED_SVG_TAGS:
        return None
    if is_root and tag_name != "svg":
        return None

    clean_attrib: dict[str, str] = {}
    if is_root and src.tag.startswith(f"{{{_SVG_NAMESPACE}}}"):
        clean_attrib["xmlns"] = _SVG_NAMESPACE

    for attr_name, attr_val in src.attrib.items():
        if attr_name.startswith("{") or attr_name not in _ALLOWED_SVG_ATTRS:
            continue
        if attr_name in {"marker-end", "marker-start", "marker-mid"}:
            if not _SAFE_LOCAL_REF_RE.fullmatch(attr_val.strip()):
                continue
        elif attr_name != "aria-label" and _URL_FUNC_RE.search(attr_val):
            continue
        clean_attrib[attr_name] = attr_val

    dst = ET.Element(tag_name, clean_attrib)
    dst.text = src.text

    last_kept: ET.Element | None = None
    for child in src:
        clean_child = _sanitize_svg_element(child, is_root=False)
        if clean_child is not None:
            dst.append(clean_child)
            last_kept = clean_child
        elif child.tail:
            if last_kept is not None:
                last_kept.tail = (last_kept.tail or "") + child.tail
            else:
                dst.text = (dst.text or "") + child.tail

    return dst


def sanitize_svg(svg_markup: str) -> str:
    """Parse SVG strictly as XML and allowlist static SVG tags and safe attributes."""
    if not svg_markup:
        return ""
    stripped = svg_markup.strip()
    if not stripped or _DOCTYPE_OR_ENTITY_RE.search(stripped):
        return ""
    try:
        root = ET.fromstring(stripped)
    except ET.ParseError:
        return ""

    clean_root = _sanitize_svg_element(root, is_root=True)
    if clean_root is None:
        return ""
    return ET.tostring(clean_root, encoding="unicode", method="xml")


def render_svg(svg_markup: str) -> None:
    """Render sanitized inline SVG diagram markup safely."""
    clean = sanitize_svg(svg_markup)
    if not clean:
        return
    st.html(f'<div class="easysat-svg">{clean}</div>')


def render_desmos_drawer(key_prefix: str = "") -> None:
    """Render a collapsible Desmos Graphing Calculator drawer, lazy-loaded on demand."""
    with st.expander("Desmos Graphing Calculator", expanded=False):
        show_embed = st.toggle(
            "Load Desmos embed",
            value=False,
            key=f"{key_prefix}desmos_load",
        )
        if show_embed:
            use_fallback = st.toggle(
                "Use standard Desmos embed fallback",
                value=False,
                key=f"{key_prefix}desmos_fallback",
            )
            embed_url = DESMOS_FALLBACK_URL if use_fallback else DESMOS_CB_TESTING_URL
            st.iframe(embed_url, height=460)
        st.link_button("Open Desmos in New Tab", DESMOS_FALLBACK_URL)
        st.caption(
            "Toggle 'Load Desmos embed' above when you need the calculator, or open Desmos in a new tab."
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


def render_countdown_timer(
    remaining_seconds: int,
    *,
    stage_key: str = "timer",
    end_epoch_ms: int | None = None,
) -> None:
    """Render a lightweight client-side JS countdown widget initialized from UTC seconds."""
    initial = max(0, int(remaining_seconds))
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "_", stage_key)
    widget_id = f"easysat-timer-{safe_id}"
    end_expr = str(int(end_epoch_ms)) if end_epoch_ms is not None else f"Date.now() + {initial} * 1000"
    st.html(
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
            const endMs = {end_expr};
            const el = document.getElementById("{widget_id}");
            if (!el) return;
            let timer = null;
            function computeRemaining() {{
                return Math.max(0, Math.ceil((endMs - Date.now()) / 1000));
            }}
            function render() {{
                const rem = computeRemaining();
                const mins = Math.floor(rem / 60);
                const secs = rem % 60;
                const mm = String(mins).padStart(2, "0");
                const ss = String(secs).padStart(2, "0");
                if (rem <= 0) {{
                    el.style.background = "#FEE2E2";
                    el.style.color = "#991B1B";
                    el.textContent = "Time Remaining: 00:00 (Expired)";
                    if (timer !== null) {{
                        clearInterval(timer);
                        timer = null;
                    }}
                }} else {{
                    if (rem <= 300) {{
                        el.style.background = "#FEE2E2";
                        el.style.color = "#991B1B";
                    }}
                    el.textContent = "Time Remaining: " + mm + ":" + ss;
                }}
            }}
            render();
            if (computeRemaining() > 0) {{
                timer = setInterval(render, 500);
                document.addEventListener("visibilitychange", render);
            }}
        }})();
        </script>
        """,
        unsafe_allow_javascript=True,
    )
