"""Adaptive Elo rating updater, diagnostic seeder, and 400-1600 score estimator."""

from __future__ import annotations

from datetime import datetime

from easysat.models import ScoreEstimate, SkillState, ensure_utc
from easysat.taxonomy import BAND_ELO, subskill_blueprint_weight, subskills_for_section

_SCORE_ANCHORS: tuple[tuple[float, float], ...] = (
    (800.0, 200.0),
    (900.0, 400.0),
    (1100.0, 500.0),
    (1300.0, 600.0),
    (1500.0, 700.0),
    (1650.0, 750.0),
    (1800.0, 800.0),
)


def sat_to_elo(section_score: float) -> float:
    """Invert _SCORE_ANCHORS to map a 200-800 section SAT score to Elo."""
    if section_score <= _SCORE_ANCHORS[0][1]:
        return _SCORE_ANCHORS[0][0]
    if section_score >= _SCORE_ANCHORS[-1][1]:
        return _SCORE_ANCHORS[-1][0]
    for (e0, s0), (e1, s1) in zip(_SCORE_ANCHORS, _SCORE_ANCHORS[1:]):
        if s0 <= section_score <= s1:
            return e0 + ((section_score - s0) / (s1 - s0)) * (e1 - e0)
    return _SCORE_ANCHORS[-1][0]


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _round_10(value: float) -> int:
    return int(round(value / 10.0) * 10)


def _observed_score(is_correct: bool, clamped_elapsed: int, target_seconds: int) -> float:
    if not is_correct:
        return 0.0
    if clamped_elapsed > 1.5 * target_seconds:
        return 0.75
    return 1.0


def clamp_elapsed_seconds(seconds: float) -> int:
    """Clamp elapsed question seconds to [0, 600] so AFK tabs never skew metrics."""
    if seconds != seconds:
        return 0
    return int(round(_clamp(float(seconds), 0.0, 600.0)))


def expected_score(user_rating: float, item_rating: float) -> float:
    """Compute logistic Elo expected score for user_rating against item_rating."""
    return 1.0 / (1.0 + 10.0 ** ((item_rating - user_rating) / 400.0))


def update_skill_state(
    state: SkillState,
    band: int,
    is_correct: bool,
    elapsed_seconds: int,
    target_seconds: int,
    now: datetime,
    k_multiplier: float = 1.0,
) -> SkillState:
    """Update a sub-skill's Elo rating, RD, miss streak, and time ratio after one attempt."""
    now_utc = ensure_utc(now)
    clamped_elapsed = clamp_elapsed_seconds(elapsed_seconds)
    days = (now_utc - ensure_utc(state.updated_at)).total_seconds() / 86400.0
    effective_rd = state.rd
    if days > 14.0 and effective_rd < 180.0:
        effective_rd = min(180.0, effective_rd + 5.0 * ((days - 14.0) / 7.0))

    expected = expected_score(state.rating, BAND_ELO[band])
    observed = _observed_score(is_correct, clamped_elapsed, target_seconds)
    k_step = max(24.0, effective_rd * 0.35) * k_multiplier
    delta = k_step * (observed - expected)
    if not is_correct and band <= 3:
        delta *= 1.25

    rating_new = _clamp(state.rating + delta, 800.0, 1900.0)
    rd_new = max(55.0, effective_rd * 0.90)
    attempts_new = state.attempts_count + 1
    streak_new = 0 if is_correct else state.recent_misses_streak + 1
    time_ratio = clamped_elapsed / max(1, target_seconds)
    avg_time_ratio_new = ((state.avg_time_ratio * state.attempts_count) + time_ratio) / attempts_new

    return state.model_copy(
        update={
            "rating": rating_new,
            "rd": rd_new,
            "attempts_count": attempts_new,
            "recent_misses_streak": streak_new,
            "avg_time_ratio": avg_time_ratio_new,
            "updated_at": now_utc,
        }
    )


