from datetime import datetime, timedelta, timezone

import pytest

from easysat.models import SkillState
from easysat.rating import (
    clamp_elapsed_seconds,
    estimate_scores,
    expected_score,
    seed_section_skills_from_diagnostic,
    update_skill_state,
)
from easysat.taxonomy import BAND_ELO, subskills_for_section

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)


def test_afk_elapsed_time_capped_at_600s():
    assert clamp_elapsed_seconds(10_800) == 600
    assert clamp_elapsed_seconds(600) == 600
    assert clamp_elapsed_seconds(601) == 600
    assert clamp_elapsed_seconds(45) == 45
    assert clamp_elapsed_seconds(0) == 0
    assert clamp_elapsed_seconds(-5) == 0


def test_expected_score_elo_symmetry():
    assert expected_score(1200.0, 1200.0) == pytest.approx(0.5)
    assert expected_score(1600.0, 1200.0) + expected_score(1200.0, 1600.0) == pytest.approx(1.0)
    assert expected_score(1600.0, 1200.0) == pytest.approx(1.0 / (1.0 + 10.0 ** (-1.0)))


def test_slow_correct_and_band13_penalty_and_inactivity_drift():
    base = SkillState(
        user_id="u1",
        sub_skill="linear_eq_one_var",
        rating=1300.0,
        rd=200.0,
        attempts_count=0,
        recent_misses_streak=2,
        avg_time_ratio=1.0,
        updated_at=NOW,
    )
    fast = update_skill_state(base, band=4, is_correct=True, elapsed_seconds=40, target_seconds=60, now=NOW)
    slow = update_skill_state(base, band=4, is_correct=True, elapsed_seconds=150, target_seconds=60, now=NOW)
    assert fast.rating > slow.rating
    assert fast.rd == pytest.approx(180.0)
    assert fast.attempts_count == 1
    assert fast.recent_misses_streak == 0
    assert fast.avg_time_ratio == pytest.approx(40 / 60)

    # AFK elapsed time is clamped to 600s when updating avg_time_ratio
    afk = update_skill_state(base, band=4, is_correct=True, elapsed_seconds=10_800, target_seconds=60, now=NOW)
    assert afk.avg_time_ratio == pytest.approx(600 / 60)
    assert afk.rating == pytest.approx(slow.rating)

    # Band 1-3 miss applies 1.25x negative delta compared to Band 4+
    miss_b2 = update_skill_state(base, band=2, is_correct=False, elapsed_seconds=30, target_seconds=60, now=NOW)
    miss_b4 = update_skill_state(base, band=4, is_correct=False, elapsed_seconds=30, target_seconds=60, now=NOW)
    assert (base.rating - miss_b2.rating) > (base.rating - miss_b4.rating)
    assert miss_b2.recent_misses_streak == 3

    # Inactivity drift (> 14 days) raises rd up to 180 before 0.90 decay
    stale = SkillState(
        user_id="u1",
        sub_skill="linear_eq_one_var",
        rating=1400.0,
        rd=100.0,
        updated_at=NOW - timedelta(days=28),
    )
    after = update_skill_state(stale, band=5, is_correct=True, elapsed_seconds=50, target_seconds=60, now=NOW)
    assert after.rd == pytest.approx((100.0 + 10.0) * 0.90)

    # High RD (> 180) must NOT be shrunk down to 180 by inactivity drift
    high_rd_stale = SkillState(
        user_id="u1",
        sub_skill="linear_eq_one_var",
        rating=1400.0,
        rd=220.0,
        updated_at=NOW - timedelta(days=35),
    )
    after_high = update_skill_state(high_rd_stale, band=5, is_correct=True, elapsed_seconds=50, target_seconds=60, now=NOW)
    assert after_high.rd == pytest.approx(220.0 * 0.90)

    # RD floor at 55.0 and rating clamped to [800, 1900]
    low_rd = SkillState(user_id="u1", sub_skill="linear_eq_one_var", rating=1895.0, rd=55.0, updated_at=NOW)
    capped_top = update_skill_state(low_rd, band=7, is_correct=True, elapsed_seconds=30, target_seconds=60, now=NOW, k_multiplier=1.5)
    assert capped_top.rd == 55.0
    assert capped_top.rating <= 1900.0


