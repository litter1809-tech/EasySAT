from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from easysat.models import (
    AttemptRecord,
    BluebookLog,
    Choice,
    MicroLesson,
    MockAttempt,
    MockExam,
    MockExamItem,
    Question,
    ReviewItem,
    ScoreEstimate,
    SkillState,
)
from easysat.taxonomy import (
    BAND_ELO,
    DOMAINS,
    ERROR_REASONS,
    SECTIONS,
    SUBSKILLS,
    TRAP_TYPES,
    domain_for_subskill,
    subskill_blueprint_weight,
    subskills_for_section,
)


def _valid_choices() -> list[Choice]:
    return [
        Choice(key="A", text="1", trap_type=None, why_wrong=None),
        Choice(key="B", text="2", trap_type="sign_error", why_wrong="Dropped negative sign."),
        Choice(key="C", text="3", trap_type="solved_wrong_target", why_wrong="Solved for wrong variable."),
        Choice(key="D", text="4", trap_type="arithmetic", why_wrong="Added instead of subtracted."),
    ]


def _base_mcq_kwargs() -> dict:
    return {
        "id": "00000000-0000-0000-0000-000000000001",
        "pool": "drill",
        "section": "math",
        "domain": "algebra",
        "sub_skill": "linear_eq_one_var",
        "band": 3,
        "format": "mcq",
        "stimulus_md": "",
        "prompt_md": "Solve $2x = 2$.",
        "choices": _valid_choices(),
        "correct_answer": "A",
        "explanation_core": "Divide both sides by 2.",
        "explanation_steps": "1. $2x = 2$\n2. $x = 1$.",
        "target_seconds": 45,
        "blueprint_tag": "alg-lin-1",
    }


def test_canonical_taxonomy_counts_weights_and_constants():
    assert SECTIONS == ("rw", "math")
    assert len(DOMAINS) == 8
    assert len(SUBSKILLS) == 30
    assert len(subskills_for_section("rw")) == 11
    assert len(subskills_for_section("math")) == 19

    rw_domain_weights = sum(d.weight for d in DOMAINS.values() if d.section == "rw")
    math_domain_weights = sum(d.weight for d in DOMAINS.values() if d.section == "math")
    assert rw_domain_weights == pytest.approx(1.0)
    assert math_domain_weights == pytest.approx(1.0)

    assert sum(subskill_blueprint_weight(s) for s in subskills_for_section("rw")) == pytest.approx(1.0)
    assert sum(subskill_blueprint_weight(s) for s in subskills_for_section("math")) == pytest.approx(1.0)

    assert domain_for_subskill("words_in_context") == "craft_and_structure"
    assert subskill_blueprint_weight("words_in_context") == pytest.approx(0.28 / 3)
    assert BAND_ELO == {1: 900, 2: 1050, 3: 1200, 4: 1350, 5: 1500, 6: 1650, 7: 1800}
    assert ERROR_REASONS == (
        "misread",
        "trap_choice",
        "time_pressure",
        "concept_gap",
        "missed_desmos",
    )
    assert TRAP_TYPES == (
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


def test_taxonomy_helpers_reject_unknown_keys():
    with pytest.raises(ValueError):
        subskills_for_section("science")
    with pytest.raises(KeyError):
        domain_for_subskill("unknown_skill")
    with pytest.raises(KeyError):
        subskill_blueprint_weight("unknown_skill")


def test_question_validates_mcq_and_rejects_mismatched_taxonomy():
    q = Question(**_base_mcq_kwargs())
    assert q.band_elo == 1200
    assert q.status == "active"

    # Domain belongs to R&W, not Math
    with pytest.raises(ValidationError):
        Question(**{**_base_mcq_kwargs(), "domain": "craft_and_structure"})

    # Sub-skill belongs to different Math domain
    with pytest.raises(ValidationError):
        Question(**{**_base_mcq_kwargs(), "sub_skill": "circles"})

    # Unknown sub-skill
    with pytest.raises(ValidationError):
        Question(**{**_base_mcq_kwargs(), "sub_skill": "nonexistent"})


def test_question_validates_band_timing_and_explanations():
    with pytest.raises(ValidationError):
        Question(**{**_base_mcq_kwargs(), "band": 0})
    with pytest.raises(ValidationError):
        Question(**{**_base_mcq_kwargs(), "band": 8})
    with pytest.raises(ValidationError):
        Question(**{**_base_mcq_kwargs(), "target_seconds": 0})
    with pytest.raises(ValidationError):
        Question(**{**_base_mcq_kwargs(), "explanation_core": "   "})
    with pytest.raises(ValidationError):
        Question(**{**_base_mcq_kwargs(), "explanation_steps": ""})


def test_question_requires_distractor_metadata_and_four_distinct_choices():
    missing_why_wrong = [
        Choice(key="A", text="1", trap_type=None, why_wrong=None),
        Choice(key="B", text="2", trap_type="sign_error", why_wrong=None),
        Choice(key="C", text="3", trap_type="arithmetic", why_wrong="No."),
        Choice(key="D", text="4", trap_type="arithmetic", why_wrong="No."),
    ]
    with pytest.raises(ValidationError):
        Question(**{**_base_mcq_kwargs(), "choices": missing_why_wrong})

    missing_trap_type = [
        Choice(key="A", text="1", trap_type=None, why_wrong=None),
        Choice(key="B", text="2", trap_type="  ", why_wrong="No."),
        Choice(key="C", text="3", trap_type="arithmetic", why_wrong="No."),
        Choice(key="D", text="4", trap_type="arithmetic", why_wrong="No."),
    ]
    with pytest.raises(ValidationError):
        Question(**{**_base_mcq_kwargs(), "choices": missing_trap_type})

    with pytest.raises(ValidationError):
        Question(**{**_base_mcq_kwargs(), "choices": _valid_choices()[:3]})

    with pytest.raises(ValidationError):
        Question(**{**_base_mcq_kwargs(), "correct_answer": "5"})


def test_question_validates_spr_rules():
    spr_valid = Question(
        id="00000000-0000-0000-0000-000000000003",
        pool="mock",
        section="math",
        domain="algebra",
        sub_skill="linear_eq_one_var",
        band=4,
        format="spr",
        stimulus_md="",
        prompt_md="Solve $2x = 10$.",
        choices=None,
        correct_answer="5",
        accepted_spr_answers=["5"],
        explanation_core="Divide by 2.",
        explanation_steps="1. $x = 10/2 = 5$.",
        target_seconds=60,
        blueprint_tag="alg-lin-spr",
    )
    assert spr_valid.band_elo == 1350

    # Missing accepted_spr_answers
    with pytest.raises(ValidationError):
        Question(**{**spr_valid.model_dump(), "accepted_spr_answers": None})

    # Empty accepted_spr_answers
    with pytest.raises(ValidationError):
        Question(**{**spr_valid.model_dump(), "accepted_spr_answers": []})

    # Blank entry inside accepted_spr_answers
    with pytest.raises(ValidationError):
        Question(**{**spr_valid.model_dump(), "accepted_spr_answers": ["  "]})

    # SPR cannot be R&W
    with pytest.raises(ValidationError):
        Question(
            **{
                **spr_valid.model_dump(),
                "section": "rw",
                "domain": "craft_and_structure",
                "sub_skill": "words_in_context",
            }
        )

    # SPR cannot carry choices
    with pytest.raises(ValidationError):
        Question(**{**spr_valid.model_dump(), "choices": _valid_choices()})


def test_micro_lesson_and_bluebook_log_validation():
    lesson = MicroLesson(
        sub_skill="boundaries",
        title="Sentence Boundaries",
        rule_summary_md="Use a semicolon between independent clauses.",
        worked_example_md="Example...",
        common_trap_md="Comma splice.",
    )
    assert lesson.sub_skill == "boundaries"

    with pytest.raises(ValidationError):
        MicroLesson(
            sub_skill="not_a_subskill",
            title="Bad",
            rule_summary_md="R",
            worked_example_md="E",
            common_trap_md="T",
        )

    now = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)
    log = BluebookLog(
        user_id="u1",
        test_name="Practice Test 4",
        rw_score=710,
        math_score=740,
        weak_domains=["craft_and_structure"],
        notes="Pacing solid.",
        taken_at=now,
    )
    assert log.rw_score == 710

    with pytest.raises(ValidationError):
        BluebookLog(user_id="u1", test_name="Bad", rw_score=190, math_score=700, taken_at=now)
    with pytest.raises(ValidationError):
        BluebookLog(user_id="u1", test_name="Bad", rw_score=700, math_score=810, taken_at=now)


