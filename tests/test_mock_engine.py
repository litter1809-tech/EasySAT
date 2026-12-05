from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from easysat.mock_engine import (
    MockScoreResult,
    PacingReport,
    ReadinessStatus,
    build_pacing_report,
    evaluate_mock_readiness,
    finalize_mock,
    is_stage_expired,
    remaining_stage_seconds,
    route_module_2,
    score_mock_section,
)
from easysat.models import Choice, MockAttempt, Question
from easysat.taxonomy import SUBSKILLS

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
    pool: str = "mock",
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
        status="active",
        created_at=NOW,
    )


def test_route_module_2_threshold_and_band_weights():
    # Empty defaults to easy
    assert route_module_2([]) == "easy"

    # Unweighted: 13/20 = 0.65 exactly when all weights equal (Band 1..3 -> 1.0)
    exact_items = [(_make_question(f"q{i}", band=2), i < 13) for i in range(20)]
    assert route_module_2(exact_items) == "hard"

    # Just below 0.65 -> easy
    below_items = [(_make_question(f"q{i}", band=2), i < 12) for i in range(20)]
    assert route_module_2(below_items) == "easy"

    # Band weights (1.0 / 1.2 / 1.4) decide borderline cases:
    # 2 items: Band 2 (1.0) wrong + Band 6 (1.4) correct -> 1.4 / 2.4 = 0.5833 -> easy
    assert route_module_2([
        (_make_question("b2", band=2), False),
        (_make_question("b6", band=6), True),
    ]) == "easy"

    # 3 items: Band 2 (1.0) wrong + Band 4 (1.2) correct + Band 6 (1.4) correct -> 2.6 / 3.6 = 0.722 -> hard
    # (Whereas unweighted 2/3 = 0.667, let's test a case where unweighted < 0.65 but weighted >= 0.65):
    # 5 items: 3 Band 6 correct (3 * 1.4 = 4.2), 2 Band 2 wrong (2 * 1.0 = 2.0) -> unweighted 3/5 = 0.60,
    # weighted = 4.2 / 6.2 = 0.6774 >= 0.65 -> hard!
    weighted_hard = [
        (_make_question("h1", band=6), True),
        (_make_question("h2", band=6), True),
        (_make_question("h3", band=7), True),
        (_make_question("l1", band=1), False),
        (_make_question("l2", band=3), False),
    ]
    assert route_module_2(weighted_hard) == "hard"

    # Mixed bands hitting exact 0.65: (1.4 + 1.2) / (1.4 + 1.2 + 1.4) = 2.6 / 4.0 = 0.65 -> hard
    exact_mixed = [
        (_make_question("m1", band=6), True),
        (_make_question("m2", band=4), True),
        (_make_question("m3", band=7), False),
    ]
    assert route_module_2(exact_mixed) == "hard"


def test_score_mock_section_easy_route_ceiling_and_linear_mapping():
    all_correct_high_band = [(_make_question(f"m1_{i}", band=7), True) for i in range(10)]
    m2_all_correct = [(_make_question(f"m2_{i}", band=7), True) for i in range(10)]
    assert score_mock_section("easy", all_correct_high_band, m2_all_correct) == 650

    all_wrong = [(_make_question(f"w{i}", band=3), False) for i in range(10)]
    assert score_mock_section("easy", all_wrong, []) == 200
    assert score_mock_section("easy", [], []) == 200

    # 50% weighted accuracy -> 200 + 450 * 0.5 = 425 -> nearest 10 (420 or 430), strictly <= 650
    half_m1 = [(_make_question(f"e1_{i}", band=2), i < 5) for i in range(10)]
    half_m2 = [(_make_question(f"e2_{i}", band=2), i < 5) for i in range(10)]
    mid_score = score_mock_section("easy", half_m1, half_m2)
    assert 420 <= mid_score <= 430
    assert mid_score % 10 == 0


