from __future__ import annotations

import json
from pathlib import Path
import re
from uuid import UUID

from easysat.models import MicroLesson, Question
from easysat.spr import is_spr_correct, parse_spr
from easysat.taxonomy import DOMAINS, SUBSKILLS, TRAP_TYPES
from tools.content_pipeline.validator import normalize_question_text, validate_draft_batch

SEED_DIR = Path("content/seed")
_SVG_EVENT_RE = re.compile(r"\bon[a-z]+\s*=", re.IGNORECASE)


def _assert_safe_svg(svg_markup: str) -> None:
    lower = svg_markup.lower()
    assert "<svg" in lower and "</svg>" in lower
    assert "viewbox=" in lower
    assert "<script" not in lower
    assert not _SVG_EVENT_RE.search(svg_markup)
    assert "http://" not in lower and "https://" not in lower


def _assert_question_details(q: Question) -> None:
    parsed_id = UUID(q.id)
    assert parsed_id.version == 4
    assert q.status == "active"

    if q.svg_markup is not None:
        _assert_safe_svg(q.svg_markup)

    if q.format == "mcq":
        assert q.choices is not None
        for choice in q.choices:
            if choice.key == q.correct_answer:
                assert choice.trap_type is None
                assert choice.why_wrong is None
            else:
                assert choice.trap_type in TRAP_TYPES, (
                    f"{q.id} choice {choice.key} has unknown trap_type {choice.trap_type!r}"
                )
                assert choice.why_wrong and choice.why_wrong.strip()
    else:
        assert parse_spr(q.correct_answer).valid
        assert q.accepted_spr_answers
        assert all(parse_spr(ans).valid for ans in q.accepted_spr_answers)
        assert is_spr_correct(q.correct_answer, q.accepted_spr_answers)


def test_micro_lessons_seed_covers_all_30_subskills_and_validates():
    path = SEED_DIR / "micro_lessons.json"
    assert path.is_file(), f"Missing {path}"

    raw = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(raw, list)
    assert len(raw) == 30

    lessons = [MicroLesson.model_validate(item) for item in raw]
    assert {lesson.sub_skill for lesson in lessons} == set(SUBSKILLS.keys())
    for lesson in lessons:
        assert lesson.title.strip()
        assert lesson.rule_summary_md.strip()
        assert lesson.worked_example_md.strip()
        assert lesson.common_trap_md.strip()


def test_micro_lessons_contain_no_jargon():
    import re
    from easysat.ui.drill_view import _plain_language_math

    jargon_re = re.compile(r"vieta|discriminant|\\Delta|Δ", re.IGNORECASE)
    raw = json.loads((SEED_DIR / "micro_lessons.json").read_text(encoding="utf-8"))
    for item in raw:
        for field in ("title", "rule_summary_md", "worked_example_md", "common_trap_md"):
            assert not jargon_re.search(item[field]), f"Jargon in {item['sub_skill']}.{field}"

    for sample in (
        "Use Factoring, Discriminant, and Vieta Shortcuts",
        r"The discriminant $\Delta = b^2 - 4ac$ is positive. By Vieta's formula, sum is $-b/a$.",
    ):
        cleaned = _plain_language_math(sample)
        assert not jargon_re.search(cleaned)


def test_starter_drills_seed_coverage_format_and_validation():
    path = SEED_DIR / "starter_drills.json"
    assert path.is_file(), f"Missing {path}"

    raw = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(raw, list)
    assert len(raw) >= 48

    report = validate_draft_batch(raw)
    assert report.rejected == [], f"Rejected drill items: {report.rejected}"
    assert len(report.passed) == len(raw)

    questions = report.passed
    assert all(q.pool == "drill" for q in questions)
    for q in questions:
        _assert_question_details(q)

    assert {q.domain for q in questions} == set(DOMAINS.keys())
    assert {q.sub_skill for q in questions} == set(SUBSKILLS.keys())

    rw_bands = {q.band for q in questions if q.section == "rw"}
    math_bands = {q.band for q in questions if q.section == "math"}
    assert {1, 2, 3, 4, 5, 6}.issubset(rw_bands)
    assert rw_bands <= {1, 2, 3, 4, 5, 6, 7}
    assert {1, 2, 3, 4, 5, 6}.issubset(math_bands)
    assert math_bands <= {1, 2, 3, 4, 5, 6, 7}

    math_spr = [q for q in questions if q.section == "math" and q.format == "spr"]
    assert len(math_spr) >= 6

    math_svg = [q for q in questions if q.section == "math" and q.svg_markup]
    assert len(math_svg) >= 3

    rw_stimuli = "\n".join(q.stimulus_md for q in questions if q.section == "rw")
    assert "<u>" in rw_stimuli and "</u>" in rw_stimuli
    assert "______" in rw_stimuli
    assert "Text 1" in rw_stimuli and "Text 2" in rw_stimuli
    assert "| ---" in rw_stimuli or "|---" in rw_stimuli
    assert any(
        q.sub_skill == "rhetorical_synthesis" and "\n- " in q.stimulus_md
        for q in questions
    )


def test_visual_sat_seed_and_image_resolution():
    from easysat.ui.question_workspace import resolve_image_source

    path = SEED_DIR / "visual_sat_80.json"
    assert path.is_file(), f"Missing {path}"
    raw = json.loads(path.read_text(encoding="utf-8"))
    report = validate_draft_batch(raw)
    assert report.rejected == [], f"Rejected visual SAT items: {report.rejected}"
    assert len(report.passed) == 80
    for q in report.passed:
        _assert_question_details(q)
        assert q.image_url and resolve_image_source(q.image_url) is not None
    assert resolve_image_source("https://example.com/a.png") == "https://example.com/a.png"
    assert resolve_image_source("assets/diagrams/does-not-exist.png") is None