def test_diagnostic_seeding_brackets_1000_vs_1500_students():
    rw_subs = subskills_for_section("rw")[:8]
    ace = [(rw_subs[i], min(7, 4 + i), True, 45, 70) for i in range(8)]
    ace_states = seed_section_skills_from_diagnostic("u1", "rw", ace, NOW)
    assert len(ace_states) == 11
    assert min(s.rating for s in ace_states) >= 1650.0
    assert any(s.rd == 200.0 for s in ace_states) and any(s.rd == 175.0 for s in ace_states)

    struggle = [(rw_subs[i], max(1, 4 - i), False if i % 3 != 0 else True, 60, 70) for i in range(8)]
    low_states = seed_section_skills_from_diagnostic("u1", "rw", struggle, NOW)
    assert len(low_states) == 11
    assert max(s.rating for s in low_states) <= 1150.0

    # Math diagnostic seeds all 19 canonical math sub-skills and aggregates repeated sub-skills
    math_subs = subskills_for_section("math")
    repeated = [
        (math_subs[0], 3, True, 30, 60),
        (math_subs[0], 4, False, 120, 60),
        (math_subs[0], 4, False, 90, 60),
    ]
    math_states = seed_section_skills_from_diagnostic("u1", "math", repeated, NOW)
    assert len(math_states) == 19
    by_sub = {s.sub_skill: s for s in math_states}
    tested = by_sub[math_subs[0]]
    untested = by_sub[math_subs[1]]
    assert tested.rd == 175.0
    assert tested.attempts_count == 3
    assert tested.recent_misses_streak == 2
    assert tested.avg_time_ratio == pytest.approx((0.5 + 2.0 + 1.5) / 3)
    assert tested.rating == pytest.approx(untested.rating - 40.0)
    assert untested.rd == 200.0
    assert untested.attempts_count == 0
    assert untested.recent_misses_streak == 0


def test_score_estimator_unlock_inheritance_and_band13_cap():
    locked = estimate_scores({}, {"rw": [], "math": []}, total_rw_attempts=5, total_math_attempts=6)
    assert locked.unlocked is False
    assert locked.remaining_rw_to_unlock == 1
    assert locked.remaining_math_to_unlock == 0
    assert locked.rw_score is None
    assert locked.total_score is None

    # Partial skills (only 3 tested at 1700) must NOT be dragged down by untouched 1250 defaults
    skills = {
        s: SkillState(user_id="u1", sub_skill=s, rating=1700.0, rd=120.0, attempts_count=3, updated_at=NOW)
        for s in subskills_for_section("rw")[:3] + subskills_for_section("math")[:3]
    }
    est = estimate_scores(skills, {"rw": [True] * 6, "math": [True] * 6}, total_rw_attempts=9, total_math_attempts=9)
    assert est.unlocked is True
    assert est.rw_score >= 750 and est.math_score >= 750
    assert est.total_score == est.rw_score + est.math_score
    assert est.rw_capped is False
    assert est.math_capped is False
    assert 20 <= est.rw_uncertainty <= 100
    assert 20 <= est.math_uncertainty <= 100
    assert 20 <= est.total_uncertainty <= 180
    assert est.rw_uncertainty % 10 == 0
    assert est.math_uncertainty % 10 == 0
    assert est.total_uncertainty % 10 == 0

    # Band 1-3 accuracy < 75% (with >=5 attempts) caps section toward <= 650
    capped = estimate_scores(
        skills,
        {"rw": [True, False, False, True, False, True], "math": [True] * 6},
        total_rw_attempts=9,
        total_math_attempts=9,
    )
    assert capped.rw_capped is True
    assert capped.rw_score <= 650
    assert capped.math_capped is False

    # Fewer than 5 Band 1-3 attempts must NOT trigger the cap
    uncapped_few = estimate_scores(
        skills,
        {"rw": [False, False, False, False], "math": [True] * 6},
        total_rw_attempts=9,
        total_math_attempts=9,
    )
    assert uncapped_few.rw_capped is False
    assert uncapped_few.rw_score >= 750


def test_score_estimator_anchors_and_uncertainty_shrinks_with_coverage_and_rd():
    # Exact anchor verification (e.g. all skills at 1300 -> 600)
    skills_1300 = {
        s: SkillState(user_id="u1", sub_skill=s, rating=1300.0, rd=60.0, attempts_count=5, updated_at=NOW)
        for s in subskills_for_section("rw") + subskills_for_section("math")
    }
    est_1300 = estimate_scores(skills_1300, {"rw": [], "math": []}, 20, 20)
    assert est_1300.rw_score == 600
    assert est_1300.math_score == 600
    assert est_1300.total_score == 1200

    # Higher RD & lower coverage yields strictly >= uncertainty
    sparse_high_rd = {
        s: SkillState(user_id="u1", sub_skill=s, rating=1300.0, rd=200.0, attempts_count=2, updated_at=NOW)
        for s in subskills_for_section("rw")[:3] + subskills_for_section("math")[:3]
    }
    est_sparse = estimate_scores(sparse_high_rd, {"rw": [], "math": []}, 6, 6)
    assert est_sparse.rw_uncertainty >= est_1300.rw_uncertainty
    assert est_sparse.total_uncertainty >= est_1300.total_uncertainty


def test_sat_to_elo_floor_and_naive_utc():
    from easysat.rating import sat_to_elo

    assert sat_to_elo(200) == 800.0
    assert sat_to_elo(800) == 1800.0
    assert sat_to_elo(500) < 1200.0

    naive_now = NOW.replace(tzinfo=None)
    state = SkillState(
        user_id="u1",
        sub_skill="linear_eq_one_var",
        rating=1300.0,
        rd=120.0,
        attempts_count=1,
        updated_at=naive_now,
    )
    updated = update_skill_state(
        state, band=4, is_correct=True, elapsed_seconds=45, target_seconds=75, now=naive_now
    )
    assert updated.updated_at.tzinfo is not None
