"""Canonical Digital SAT taxonomy, blueprint weights, and rating constants."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

SECTIONS: tuple[Literal["rw", "math"], ...] = ("rw", "math")


@dataclass(frozen=True)
class DomainSpec:
    """Official Digital SAT domain metadata and section blueprint weight."""

    slug: str
    label: str
    section: Literal["rw", "math"]
    weight: float


@dataclass(frozen=True)
class SubskillSpec:
    """Canonical Digital SAT sub-skill belonging to a domain and section."""

    slug: str
    label: str
    domain: str
    section: Literal["rw", "math"]


DOMAINS: dict[str, DomainSpec] = {
    "craft_and_structure": DomainSpec(
        slug="craft_and_structure",
        label="Craft and Structure",
        section="rw",
        weight=0.28,
    ),
    "information_and_ideas": DomainSpec(
        slug="information_and_ideas",
        label="Information and Ideas",
        section="rw",
        weight=0.26,
    ),
    "standard_english_conventions": DomainSpec(
        slug="standard_english_conventions",
        label="Standard English Conventions",
        section="rw",
        weight=0.26,
    ),
    "expression_of_ideas": DomainSpec(
        slug="expression_of_ideas",
        label="Expression of Ideas",
        section="rw",
        weight=0.20,
    ),
    "algebra": DomainSpec(
        slug="algebra",
        label="Algebra",
        section="math",
        weight=0.35,
    ),
    "advanced_math": DomainSpec(
        slug="advanced_math",
        label="Advanced Math",
        section="math",
        weight=0.35,
    ),
    "problem_solving_data_analysis": DomainSpec(
        slug="problem_solving_data_analysis",
        label="Problem-Solving and Data Analysis",
        section="math",
        weight=0.15,
    ),
    "geometry_trigonometry": DomainSpec(
        slug="geometry_trigonometry",
        label="Geometry and Trigonometry",
        section="math",
        weight=0.15,
    ),
}

_RAW_SUBSKILLS: tuple[tuple[str, str, str, Literal["rw", "math"]], ...] = (
    ("words_in_context", "Words in Context", "craft_and_structure", "rw"),
    ("text_structure_purpose", "Text Structure and Purpose", "craft_and_structure", "rw"),
    ("cross_text_connections", "Cross-Text Connections", "craft_and_structure", "rw"),
    ("central_ideas", "Central Ideas and Details", "information_and_ideas", "rw"),
    ("inferences", "Inferences", "information_and_ideas", "rw"),
    ("command_evidence_textual", "Command of Evidence (Textual)", "information_and_ideas", "rw"),
    ("command_evidence_quantitative", "Command of Evidence (Quantitative)", "information_and_ideas", "rw"),
    ("boundaries", "Boundaries", "standard_english_conventions", "rw"),
    ("form_structure_sense", "Form, Structure, and Sense", "standard_english_conventions", "rw"),
    ("rhetorical_synthesis", "Rhetorical Synthesis", "expression_of_ideas", "rw"),
    ("transitions", "Transitions", "expression_of_ideas", "rw"),
    ("linear_eq_one_var", "Linear Equations in One Variable", "algebra", "math"),
    ("linear_functions", "Linear Functions", "algebra", "math"),
    ("linear_eq_two_var", "Linear Equations in Two Variables", "algebra", "math"),
    ("systems_linear_eq", "Systems of Two Linear Equations", "algebra", "math"),
    ("linear_inequalities", "Linear Inequalities", "algebra", "math"),
    ("nonlinear_functions", "Nonlinear Functions", "advanced_math", "math"),
    ("nonlinear_eq_systems", "Nonlinear Equations and Systems", "advanced_math", "math"),
    ("equivalent_expressions", "Equivalent Expressions", "advanced_math", "math"),
    ("ratios_rates_proportions", "Ratios, Rates, and Proportions", "problem_solving_data_analysis", "math"),
    ("percentages", "Percentages", "problem_solving_data_analysis", "math"),
    ("one_var_data", "One-Variable Data", "problem_solving_data_analysis", "math"),
    ("two_var_data", "Two-Variable Data", "problem_solving_data_analysis", "math"),
    ("probability", "Probability and Conditional Probability", "problem_solving_data_analysis", "math"),
    ("inference_margin_error", "Inference and Margin of Error", "problem_solving_data_analysis", "math"),
    ("evaluating_claims", "Evaluating Statistical Claims", "problem_solving_data_analysis", "math"),
    ("area_volume", "Area and Volume", "geometry_trigonometry", "math"),
    ("lines_angles_triangles", "Lines, Angles, and Triangles", "geometry_trigonometry", "math"),
    ("right_triangles_trig", "Right Triangles and Trigonometry", "geometry_trigonometry", "math"),
    ("circles", "Circles", "geometry_trigonometry", "math"),
)

SUBSKILLS: dict[str, SubskillSpec] = {
    slug: SubskillSpec(slug=slug, label=label, domain=domain, section=section)
    for slug, label, domain, section in _RAW_SUBSKILLS
}

_DOMAIN_SUBSKILL_COUNTS: dict[str, int] = {}
for _spec in SUBSKILLS.values():
    _DOMAIN_SUBSKILL_COUNTS[_spec.domain] = _DOMAIN_SUBSKILL_COUNTS.get(_spec.domain, 0) + 1

BAND_ELO: dict[int, int] = {
    1: 900,
    2: 1050,
    3: 1200,
    4: 1350,
    5: 1500,
    6: 1650,
    7: 1800,
}

ERROR_REASONS: tuple[str, ...] = (
    "misread",
    "trap_choice",
    "time_pressure",
    "concept_gap",
    "missed_desmos",
)

TRAP_TYPES: tuple[str, ...] = (
    "out_of_scope",
    "too_extreme",
    "half_true",
    "reverse_logic",
    "wrong_punctuation",
    "misread_prompt",
    "sign_error",
    "solved_wrong_target",
    "arithmetic",
    "copied_constant",
    "unit_error",
    "formula_misuse",
)


def subskills_for_section(section: str) -> list[str]:
    """Return canonical sub-skill slugs belonging to the given section."""
    if section not in SECTIONS:
        raise ValueError(f"Unknown section: {section!r}")
    return [slug for slug, spec in SUBSKILLS.items() if spec.section == section]


def domain_for_subskill(sub_skill: str) -> str:
    """Return the canonical domain slug for a sub-skill."""
    return SUBSKILLS[sub_skill].domain


def subskill_blueprint_weight(sub_skill: str) -> float:
    """Return a sub-skill's section blueprint weight (domain weight split evenly)."""
    spec = SUBSKILLS[sub_skill]
    return DOMAINS[spec.domain].weight / _DOMAIN_SUBSKILL_COUNTS[spec.domain]


