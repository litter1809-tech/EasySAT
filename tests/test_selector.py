from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest

from easysat.models import Choice, Question, ReviewItem, SkillState
from easysat.selector import (
    SelectionResult,
    select_next_diagnostic,
    select_next_drill,
    update_review_item,
)
from easysat.taxonomy import SUBSKILLS, subskills_for_section

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)


def _choices() -> list[Choice]:
    return [
        Choice(key="A", text="1"),
        Choice(key="B", text="2", trap_type="sign_error", why_wrong="Sign flipped."),
        Choice(key="C", text="3", trap_type="arithmetic", why_wrong="Arithmetic slip."),
        Choice(key="D", text="4", trap_type="out_of_scope", why_wrong="Not implied."),
    ]


def _make_question(
    qid: str,
    *,
    sub_skill: str = "linear_eq_one_var",
    band: int = 3,
    pool: str = "drill",
    status: str = "active",
) -> Question:
    spec = SUBSKILLS[sub_skill]
    return Question(
        id=qid,
        pool=pool,
        section=spec.section,
        domain=spec.domain,
        sub_skill=sub_skill,
        band=band,
        format="mcq",
        stimulus_md="Context.",
        prompt_md=f"Solve {qid}.",
        choices=_choices(),
        correct_answer="A",
        explanation_core="Core.",
        explanation_steps="Step 1.",
        target_seconds=60,
        blueprint_tag=f"{spec.domain}/{sub_skill}/b{band}",
        status=status,
        created_at=NOW,
    )


def _skill(
    sub_skill: str,
    *,
    rating: float = 1250.0,
    rd: float = 150.0,
    attempts_count: int = 3,
) -> SkillState:
    return SkillState(
        user_id="u1",
        sub_skill=sub_skill,
        rating=rating,
        rd=rd,
        attempts_count=attempts_count,
        updated_at=NOW,
    )


def test_leitner_progression_and_reset():
    q = _make_question("q1", sub_skill="linear_eq_one_var", band=3)

    # First-time correct creates no review item
    assert update_review_item(None, "u1", q, is_correct=True, now=NOW) is None

    # Miss creates due review item at interval=1, rep=0
    item0 = update_review_item(None, "u1", q, is_correct=False, now=NOW)
    assert item0 is not None
    UUID(item0.id)
    assert item0.user_id == "u1"
    assert item0.question_id == "q1"
    assert item0.sub_skill == "linear_eq_one_var"
    assert item0.band == 3
    assert item0.interval_days == 1
    assert item0.repetitions == 0
    assert item0.due_at == NOW + timedelta(days=1)
    assert item0.status == "due"

    # Rep 0 -> 1 (interval 4)
    t1 = NOW + timedelta(days=1)
    item1 = update_review_item(item0, "u1", q, is_correct=True, now=t1)
    assert item1 is not None
    assert item1.id == item0.id
    assert item1.repetitions == 1
    assert item1.interval_days == 4
    assert item1.due_at == t1 + timedelta(days=4)
    assert item1.status == "due"

    # Rep 1 -> 2 (interval 10)
    t2 = t1 + timedelta(days=4)
    item2 = update_review_item(item1, "u1", q, is_correct=True, now=t2)
    assert item2 is not None
    assert item2.repetitions == 2
    assert item2.interval_days == 10
    assert item2.due_at == t2 + timedelta(days=10)
    assert item2.status == "due"

    # Rep 2 -> 3 (graduated)
    t3 = t2 + timedelta(days=10)
    item3 = update_review_item(item2, "u1", q, is_correct=True, now=t3)
    assert item3 is not None
    assert item3.repetitions == 3
    assert item3.status == "graduated"

    # Miss resets from graduated back to rep=0, interval=1, status="due"
    t4 = t3 + timedelta(days=1)
    reset = update_review_item(item3, "u1", q, is_correct=False, now=t4)
    assert reset is not None
    assert reset.id == item0.id
    assert reset.repetitions == 0
    assert reset.interval_days == 1
    assert reset.due_at == t4 + timedelta(days=1)
    assert reset.status == "due"