def seed_section_skills_from_diagnostic(
    user_id: str,
    section: str,
    results: list[tuple[str, int, bool, int, int]],
    now: datetime,
) -> list[SkillState]:
    """Compute section diagnostic placement and initialize all section sub-skills."""
    canonical = subskills_for_section(section)
    canonical_set = set(canonical)

    placement = 1250.0
    k_diag = 150.0
    tested_stats: dict[str, list[tuple[bool, float]]] = {}

    for sub_skill, band, is_correct, elapsed_seconds, target_seconds in results:
        if sub_skill not in canonical_set:
            raise ValueError(f"Sub-skill {sub_skill!r} does not belong to section {section!r}")
        clamped_elapsed = clamp_elapsed_seconds(elapsed_seconds)
        expected = expected_score(placement, BAND_ELO[band])
        observed = _observed_score(is_correct, clamped_elapsed, target_seconds)
        placement = _clamp(placement + k_diag * (observed - expected), 850.0, 1800.0)
        tested_stats.setdefault(sub_skill, []).append(
            (is_correct, clamped_elapsed / max(1, target_seconds))
        )

    states: list[SkillState] = []
    for sub_skill in canonical:
        entries = tested_stats.get(sub_skill)
        if not entries:
            states.append(
                SkillState(
                    user_id=user_id,
                    sub_skill=sub_skill,
                    rating=placement,
                    rd=200.0,
                    attempts_count=0,
                    recent_misses_streak=0,
                    avg_time_ratio=1.0,
                    updated_at=now,
                )
            )
            continue

        last_hit = entries[-1][0]
        streak = 0
        for hit, _ in reversed(entries):
            if hit:
                break
            streak += 1
        avg_ratio = sum(r for _, r in entries) / len(entries)
        states.append(
            SkillState(
                user_id=user_id,
                sub_skill=sub_skill,
                rating=_clamp(placement + (40.0 if last_hit else -40.0), 800.0, 1900.0),
                rd=175.0,
                attempts_count=len(entries),
                recent_misses_streak=streak,
                avg_time_ratio=avg_ratio,
                updated_at=now,
            )
        )

    return states


def _elo_to_sat_score(rating: float) -> int:
    if rating <= _SCORE_ANCHORS[0][0]:
        raw = _SCORE_ANCHORS[0][1]
    elif rating >= _SCORE_ANCHORS[-1][0]:
        raw = _SCORE_ANCHORS[-1][1]
    else:
        raw = _SCORE_ANCHORS[-1][1]
        for (x0, y0), (x1, y1) in zip(_SCORE_ANCHORS, _SCORE_ANCHORS[1:]):
            if x0 <= rating <= x1:
                raw = y0 + ((rating - x0) / (x1 - x0)) * (y1 - y0)
                break
    return int(_clamp(_round_10(raw), 200.0, 800.0))


def _estimate_section(
    section: str,
    skills: dict[str, SkillState],
    recent_band13_by_section: dict[str, list[bool]],
) -> tuple[int, int, bool]:
    sec_subskills = subskills_for_section(section)
    attempted = [
        skills[s] for s in sec_subskills if s in skills and skills[s].attempts_count > 0
    ]
    fallback_rating = (
        sum(st.rating for st in attempted) / len(attempted)
        if attempted
        else 1250.0
    )
    section_rating = sum(
        subskill_blueprint_weight(s)
        * (skills[s].rating if (s in skills and skills[s].attempts_count > 0) else fallback_rating)
        for s in sec_subskills
    )
    score = _elo_to_sat_score(section_rating)

    recent = recent_band13_by_section.get(section, [])
    capped = False
    if len(recent) >= 5:
        acc = sum(1 for hit in recent if hit) / len(recent)
        if acc < 0.75:
            capped = True
            cap_val = min(650, _round_10(620.0 + 30.0 * (acc / 0.75)))
            score = min(score, cap_val)

    mean_rd = sum(skills[s].rd if s in skills else 250.0 for s in sec_subskills) / len(sec_subskills)
    coverage = len(attempted) / len(sec_subskills)
    raw_u = mean_rd * 0.30 + (1.0 - coverage) * 35.0
    uncertainty = int(_clamp(_round_10(raw_u), 20.0, 100.0))
    return score, uncertainty, capped


def estimate_scores(
    skills: dict[str, SkillState],
    recent_band13_by_section: dict[str, list[bool]],
    total_rw_attempts: int,
    total_math_attempts: int,
) -> ScoreEstimate:
    """Estimate 400-1600 SAT section and total scores with uncertainty and Band 1-3 caps."""
    if not (
        total_rw_attempts >= 6
        and total_math_attempts >= 6
        and (total_rw_attempts + total_math_attempts) >= 12
    ):
        return ScoreEstimate(
            unlocked=False,
            remaining_rw_to_unlock=max(0, 6 - total_rw_attempts),
            remaining_math_to_unlock=max(0, 6 - total_math_attempts),
        )

    rw_score, rw_u, rw_capped = _estimate_section("rw", skills, recent_band13_by_section)
    math_score, math_u, math_capped = _estimate_section("math", skills, recent_band13_by_section)
    total_u = _round_10(min(180, round((rw_u ** 2 + math_u ** 2) ** 0.5)))

    return ScoreEstimate(
        unlocked=True,
        rw_score=rw_score,
        math_score=math_score,
        total_score=rw_score + math_score,
        rw_uncertainty=rw_u,
        math_uncertainty=math_u,
        total_uncertainty=total_u,
        rw_capped=rw_capped,
        math_capped=math_capped,
        remaining_rw_to_unlock=0,
        remaining_math_to_unlock=0,
    )