def band_to_difficulty(band: int) -> float:
    """Map canonical Band 1-7 to the 1.0-10.0 display difficulty scale."""
    return round(1.0 + (band - 1) * 1.5, 1)


_EXPLICIT_LABELS: dict[str, str] = {
    "sat": "SAT",
    "rw": "Reading & Writing",
    "desmos": "Desmos",
    "smart_mix": "Smart Mix",
    "solved_wrong_target": "Solved Wrong Target",
    "misread_prompt": "Misread Prompt",
    "sign_error": "Sign Error",
    "half_true": "Half-True",
}
_SMALL_CONNECTORS = frozenset({"and", "of", "the", "in", "to", "for"})
_TOKEN_ACRONYMS: dict[str, str] = {
    "sat": "SAT",
    "rw": "Reading & Writing",
    "desmos": "Desmos",
}


def format_label(raw_value: str) -> str:
    """Format an enum, slug, or snake_case identifier into a clean UI label."""
    raw = str(raw_value or "").strip()
    if not raw:
        return ""
    low = raw.lower()
    if low in _EXPLICIT_LABELS:
        return _EXPLICIT_LABELS[low]
    if raw in DOMAINS:
        return DOMAINS[raw].label
    if raw in SUBSKILLS:
        return SUBSKILLS[raw].label
    if "_" not in raw:
        return raw
    words: list[str] = []
    for idx, token in enumerate(low.split("_")):
        if not token:
            continue
        if token in _TOKEN_ACRONYMS:
            words.append(_TOKEN_ACRONYMS[token])
        elif idx > 0 and token in _SMALL_CONNECTORS:
            words.append(token)
        else:
            words.append(token.capitalize())
    return " ".join(words)