def test_strict_mock_pool_isolation_and_active_status_only():
    questions = [
        _make_question("mock-1", pool="mock", status="active"),
        _make_question("drill-flagged", pool="drill", status="flagged"),
        _make_question("drill-retired", pool="drill", status="retired"),
    ]
    res = select_next_drill(
        questions=questions,
        skills={},
        review_queue=[],
        recent_attempts={},
        target_score=1500,
        session_index=1,
        now=NOW,
    )
    assert res == SelectionResult(question=None, reason="empty_pool")

    diag = select_next_diagnostic(
        questions=questions,
        completed_ids=set(),
        section="math",
        covered_domains=[],
        target_band=3,
    )
    assert diag is None


def test_14_day_exclusion_and_exhausted_pool_fallback():
    q_recent = _make_question("q-recent", band=3)
    q_old_seen = _make_question("q-old-seen", band=3)
    q_mock = _make_question("q-mock", pool="mock", band=3)

    # q_recent was seen 3 days ago; q_old_seen was seen 15 days ago -> q_old_seen is fresh
    res_fresh = select_next_drill(
        questions=[q_recent, q_old_seen, q_mock],
        skills={"linear_eq_one_var": _skill("linear_eq_one_var", rating=1150.0)},
        review_queue=[],
        recent_attempts={
            "q-recent": NOW - timedelta(days=3),
            "q-old-seen": NOW - timedelta(days=15),
        },
        target_score=1500,
        session_index=1,
        now=NOW,
    )
    assert res_fresh.question is not None
    assert res_fresh.question.id == "q-old-seen"
    assert res_fresh.exhausted_pool is False
    assert res_fresh.reason == "weakness"

    # Both seen within 14 days -> exhausted_pool=True picks oldest seen drill item (never mock)
    res_exhausted = select_next_drill(
        questions=[q_recent, q_old_seen, q_mock],
        skills={"linear_eq_one_var": _skill("linear_eq_one_var", rating=1150.0)},
        review_queue=[],
        recent_attempts={
            "q-recent": NOW - timedelta(days=2),
            "q-old-seen": NOW - timedelta(days=10),
        },
        target_score=1500,
        session_index=1,
        now=NOW,
    )
    assert res_exhausted.question is not None
    assert res_exhausted.question.id == "q-old-seen"
    assert res_exhausted.exhausted_pool is True
    assert res_exhausted.reason == "pool_exhausted"


def test_spaced_review_prefers_isomorphic_fresh_and_resurfaces_after_48h():
    missed = _make_question("q-missed", sub_skill="linear_eq_one_var", band=3)
    iso_fresh = _make_question("q-iso", sub_skill="linear_eq_one_var", band=4)
    iso_mock = _make_question("q-iso-mock", sub_skill="linear_eq_one_var", band=3, pool="mock")
    other = _make_question("q-other", sub_skill="linear_functions", band=3)

    graduated = ReviewItem(
        id="rev-grad",
        user_id="u1",
        question_id="q-other",
        sub_skill="linear_functions",
        band=3,
        interval_days=10,
        due_at=NOW - timedelta(days=5),
        repetitions=3,
        status="graduated",
    )
    not_due_yet = ReviewItem(
        id="rev-future",
        user_id="u1",
        question_id="q-other",
        sub_skill="linear_functions",
        band=3,
        interval_days=4,
        due_at=NOW + timedelta(hours=2),
        repetitions=1,
        status="due",
    )
    due_old = ReviewItem(
        id="rev-old",
        user_id="u1",
        question_id="q-missed",
        sub_skill="linear_eq_one_var",
        band=3,
        interval_days=1,
        due_at=NOW - timedelta(hours=10),
        repetitions=0,
        status="due",
    )
    due_newer = ReviewItem(
        id="rev-newer",
        user_id="u1",
        question_id="q-other",
        sub_skill="linear_functions",
        band=3,
        interval_days=1,
        due_at=NOW - timedelta(hours=1),
        repetitions=0,
        status="due",
    )

    # Slot 0 is a review slot: picks most overdue (rev-old) and prefers unseen isomorphic drill item
    res_iso = select_next_drill(
        questions=[missed, iso_fresh, iso_mock, other],
        skills={},
        review_queue=[graduated, not_due_yet, due_newer, due_old],
        recent_attempts={"q-missed": NOW - timedelta(days=3)},
        target_score=1500,
        session_index=0,
        now=NOW,
    )
    assert res_iso.question is not None
    assert res_iso.question.id == "q-iso"
    assert res_iso.reason == "spaced_review"
    assert res_iso.review_item_id == "rev-old"

    # Without isomorphic fresh item, resurfaces missed item itself when >= 48h ago
    res_resurface = select_next_drill(
        questions=[missed, iso_mock],
        skills={},
        review_queue=[due_old],
        recent_attempts={"q-missed": NOW - timedelta(hours=49)},
        target_score=1500,
        session_index=3,
        now=NOW,
    )
    assert res_resurface.question is not None
    assert res_resurface.question.id == "q-missed"
    assert res_resurface.reason == "spaced_review"
    assert res_resurface.review_item_id == "rev-old"

    # If missed item was attempted < 48h ago and no isomorphic item exists, falls back (e.g. weakness)
    fallback_q = _make_question("q-fallback", sub_skill="percentages", band=3)
    res_too_soon = select_next_drill(
        questions=[missed, fallback_q],
        skills={},
        review_queue=[due_old],
        recent_attempts={"q-missed": NOW - timedelta(hours=24)},
        target_score=1500,
        session_index=6,
        now=NOW,
    )
    assert res_too_soon.question is not None
    assert res_too_soon.question.id == "q-fallback"
    assert res_too_soon.reason == "weakness"


