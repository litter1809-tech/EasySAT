"""Prompt builders for zero-API-cost offline authoring and blind verification."""

from __future__ import annotations

import json
from typing import Any

from easysat.taxonomy import (
    BAND_ELO,
    DOMAINS,
    SECTIONS,
    SUBSKILLS,
    TRAP_TYPES,
    domain_for_subskill,
)

_SAFE_VERIFY_FIELDS = ("id", "section", "format", "stimulus_md", "svg_markup", "prompt_md")


def _band7_rules(section: str, fmt: str) -> str:
    shared = (
        "BAND 7 (10/10 — TRUE 750-800 SAT DIFFICULTY) RULES:\n"
        "- Every item MUST require multi-step reasoning and punish quick guesses; never write single-step rule lookups or one-formula plugs.\n"
        "- Work out the full step-by-step math proof or text verification FIRST, match `correct_answer` "
        "(and `accepted_spr_answers` for SPR) to that exact work, and reject or rewrite any item that feels like a basic one-step question.\n"
    )
    if section == "math":
        spr_note = (
            "- For this SPR item, use tricky fractions, decimals, or negative numbers that strictly fit the 5-character DSAT grid limit "
            "(or 6 characters with a leading '-').\n"
            if fmt == "spr"
            else "- Target ~25% SPR items across math batches using tricky fractions, decimals, or negative numbers within the 5-char (6 with '-') grid limit.\n"
        )
        return (
            shared
            + "- Chain 2-3 concepts in one problem (e.g., unknown constants with system conditions, circle tangents with line distance, "
            "quadratic shapes with vertex/root/discriminant rules, or 3D scaling with missing side lengths).\n"
            + "- Ask for a parameter value, expression, or constraint requiring real algebra rather than plugging one line into Desmos.\n"
            + spr_note
            + "- Build MCQ distractors around realistic slips: stopping one step early, mixing up radius and diameter, "
            "forgetting to square/cube a scale factor, or parameter sign errors.\n\n"
        )
    return (
        shared
        + "- Write tight 80-135 word passages on science, history, literature, or economics.\n"
        + "- For two-text items, have one passage test, limit, or challenge a specific claim in the other; "
        "for logic or grammar items, turn on one exact word, modifier, or clause boundary.\n"
        + "- Build tempting distractors by shifting scope, flipping cause and effect, or adding an unsupported claim.\n\n"
    )