def test_score_mock_section_hard_route_perfect_and_steeper_low_band_penalty():
    m1_perfect = [(_make_question(f"p1_{i}", band=5), True) for i in range(10)]
    m2_perfect = [(_make_question(f"p2_{i}", band=7), True) for i in range(10)]
    assert score_mock_section("hard", m1_perfect, m2_perfect) == 800

    all_wrong = [(_make_question(f"hw{i}", band=4), False) for i in range(10)]
    assert score_mock_section("hard", all_wrong, []) == 450

    # Compare missing one Band 2 item (penalty 1.35) vs missing one Band 7 item (penalty 0.85)
    # Use identical question sets in both runs; only which item is missed differs.
    base_items = [
        _make_question("b2", band=2),
        _make_question("b4", band=4),
        _make_question("b7", band=7),
        _make_question("b5", band=5),
    ]
    miss_band2 = [(q, q.id != "b2") for q in base_items]
    miss_band7 = [(q, q.id != "b7") for q in base_items]

    score_miss_b2 = score_mock_section("hard", miss_band2, [])
    score_miss_b7 = score_mock_section("hard", miss_band7, [])
    # total penalty = 1.35 + 1.10 + 0.85 + 1.10 = 4.40
    # miss b2: 800 - 350 * (1.35 / 4.40) = 692.6 -> 690
    # miss b7: 800 - 350 * (0.85 / 4.40) = 732.4 -> 730
    assert score_miss_b2 < score_miss_b7
    assert score_miss_b2 == 690
    assert score_miss_b7 == 730


def test_utc_timer_remaining_seconds_and_expiry_lock():
    started = NOW
    duration = 32  # 1920 seconds

    assert remaining_stage_seconds(started, duration, started + timedelta(seconds=120)) == 1800
    assert is_stage_expired(started, duration, started + timedelta(seconds=120)) is False

    # 1 second before expiry
    assert remaining_stage_seconds(started, duration, started + timedelta(seconds=1919)) == 1
    assert is_stage_expired(started, duration, started + timedelta(seconds=1919)) is False

    # Exact expiry boundary
    assert remaining_stage_seconds(started, duration, started + timedelta(seconds=1920)) == 0
    assert is_stage_expired(started, duration, started + timedelta(seconds=1920)) is True

    # Past expiry clamps remaining >= 0
    assert remaining_stage_seconds(started, duration, started + timedelta(seconds=2500)) == 0
    assert is_stage_expired(started, duration, started + timedelta(seconds=2500)) is True

    # Non-UTC offset client timestamp is normalized to UTC against UTC stage_started_at
    est = timezone(timedelta(hours=-5))
    client_now = (started + timedelta(seconds=1920)).astimezone(est)
    assert remaining_stage_seconds(started, duration, client_now) == 0
    assert is_stage_expired(started, duration, client_now) is True


def test_readiness_guardrail_mock_1_and_mock_2_plus():
    # Mock #1 blocked: no diagnostic and < 16 drills
    r1_blocked = evaluate_mock_readiness(
        diagnostic_completed=False,
        total_drills=15,
        completed_non_retake_mocks=0,
        drills_since_last_mock=15,
        subskills_improved_50_since_last_mock=0,
    )
    assert isinstance(r1_blocked, ReadinessStatus)
    assert r1_blocked.ready is False
    assert r1_blocked.drills_done == 15
    assert r1_blocked.drills_needed == 16
    assert r1_blocked.improved_subskills == 0
    assert r1_blocked.reason

    # Mock #1 unlocked via diagnostic even with 0 drills
    r1_diag = evaluate_mock_readiness(
        diagnostic_completed=True,
        total_drills=0,
        completed_non_retake_mocks=0,
        drills_since_last_mock=0,
        subskills_improved_50_since_last_mock=0,
    )
    assert r1_diag.ready is True

    # Mock #1 unlocked via 16 drills without diagnostic
    r1_drills = evaluate_mock_readiness(
        diagnostic_completed=False,
        total_drills=16,
        completed_non_retake_mocks=0,
        drills_since_last_mock=16,
        subskills_improved_50_since_last_mock=0,
    )
    assert r1_drills.ready is True

    # Mock #2+ blocked: < 30 drills and < 2 improved subskills
    r2_blocked = evaluate_mock_readiness(
        diagnostic_completed=True,
        total_drills=45,
        completed_non_retake_mocks=1,
        drills_since_last_mock=29,
        subskills_improved_50_since_last_mock=1,
    )
    assert r2_blocked.ready is False
    assert r2_blocked.drills_done == 29
    assert r2_blocked.drills_needed == 30
    assert r2_blocked.improved_subskills == 1
    assert r2_blocked.reason

    # Mock #2+ unlocked by 30 drills
    r2_drills = evaluate_mock_readiness(
        diagnostic_completed=True,
        total_drills=46,
        completed_non_retake_mocks=1,
        drills_since_last_mock=30,
        subskills_improved_50_since_last_mock=0,
    )
    assert r2_drills.ready is True

    # Mock #2+ unlocked by 2 subskills improved by +50 Elo
    r2_elo = evaluate_mock_readiness(
        diagnostic_completed=True,
        total_drills=20,
        completed_non_retake_mocks=2,
        drills_since_last_mock=4,
        subskills_improved_50_since_last_mock=2,
    )
    assert r2_elo.ready is True