def test_weakness_targeting_blueprint_weight_rotation_and_rating_plus_50():
    # Three math subskills with different weights/ratings; linear_eq_one_var (algebra) has higher
    # weight than percentages (PSDA). Pick Band closest to user_rating + 50.
    q_b2 = _make_question("q-b2", sub_skill="linear_eq_one_var", band=2)  # 1050
    q_b4 = _make_question("q-b4", sub_skill="linear_eq_one_var", band=4)  # 1350 -> closest to 1300+50=1350
    q_b6 = _make_question("q-b6", sub_skill="linear_eq_one_var", band=6)  # 1650
    q_low_weight = _make_question("q-lw", sub_skill="percentages", band=3)
    q_strong = _make_question("q-strong", sub_skill="circles", band=5)

    skills = {
        "linear_eq_one_var": _skill("linear_eq_one_var", rating=1300.0, rd=120.0),
        "percentages": _skill("percentages", rating=1300.0, rd=120.0),
        "circles": _skill("circles", rating=1700.0, rd=60.0),
    }

    # session_index=1 is the first weakness slot (weakness_turn=0) -> top[0] (linear_eq_one_var)
    res_top0 = select_next_drill(
        questions=[q_b2, q_b4, q_b6, q_low_weight, q_strong],
        skills=skills,
        review_queue=[],
        recent_attempts={},
        target_score=1500,
        session_index=1,
        now=NOW,
    )
    assert res_top0.question is not None
    assert res_top0.question.id == "q-b4"
    assert res_top0.reason == "weakness"

    # session_index=2 is the second weakness slot (weakness_turn=1) -> rank #2 subskill (percentages)
    res_top1 = select_next_drill(
        questions=[q_b2, q_b4, q_b6, q_low_weight, q_strong],
        skills=skills,
        review_queue=[],
        recent_attempts={},
        target_score=1500,
        session_index=2,
        now=NOW,
    )
    assert res_top1.question is not None
    assert res_top1.question.id == "q-lw"
    assert res_top1.reason == "weakness"

    # session_index=7 wraps back to top[0] (non-review/non-stretch slots 1,2,5 -> weakness_turn=3 -> 3 % 3 == 0)
    res_wrap = select_next_drill(
        questions=[q_b2, q_b4, q_b6, q_low_weight, q_strong],
        skills=skills,
        review_queue=[],
        recent_attempts={},
        target_score=1500,
        session_index=7,
        now=NOW,
    )
    assert res_wrap.question is not None
    assert res_wrap.question.id == "q-b4"
    assert res_wrap.reason == "weakness"


