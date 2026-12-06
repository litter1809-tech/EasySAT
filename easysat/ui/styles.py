"""Bluebook-inspired UI styles, HTML/SVG sanitization, and exam tool widgets."""

from __future__ import annotations

import base64
import html
from pathlib import Path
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


_LOGO_PATH = Path(__file__).resolve().parents[2] / "assets" / "favicon_mark.png"
_FALLBACK_LOGO_PATH = Path(__file__).resolve().parents[2] / "assets" / "logo.jpg"


@st.cache_data(show_spinner=False)
def get_logo_data_uri() -> str:
    """Return base64 data URI for the EasySAT logo, or empty string if missing."""
    path = _LOGO_PATH if _LOGO_PATH.is_file() else _FALLBACK_LOGO_PATH
    if not path.is_file():
        return ""
    mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def inject_exam_css() -> None:
    """Inject Bluebook-inspired high-contrast exam CSS into the Streamlit page."""
    st.markdown(
        """
        <style>
        #MainMenu,
        footer,
        [data-testid="stToolbar"],
        [data-testid="stDecoration"],
        [data-testid="stStatusWidget"],
        [data-testid="stHeaderActionElements"],
        a[href^="#"] {
            display: none !important;
        }
        header[data-testid="stHeader"] {
            background: transparent !important;
            pointer-events: none !important;
        }
        header[data-testid="stHeader"] button,
        [data-testid="stSidebarCollapsedControl"] {
            pointer-events: auto !important;
        }
        .block-container {
            padding-top: 1.25rem;
            padding-bottom: 2.5rem;
            max-width: 1280px;
        }
        .easysat-hud {
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 0.75rem;
            flex-wrap: wrap;
            background-color: #FFFFFF;
            border: 1px solid #E2E8F0;
            border-radius: 12px;
            padding: 0.6rem 1rem;
            margin-bottom: 0.9rem;
        }
        .easysat-hud-group {
            display: flex;
            align-items: center;
            gap: 0.5rem;
            flex-wrap: wrap;
        }
        .easysat-badge {
            display: inline-flex;
            align-items: center;
            background-color: #F1F5F9;
            color: #334155;
            border-radius: 9999px;
            font-size: 0.82rem;
            font-weight: 600;
            padding: 0.22rem 0.65rem;
        }
        .easysat-badge-accent {
            background-color: #EFF6FF;
            color: #1D4ED8;
            border: 1px solid #BFDBFE;
        }
        .easysat-trap-pill {
            display: inline-block;
            background-color: #F1F5F9;
            color: #475569;
            border: 1px solid #E2E8F0;
            border-radius: 9999px;
            font-size: 0.78rem;
            font-weight: 600;
            padding: 0.1rem 0.55rem;
            margin-right: 0.35rem;
            vertical-align: middle;
        }
        .easysat-time-note {
            font-size: 0.82rem;
            color: #64748B;
            margin-top: -0.65rem;
            margin-bottom: 0;
        }
        .easysat-logo-auth {
            display: block;
            width: 68px;
            height: 68px;
            object-fit: contain;
            border-radius: 12px;
            flex-shrink: 0;
        }
        .easysat-brand-row {
            display: flex;
            align-items: center;
            gap: 0.65rem;
            margin-bottom: 0.35rem;
        }
        .easysat-logo-inline {
            height: 34px;
            width: 34px;
            object-fit: contain;
            border-radius: 8px;
            flex-shrink: 0;
        }
        .st-key-auth_score_showcase {
            border: 1px solid #E2E8F0 !important;
            border-radius: 12px !important;
            background-color: #FFFFFF !important;
            padding: 1.25rem !important;
        }
        .st-key-auth_score_showcase img {
            border-radius: 8px !important;
        }
        [class*="st-key-question_left_card_"] {
            min-height: 360px !important;
            background-color: #FFFFFF !important;
            border: 1px solid #E2E8F0 !important;
            border-radius: 12px !important;
            padding: 1.5rem !important;
        }
        [class*="st-key-question_left_card_"] p,
        [class*="st-key-question_left_card_"] li {
            font-size: 1.1rem !important;
            line-height: 1.6 !important;
        }
        .easysat-stimulus {
            background: transparent;
            border-left: none;
            padding: 0.25rem 0.25rem;
            line-height: 1.6;
            font-size: 1.1rem;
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
        .st-key-back_to_dashboard {
            width: auto !important;
            overflow: visible !important;
            position: relative;
            z-index: 2;
            pointer-events: auto !important;
        }
        .st-key-back_to_dashboard button {
            border: none !important;
            background: transparent !important;
            box-shadow: none !important;
            color: #475569 !important;
            min-height: 38px !important;
            padding: 0.45rem 0.75rem !important;
            line-height: 1.2 !important;
            width: auto !important;
            display: inline-flex !important;
            align-items: center !important;
            border-radius: 9999px !important;
            font-size: 0.9rem !important;
            font-weight: 500 !important;
            pointer-events: auto !important;
        }
        .st-key-back_to_dashboard button:hover {
            background-color: #F1F5F9 !important;
            color: #0F172A !important;
        }
        [class^="st-key-choice_row_"],
        [class*=" st-key-choice_row_"] {
            min-height: 52px;
            background-color: #FFFFFF;
            border: 1px solid #E2E8F0;
            border-radius: 12px;
            padding: 0.25rem 0.75rem !important;
            margin-bottom: 0.5rem;
            transition: background-color 0.15s ease, border-color 0.15s ease;
        }
        [class^="st-key-choice_row_"] [data-testid="stHorizontalBlock"],
        [class*=" st-key-choice_row_"] [data-testid="stHorizontalBlock"] {
            align-items: center !important;
            gap: 0.25rem !important;
        }
        [class^="st-key-choice_row_"] [data-testid="stElementContainer"],
        [class*=" st-key-choice_row_"] [data-testid="stElementContainer"] {
            margin-bottom: 0 !important;
        }
        [class^="st-key-choice_row_"]:hover,
        [class*=" st-key-choice_row_"]:hover {
            border-color: #2563EB;
            background-color: #EFF6FF;
        }
        [class^="st-key-choice_row_"]:has(button[kind="primary"]),
        [class*=" st-key-choice_row_"]:has(button[kind="primary"]),
        [class^="st-key-choice_row_"]:has(button[data-testid="stBaseButton-primary"]),
        [class*=" st-key-choice_row_"]:has(button[data-testid="stBaseButton-primary"]) {
            border: 2px solid #2563EB;
            background-color: #EFF6FF;
        }
        [class^="st-key-choice_row_"] [class*="_choice_"] button,
        [class*=" st-key-choice_row_"] [class*="_choice_"] button {
            display: flex !important;
            justify-content: flex-start !important;
            align-items: center !important;
            text-align: left !important;
            padding: 0.5rem 0.5rem !important;
            border-radius: 8px !important;
            min-height: 2.5rem;
            background: transparent !important;
            border: none !important;
            box-shadow: none !important;
            color: #0F172A !important;
            font-weight: 500;
            font-size: 1rem !important;
            font-variant: normal !important;
            text-transform: none !important;
        }
        [class^="st-key-choice_row_"] [class*="_choice_"] button > div,
        [class*=" st-key-choice_row_"] [class*="_choice_"] button > div,
        [class^="st-key-choice_row_"] [class*="_choice_"] button [data-testid="stMarkdownContainer"],
        [class*=" st-key-choice_row_"] [class*="_choice_"] button [data-testid="stMarkdownContainer"],
        [class^="st-key-choice_row_"] [class*="_choice_"] button p,
        [class*=" st-key-choice_row_"] [class*="_choice_"] button p,
        [class^="st-key-choice_row_"] [class*="_choice_"] button strong,
        [class*=" st-key-choice_row_"] [class*="_choice_"] button strong {
            text-align: left !important;
            justify-content: flex-start !important;
            width: 100% !important;
            margin: 0 !important;
            font-family: inherit !important;
            font-size: 1rem !important;
            font-variant: normal !important;
        }
        [class^="st-key-choice_row_"] [class*="_choice_"] button strong,
        [class*=" st-key-choice_row_"] [class*="_choice_"] button strong {
            width: auto !important;
            font-weight: 700 !important;
        }
        [class^="st-key-choice_row_"] [class*="_choice_"] button[kind="primary"],
        [class*=" st-key-choice_row_"] [class*="_choice_"] button[kind="primary"],
        [class^="st-key-choice_row_"] [class*="_choice_"] button[data-testid="stBaseButton-primary"],
        [class*=" st-key-choice_row_"] [class*="_choice_"] button[data-testid="stBaseButton-primary"] {
            color: #1E3A8A !important;
            font-weight: 600 !important;
        }
        [class^="st-key-choice_row_"] [class*="_crossout_"],
        [class*=" st-key-choice_row_"] [class*="_crossout_"] {
            opacity: 0;
            transition: opacity 0.15s ease;
        }
        [class^="st-key-choice_row_"]:hover [class*="_crossout_"],
        [class*=" st-key-choice_row_"]:hover [class*="_crossout_"],
        [class^="st-key-choice_row_"][class*="_struck"] [class*="_crossout_"],
        [class*=" st-key-choice_row_"][class*="_struck"] [class*="_crossout_"] {
            opacity: 1;
        }
        [class^="st-key-choice_row_"] [class*="_crossout_"] button,
        [class*=" st-key-choice_row_"] [class*="_crossout_"] button {
            border: none !important;
            background: transparent !important;
            box-shadow: none !important;
            color: #64748B !important;
            padding: 0.25rem !important;
            min-height: 2rem !important;
            border-radius: 9999px !important;
            font-size: 1rem !important;
        }
        [class^="st-key-choice_row_"] [class*="_crossout_"] button:hover:not(:disabled),
        [class*=" st-key-choice_row_"] [class*="_crossout_"] button:hover:not(:disabled) {
            background-color: #E2E8F0 !important;
            color: #0F172A !important;
        }
        [class^="st-key-choice_row_"][class*="_struck"],
        [class*=" st-key-choice_row_"][class*="_struck"] {
            background-color: #F1F5F9 !important;
            border-color: transparent !important;
        }
        [class^="st-key-choice_row_"][class*="_struck"] [class*="_choice_"] button,
        [class*=" st-key-choice_row_"][class*="_struck"] [class*="_choice_"] button {
            opacity: 0.35 !important;
            position: relative;
        }
        [class^="st-key-choice_row_"][class*="_struck"] [class*="_choice_"] button::after,
        [class*=" st-key-choice_row_"][class*="_struck"] [class*="_choice_"] button::after {
            content: "";
            position: absolute;
            left: 0.5rem;
            right: 0.5rem;
            top: 50%;
            border-top: 2.5px solid #0F172A;
            pointer-events: none;
        }
        [data-testid="stSidebar"] [class*="st-key-nav_"] button[kind="secondary"],
        [data-testid="stSidebar"] [class*="st-key-nav_"] button[data-testid="stBaseButton-secondary"] {
            border: none !important;
            background: transparent !important;
            justify-content: flex-start !important;
            text-align: left !important;
            color: #334155 !important;
            box-shadow: none !important;
        }
        [data-testid="stSidebar"] [class*="st-key-nav_"] button[kind="secondary"]:hover,
        [data-testid="stSidebar"] [class*="st-key-nav_"] button[data-testid="stBaseButton-secondary"]:hover {
            background-color: #F1F5F9 !important;
            color: #0F172A !important;
        }
        [data-testid="stSidebar"] [class*="st-key-nav_"] button[kind="primary"],
        [data-testid="stSidebar"] [class*="st-key-nav_"] button[data-testid="stBaseButton-primary"] {
            background-color: #2563EB !important;
            border-color: #2563EB !important;
            color: #FFFFFF !important;
            justify-content: flex-start !important;
            text-align: left !important;
        }
        [data-testid="stSidebar"] [class*="st-key-nav_"] button > div,
        [data-testid="stSidebar"] [class*="st-key-nav_"] button p {
            text-align: left !important;
            justify-content: flex-start !important;
            width: 100% !important;
        }
        .easysat-footer-disclaimer {
            text-align: center;
            font-size: 12px;
            color: #64748B;
            margin-bottom: 0.25rem;
        }
        .easysat-footer-links {
            text-align: center;
            font-size: 12px;
            color: #64748B;
            margin-top: 0.25rem;
            margin-bottom: 0;
        }
        .easysat-footer-links a {
            color: #64748B;
            text-decoration: none;
            margin: 0 0.45rem;
        }
        .easysat-footer-links a:hover {
            color: #0F172A;
            text-decoration: underline;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


_PROSE_WORD_RE = re.compile(r"\b[a-zA-Z]{2,}\b")
_MATH_OP_RE = re.compile(r"[=+*/^\\<>]")
_CURRENCY_NUM_RE = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?")
_LATEX_CURRENCY_RE = re.compile(r"\$\\\$([0-9][0-9,{}.]*)\$")


def escape_currency_dollars(text: str, *, html_entity: bool = True) -> str:
    """Escape currency $ signs before numbers while keeping LaTeX $...$ math spans intact."""
    if not text or "$" not in text:
        return text or ""
    replacement_dollar = "&#36;" if html_entity else "\\$"
    text = _LATEX_CURRENCY_RE.sub(
        lambda m: replacement_dollar + m.group(1).replace("{,}", ","),
        text,
    )
    text = (
        text.replace("($)", f"({replacement_dollar})")
        .replace("($/", f"({replacement_dollar}/")
        .replace("($ ", f"({replacement_dollar} ")
    )
    out: list[str] = []
    i = 0
    n = len(text)
    in_math = False
    while i < n:
        if text[i] == "\\" and i + 1 < n and text[i + 1] == "$":
            out.append("\\textdollar " if (in_math and html_entity) else "\\$")
            i += 2
            continue
        if text[i] == "$":
            if not in_math:
                m = _CURRENCY_NUM_RE.match(text[i + 1 :])
                if m:
                    end_num = i + 1 + m.end()
                    after_num = text[end_num : end_num + 1]
                    if not after_num or after_num in " .,;:?!)]\\%":
                        rest_line = text[end_num:].split("\n", 1)[0]
                        next_dollar = rest_line.find("$")
                        if next_dollar == -1:
                            out.append(replacement_dollar)
                            i += 1
                            continue
                        between = rest_line[:next_dollar]
                        after_next = rest_line[next_dollar + 1 : next_dollar + 2]
                        is_currency_pair = between.strip() in {"<", ">"} and after_next.isdigit()
                        if between and (
                            is_currency_pair
                            or (not _MATH_OP_RE.search(between) and _PROSE_WORD_RE.search(between))
                        ):
                            out.append(replacement_dollar)
                            i += 1
                            continue
                end = text.find("$", i + 1)
                if end != -1 and "\n" not in text[i + 1 : end]:
                    in_math = True
                    out.append("$")
                    i += 1
                    continue
            else:
                in_math = False
                out.append("$")
                i += 1
                continue
        if text[i] == "\n":
            in_math = False
        out.append(text[i])
        i += 1
    return "".join(out)


_MATH_SPAN_RE = re.compile(r"\$\$[\s\S]+?\$\$|\$[^$\n]+\$")


def _unescape_math_entities(match: re.Match[str]) -> str:
    text = match.group(0).replace("&amp;", "&").replace("&gt;", ">")
    return re.sub(r"&lt;(?![/!?]|[a-zA-Z][a-zA-Z0-9-]*[\s>/])", "<", text)


def sanitize_stimulus_html(text: str) -> str:
    """Escape HTML, then restore strictly plain <u>, <em>, <strong>, and <br> tags."""
    if not text:
        return ""
    escaped = escape_currency_dollars(html.escape(text, quote=False))
    escaped = _MATH_SPAN_RE.sub(_unescape_math_entities, escaped)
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


@st.fragment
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