def test_finalize_mock_retake_isolation_and_priority_subskills():
    rw_m1 = [
        (_make_question("rw1", sub_skill="words_in_context", band=3), True),
        (_make_question("rw2", sub_skill="words_in_context", band=4), True),
        (_make_question("rw3", sub_skill="transitions", band=3), False),
        (_make_question("rw4", sub_skill="central_ideas", band=5), True),
    ]
    rw_m2 = [
        (_make_question("rw5", sub_skill="transitions", band=5), False),
        (_make_question("rw6", sub_skill="boundaries", band=4), False),
        (_make_question("rw7", sub_skill="words_in_context", band=6), True),
    ]
    math_m1 = [
        (_make_question("ma1", sub_skill="linear_eq_one_var", band=2), False),
        (_make_question("ma2", sub_skill="linear_eq_one_var", band=3), False),
        (_make_question("ma3", sub_skill="nonlinear_eq_systems", band=4), True),
        (_make_question("ma4", sub_skill="linear_eq_one_var", band=5), False),
    ]
    math_m2 = [
        (_make_question("ma5", sub_skill="ratios_rates_proportions", band=2), True),
        (_make_question("ma6", sub_skill="nonlinear_eq_systems", band=3), True),
    ]

    first_attempt = MockAttempt(
        id="att-1",
        user_id="u1",
        mock_exam_id="mock-1",
        is_retake=False,
        started_at=NOW,
    )
    res_first = finalize_mock(first_attempt, rw_m1, rw_m2, math_m1, math_m2)
    assert isinstance(res_first, MockScoreResult)
    assert res_first.apply_rating_updates is True
    assert res_first.rw_route == "hard"
    assert res_first.math_route == "easy"
    assert res_first.total_score == res_first.rw_score + res_first.math_score
    assert 450 <= res_first.rw_score <= 800
    assert 200 <= res_first.math_score <= 650
    # Miss counts: linear_eq_one_var (3), transitions (2), boundaries (1)
    assert res_first.priority_subskills == [
        "linear_eq_one_var",
        "transitions",
        "boundaries",
    ]
    assert all(sub in SUBSKILLS for sub in res_first.priority_subskills)

    # Retake computes same scores/routes but isolates ratings (apply_rating_updates is False)
    retake_attempt = first_attempt.model_copy(update={"id": "att-2", "is_retake": True})
    res_retake = finalize_mock(retake_attempt, rw_m1, rw_m2, math_m1, math_m2)
    assert res_retake.apply_rating_updates is False
    assert res_retake.rw_score == res_first.rw_score
    assert res_retake.math_score == res_first.math_score
    assert res_retake.total_score == res_first.total_score


def test_build_pacing_report():
    empty = build_pacing_report([])
    assert isinstance(empty, PacingReport)
    assert empty.avg_seconds == 0.0
    assert empty.time_sinks == []
    assert empty.rushed_misses == []

    report = build_pacing_report([
        ("q_sink_boundary", 150, True),
        ("q_sink", 151, True),
        ("q_fast_correct", 10, True),
        ("q_rushed_boundary", 20, False),
        ("q_rushed_miss", 19, False),
    ])
    assert report.avg_seconds == pytest.approx((150 + 151 + 10 + 20 + 19) / 5)
    assert report.time_sinks == ["q_sink"]
    assert report.rushed_misses == ["q_rushed_miss"]