def test_supporting_models_defaults_and_fields():
    now = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)
    skill = SkillState(user_id="u1", sub_skill="linear_eq_one_var", updated_at=now)
    assert skill.rating == 1250.0
    assert skill.rd == 250.0
    assert skill.attempts_count == 0
    assert skill.recent_misses_streak == 0
    assert skill.avg_time_ratio == 1.0

    review = ReviewItem(
        id="r1",
        user_id="u1",
        question_id="q1",
        sub_skill="linear_eq_one_var",
        band=3,
        due_at=now,
    )
    assert review.interval_days == 1
    assert review.repetitions == 0
    assert review.status == "due"

    attempt = AttemptRecord(
        user_id="u1",
        question_id="q1",
        mode="drill",
        selected_answer="A",
        is_correct=True,
        elapsed_seconds=35,
    )
    assert attempt.id is None
    assert attempt.mock_attempt_id is None

    exam = MockExam(id="m1", slug="smoke-1", title="Smoke Mock 1")
    assert exam.rw_module_minutes == 32
    assert exam.math_module_minutes == 35
    assert exam.is_published is True

    exam_item = MockExamItem(
        mock_exam_id="m1",
        section="rw",
        module_key="m1",
        position=1,
        question_id="q1",
    )
    assert exam_item.position == 1

    mock_attempt = MockAttempt(id="ma1", user_id="u1", mock_exam_id="m1", started_at=now)
    assert mock_attempt.is_retake is False
    assert mock_attempt.status == "in_progress"
    assert mock_attempt.current_stage == "rw_m1"
    assert mock_attempt.draft_answers_json == {}

    est = ScoreEstimate(unlocked=False, remaining_rw_to_unlock=6, remaining_math_to_unlock=6)
    assert est.unlocked is False
    assert est.rw_capped is False
