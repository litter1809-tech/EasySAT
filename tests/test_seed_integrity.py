from __future__ import annotations

import json
from pathlib import Path
import re
from uuid import UUID

from easysat.models import MicroLesson, MockExam, MockExamItem, Question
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
    assert rw_bands == {1, 2, 3, 4, 5, 6, 7}
    assert math_bands == {1, 2, 3, 4, 5, 6, 7}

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


def test_smoke_mock_seed_structure_modules_and_pool_isolation():
    drills_path = SEED_DIR / "starter_drills.json"
    mock_path = SEED_DIR / "smoke_mock.json"
    assert drills_path.is_file(), f"Missing {drills_path}"
    assert mock_path.is_file(), f"Missing {mock_path}"

    drill_raw = json.loads(drills_path.read_text(encoding="utf-8"))
    drill_ids = {item["id"] for item in drill_raw}
    drill_prompts = {
        normalize_question_text(item.get("stimulus_md", ""), item.get("prompt_md", ""))
        for item in drill_raw
    }

    payload = json.loads(mock_path.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)

    exam = MockExam.model_validate(payload["mock_exam"])
    assert exam.id == "20000000-0000-4000-8000-000000000001"
    assert exam.slug == "smoke-test-mock-1"
    assert exam.title == "EasySAT Adaptive Smoke-Test Mock #1"
    assert exam.rw_module_minutes == 10
    assert exam.math_module_minutes == 10
    assert exam.sort_order == 1
    assert exam.is_published is True

    raw_questions = payload["questions"]
    assert len(raw_questions) == 36
    report = validate_draft_batch(raw_questions, existing_prompts=drill_prompts)
    assert report.rejected == [], f"Rejected mock items: {report.rejected}"
    assert len(report.passed) == 36

    questions = report.passed
    assert all(q.pool == "mock" for q in questions)
    q_by_id = {q.id: q for q in questions}
    assert drill_ids.isdisjoint(q_by_id.keys())
    for q in questions:
        _assert_question_details(q)

    raw_items = payload["items"]
    assert len(raw_items) == 36
    items = [MockExamItem.model_validate(item) for item in raw_items]
    assert {item.question_id for item in items} == set(q_by_id.keys())
    assert all(item.mock_exam_id == exam.id for item in items)

    rw_domains = {slug for slug, spec in DOMAINS.items() if spec.section == "rw"}
    math_domains = {slug for slug, spec in DOMAINS.items() if spec.section == "math"}

    expected_buckets = [
        ("rw", "m1", range(2, 7)),
        ("rw", "m2_easy", range(1, 5)),
        ("rw", "m2_hard", range(5, 8)),
        ("math", "m1", range(2, 7)),
        ("math", "m2_easy", range(1, 5)),
        ("math", "m2_hard", range(5, 8)),
    ]

    for section, module_key, allowed_bands in expected_buckets:
        bucket_items = sorted(
            [it for it in items if it.section == section and it.module_key == module_key],
            key=lambda it: it.position,
        )
        assert len(bucket_items) == 6
        assert [it.position for it in bucket_items] == [1, 2, 3, 4, 5, 6]

        bucket_qs = [q_by_id[it.question_id] for it in bucket_items]
        assert all(q.section == section for q in bucket_qs)
        assert all(q.band in allowed_bands for q in bucket_qs)

        if module_key == "m1":
            expected_domains = rw_domains if section == "rw" else math_domains
            assert {q.domain for q in bucket_qs} == expected_domains

        if section == "math":
            assert any(q.format == "spr" for q in bucket_qs)