def build_author_prompt(
    pool: str,
    section: str,
    domain: str,
    sub_skill: str,
    band: int,
    fmt: str,
    count: int,
) -> str:
    """Build a ready-to-paste Gemini Pro authoring prompt with strict schema and originality rules."""
    if pool not in ("drill", "mock"):
        raise ValueError(f"Unknown pool: {pool!r}")
    if section not in SECTIONS:
        raise ValueError(f"Unknown section: {section!r}")
    domain_spec = DOMAINS.get(domain)
    if domain_spec is None or domain_spec.section != section:
        raise ValueError(f"Domain {domain!r} does not belong to section {section!r}")
    subskill_spec = SUBSKILLS.get(sub_skill)
    if subskill_spec is None or domain_for_subskill(sub_skill) != domain:
        raise ValueError(f"Sub-skill {sub_skill!r} does not belong to domain {domain!r}")
    if not (1 <= band <= 7):
        raise ValueError(f"Band must be between 1 and 7, got {band!r}")
    if fmt not in ("mcq", "spr"):
        raise ValueError(f"Unknown format: {fmt!r}")
    if fmt == "spr" and section != "math":
        raise ValueError("SPR format is only valid for the math section")
    if count < 1:
        raise ValueError(f"count must be >= 1, got {count!r}")

    elo = BAND_ELO[band]
    trap_list = ", ".join(TRAP_TYPES)
    band7_block = _band7_rules(section, fmt) if band == 7 else ""
    choice_schema = (
        '[\n'
        '      {"key": "A", "text": "...", "trap_type": null, "why_wrong": null},\n'
        '      {"key": "B", "text": "...", "trap_type": "<trap_type>", "why_wrong": "<1 concise sentence>"},\n'
        '      {"key": "C", "text": "...", "trap_type": "<trap_type>", "why_wrong": "<1 concise sentence>"},\n'
        '      {"key": "D", "text": "...", "trap_type": "<trap_type>", "why_wrong": "<1 concise sentence>"}\n'
        '    ]'
        if fmt == "mcq"
        else "null"
    )
    spr_schema = '["<canonical_answer>", "<equivalent_form>"]' if fmt == "spr" else "null"
    answer_example = '"A"' if fmt == "mcq" else '"2/3"'

    return (
        f"Generate exactly {count} Digital SAT question(s) as a raw JSON array.\n\n"
        "TARGET SPECIFICATION:\n"
        f"- pool: {pool!r}\n"
        f"- section: {section!r}\n"
        f"- domain: {domain!r} ({domain_spec.label})\n"
        f"- sub_skill: {sub_skill!r} ({subskill_spec.label})\n"
        f"- band: {band} (target Elo {elo})\n"
        f"- format: {fmt!r}\n\n"
        "COPYRIGHT & ORIGINALITY RULE:\n"
        "- Write 100% ORIGINAL questions, scenarios, data tables, and passages.\n"
        "- NEVER copy College Board Bluebook passages, official practice test items, or third-party prep text verbatim.\n\n"
        f"{band7_block}"
        "QUALITY & FORMATTING RULES:\n"
        "- Output ONLY valid JSON (an array of objects matching the schema below), with no markdown commentary.\n"
        "- Assign a unique lowercase UUIDv4 string to `id` for each item.\n"
        "- `explanation_core`: maximum 280 characters (1-2 crisp sentences naming the exact rule).\n"
        "- `explanation_steps`: concise numbered steps; verify all math calculations twice.\n"
        "- `desmos_tip`: brief Desmos graphing/table shortcut when helpful for math, otherwise null.\n"
        f"- For MCQ: include all 4 keys (A, B, C, D). Correct choice sets `trap_type: null` and `why_wrong: null`. "
        f"Every distractor MUST set a 1-line `why_wrong` and a `trap_type` from: {trap_list}.\n"
        "- For Words in Context: substitute the correct choice directly into the blank to verify exact grammar, preposition collocation (e.g., never 'corroborate ... against'), and literal sense (never confuse near-homonyms or register traps like 'exacting' for 'accurate', 'occlude' for 'eliminate', or 'circumscribe' for 'deplete'). Every distractor must be unmistakably ruled out by passage logic.\n"
        "- For SPR (Math only): `choices` must be null; every entry in `accepted_spr_answers` and `correct_answer` "
        "must fit the DSAT grid (max 5 characters, or 6 with leading '-'; no spaces, no '+', no zero-division; "
        "decimals like '.6667' or fractions like '2/3').\n"
        "- Optional `svg_markup`: null unless a figure genuinely helps; if included, use clean monochrome inline "
        "`<svg viewBox=\"...\">` with high-contrast strokes (`#111827` or `currentColor`), `fill=\"none\"` where "
        "appropriate, clear labels, and zero `<script>` tags or external URLs.\n\n"
        "EXACT JSON ITEM SCHEMA:\n"
        "[\n"
        "  {\n"
        '    "id": "<uuidv4>",\n'
        f'    "pool": "{pool}",\n'
        f'    "section": "{section}",\n'
        f'    "domain": "{domain}",\n'
        f'    "sub_skill": "{sub_skill}",\n'
        f'    "band": {band},\n'
        f'    "format": "{fmt}",\n'
        '    "stimulus_md": "<passage, table, or empty string>",\n'
        '    "svg_markup": null,\n'
        '    "prompt_md": "<question prompt>",\n'
        f'    "choices": {choice_schema},\n'
        f'    "correct_answer": {answer_example},\n'
        f'    "accepted_spr_answers": {spr_schema},\n'
        '    "explanation_core": "<concise <=280 char rule>",\n'
        '    "explanation_steps": "1. ...\\n2. ...",\n'
        '    "desmos_tip": null,\n'
        '    "target_seconds": 60,\n'
        f'    "blueprint_tag": "{domain}-{sub_skill}-b{band}",\n'
        '    "status": "active"\n'
        "  }\n"
        "]\n"
    )


def _sanitize_item_for_blind_verify(item: dict[str, Any]) -> dict[str, Any]:
    clean: dict[str, Any] = {field: item.get(field) for field in _SAFE_VERIFY_FIELDS}
    raw_choices = item.get("choices")
    if isinstance(raw_choices, list):
        clean["choices"] = [
            {"key": choice.get("key"), "text": choice.get("text")}
            for choice in raw_choices
            if isinstance(choice, dict)
        ]
    else:
        clean["choices"] = None
    return clean


def build_blind_verifier_prompt(draft_items: list[dict[str, Any]]) -> str:
    """Build a blind-solver prompt containing only stems, prompts, SVGs, and choice text."""
    sanitized = [_sanitize_item_for_blind_verify(item) for item in draft_items]
    payload = json.dumps(sanitized, indent=2, ensure_ascii=False)
    return (
        "Solve each Digital SAT item below independently from scratch.\n"
        "Do not assume every item is well-formed: if an item has missing data, multiple valid options, "
        "or an unclear stem, set \"ambiguous\": true and describe the issue briefly in \"notes\".\n\n"
        "Return ONLY a valid JSON object keyed by each item's \"id\":\n"
        "{\n"
        '  "<item-id>": {\n'
        '    "answer": "<A|B|C|D for mcq, or numeric/fraction grid value for spr>",\n'
        '    "ambiguous": false,\n'
        '    "notes": "<brief 1-sentence justification or ambiguity reason>"\n'
        "  }\n"
        "}\n\n"
        "ITEMS:\n"
        f"{payload}\n"
    )