def test_band13_recovery_at_slot_5_and_stretch_breadth():
    q_b2 = _make_question("q-b2", sub_skill="linear_eq_one_var", band=2)
    q_b6 = _make_question("q-b6", sub_skill="linear_eq_one_var", band=6)
    q_rw = _make_question("q-rw-b5", sub_skill="words_in_context", band=5)

    # Band 1-3 capped in math -> slot 5 selects fresh Band 2-3 item in capped section
    res_recovery = select_next_drill(
        questions=[q_b6, q_b2, q_rw],
        skills={},
        review_queue=[],
        recent_attempts={},
        target_score=1500,
        session_index=5,
        now=NOW,
        band13_capped_sections={"math"},
    )
    assert res_recovery.question is not None
    assert res_recovery.question.id == "q-b2"
    assert res_recovery.reason == "band13_recovery"

    # No cap + section mean < 1400 -> stretch_breadth picks highest RD subskill
    q_low_rd = _make_question("q-low-rd", sub_skill="linear_eq_one_var", band=3)
    q_high_rd = _make_question("q-high-rd", sub_skill="circles", band=3)
    res_rd = select_next_drill(
        questions=[q_low_rd, q_high_rd],
        skills={
            "linear_eq_one_var": _skill("linear_eq_one_var", rating=1250.0, rd=70.0),
            "circles": _skill("circles", rating=1250.0, rd=240.0),
        },
        review_queue=[],
        recent_attempts={},
        target_score=1500,
        session_index=13,
        now=NOW,
    )
    assert res_rd.question is not None
    assert res_rd.question.id == "q-high-rd"
    assert res_rd.reason == "stretch_breadth"

    # Section mean >= 1400 -> stretch_breadth prefers Band 5-7 stretch item
    high_skills = {
        sub: _skill(sub, rating=1450.0, rd=100.0)
        for sub in subskills_for_section("math")
    }
    res_stretch = select_next_drill(
        questions=[q_b2, q_b6],
        skills=high_skills,
        review_queue=[],
        recent_attempts={},
        target_score=1500,
        session_index=19,
        now=NOW,
    )
    assert res_stretch.question is not None
    assert res_stretch.question.id == "q-b6"
    assert res_stretch.reason == "stretch_breadth"


def test_section_and_subskill_filters_apply_to_questions_and_reviews():
    q_rw = _make_question("q-rw", sub_skill="words_in_context", band=3)
    q_math = _make_question("q-math", sub_skill="linear_eq_one_var", band=3)
    due_rw = ReviewItem(
        id="rev-rw",
        user_id="u1",
        question_id="q-rw",
        sub_skill="words_in_context",
        band=3,
        interval_days=1,
        due_at=NOW - timedelta(hours=5),
        repetitions=0,
        status="due",
    )

    # Filtering to math ignores overdue RW review and picks math drill item
    res = select_next_drill(
        questions=[q_rw, q_math],
        skills={},
        review_queue=[due_rw],
        recent_attempts={"q-rw": NOW - timedelta(days=2)},
        target_score=1500,
        session_index=0,
        now=NOW,
        section_filter="math",
    )
    assert res.question is not None
    assert res.question.id == "q-math"
    assert res.review_item_id is None


def test_diagnostic_selector_prefers_uncovered_then_least_covered_domains_and_target_band():
    q_alg_b3 = _make_question("m-alg-b3", sub_skill="linear_eq_one_var", band=3)
    q_alg_b5 = _make_question("m-alg-b5", sub_skill="linear_eq_one_var", band=5)
    q_geo_b2 = _make_question("m-geo-b2", sub_skill="circles", band=2)
    q_geo_b4 = _make_question("m-geo-b4", sub_skill="circles", band=4)
    q_geo_b4_tie = _make_question("m-geo-a4", sub_skill="area_volume", band=4)
    q_rw = _make_question("rw-1", sub_skill="words_in_context", band=4)
    q_mock = _make_question("m-mock", sub_skill="nonlinear_functions", band=4, pool="mock")

    pool = [q_alg_b3, q_alg_b5, q_geo_b2, q_geo_b4, q_geo_b4_tie, q_rw, q_mock]

    # Algebra covered once, geometry_trigonometry uncovered -> picks geometry closest to band 4, tie-broken by q.id
    picked = select_next_diagnostic(
        questions=pool,
        completed_ids={"m-alg-b3"},
        section="math",
        covered_domains=["algebra"],
        target_band=4,
    )
    assert picked is not None
    assert picked.id == "m-geo-a4"

    # Algebra covered twice, geometry covered once -> picks least covered (geometry)
    picked2 = select_next_diagnostic(
        questions=pool,
        completed_ids={"m-alg-b3", "m-geo-a4"},
        section="math",
        covered_domains=["algebra", "algebra", "geometry_trigonometry"],
        target_band=4,
    )
    assert picked2 is not None
    assert picked2.id == "m-geo-b4"
