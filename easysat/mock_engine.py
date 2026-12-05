"""Timed 2-module MST mock engine, UTC timer checks, readiness gate, and pacing report."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal

from easysat.models import MockAttempt, Question


@dataclass(frozen=True)
class ReadinessStatus:
    """Gate decision and remaining requirements before starting a mock exam."""

    ready: bool
    reason: str
    drills_done: int
    drills_needed: int
    improved_subskills: int


@dataclass(frozen=True)
class PacingReport:
    """Per-mock pacing summary highlighting time sinks and rushed misses."""

    avg_seconds: float
    time_sinks: list[str]
    rushed_misses: list[str]


@dataclass(frozen=True)
class MockScoreResult:
    """Finalized 2-stage adaptive mock scores, routes, and rating-isolation flag."""

    rw_route: Literal["easy", "hard"]
    math_route: Literal["easy", "hard"]
    rw_score: int
    math_score: int
    total_score: int
    apply_rating_updates: bool
    priority_subskills: list[str]


def _item_weight_x10(band: int) -> int:
    if band <= 3:
        return 10
    if band <= 5:
        return 12
    return 14


def _hard_penalty_weight(band: int) -> float:
    if band <= 3:
        return 1.35
    if band <= 5:
        return 1.10
    return 0.85


def _round_10(value: float) -> int:
    return int(round(value / 10.0) * 10)


def _to_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def evaluate_mock_readiness(
    diagnostic_completed: bool,
    total_drills: int,
    completed_non_retake_mocks: int,
    drills_since_last_mock: int,
    subskills_improved_50_since_last_mock: int,
) -> ReadinessStatus:
    """Evaluate whether the learner satisfies the Mock #1 or Mock #2+ readiness gate."""
    if completed_non_retake_mocks <= 0:
        drills_needed = 16
        ready = diagnostic_completed or total_drills >= drills_needed
        if diagnostic_completed:
            reason = "Diagnostic completed; ready for Mock #1."
        elif ready:
            reason = "Completed 16+ drills; ready for Mock #1."
        else:
            remaining = max(0, drills_needed - total_drills)
            reason = (
                f"Complete the diagnostic or {remaining} more drills "
                f"({total_drills}/{drills_needed}) to unlock Mock #1."
            )
        return ReadinessStatus(
            ready=ready,
            reason=reason,
            drills_done=total_drills,
            drills_needed=drills_needed,
            improved_subskills=subskills_improved_50_since_last_mock,
        )

    drills_needed = 30
    ready = drills_since_last_mock >= drills_needed or subskills_improved_50_since_last_mock >= 2
    if drills_since_last_mock >= drills_needed:
        reason = "Completed 30+ drills since your last mock; ready for the next mock."
    elif subskills_improved_50_since_last_mock >= 2:
        reason = "Improved 2+ sub-skills by +50 Elo since your last mock; ready for the next mock."
    else:
        remaining_drills = max(0, drills_needed - drills_since_last_mock)
        remaining_skills = max(0, 2 - subskills_improved_50_since_last_mock)
        reason = (
            f"Complete {remaining_drills} more drills ({drills_since_last_mock}/{drills_needed}) "
            f"or improve {remaining_skills} more sub-skills by +50 Elo "
            f"({subskills_improved_50_since_last_mock}/2) since your last mock."
        )
    return ReadinessStatus(
        ready=ready,
        reason=reason,
        drills_done=drills_since_last_mock,
        drills_needed=drills_needed,
        improved_subskills=subskills_improved_50_since_last_mock,
    )


def route_module_2(m1_items: list[tuple[Question, bool]]) -> Literal["easy", "hard"]:
    """Route Module 2 to 'hard' iff band-weighted Module 1 accuracy is >= 0.65."""
    if not m1_items:
        return "easy"
    total_weight = sum(_item_weight_x10(q.band) for q, _ in m1_items)
    if total_weight <= 0:
        return "easy"
    weighted_correct = sum(_item_weight_x10(q.band) for q, is_correct in m1_items if is_correct)
    return "hard" if (100 * weighted_correct) >= (65 * total_weight) else "easy"


def remaining_stage_seconds(stage_started_at: datetime, duration_minutes: int, now: datetime) -> int:
    """Return whole UTC seconds remaining in the current mock stage, clamped >= 0."""
    elapsed = (_to_utc(now) - _to_utc(stage_started_at)).total_seconds()
    return max(0, int(duration_minutes * 60 - elapsed))


def is_stage_expired(stage_started_at: datetime, duration_minutes: int, now: datetime) -> bool:
    """Return True iff the UTC stage duration has reached or passed duration_minutes."""
    elapsed = (_to_utc(now) - _to_utc(stage_started_at)).total_seconds()
    return elapsed >= duration_minutes * 60


def score_mock_section(
    route: Literal["easy", "hard"],
    m1_results: list[tuple[Question, bool]],
    m2_results: list[tuple[Question, bool]],
) -> int:
    """Compute rounded 200-800 section score using route-specific MST scaling."""
    combined = [*m1_results, *m2_results]
    if route == "easy":
        if not combined:
            return 200
        total_weight = sum(_item_weight_x10(q.band) for q, _ in combined)
        weighted_correct = sum(_item_weight_x10(q.band) for q, is_correct in combined if is_correct)
        raw = 200.0 + 450.0 * (weighted_correct / total_weight)
        return max(200, min(650, _round_10(raw)))

    if route == "hard":
        if not combined:
            return 450
        total_penalty = sum(_hard_penalty_weight(q.band) for q, _ in combined)
        missed_penalty = sum(
            _hard_penalty_weight(q.band) for q, is_correct in combined if not is_correct
        )
        raw = 800.0 - 350.0 * (missed_penalty / total_penalty)
        return max(450, min(800, _round_10(raw)))

    raise ValueError(f"Unknown route: {route!r}")


def finalize_mock(
    attempt: MockAttempt,
    rw_m1: list[tuple[Question, bool]],
    rw_m2: list[tuple[Question, bool]],
    math_m1: list[tuple[Question, bool]],
    math_m2: list[tuple[Question, bool]],
) -> MockScoreResult:
    """Finalize routes, section/total scores, retake isolation flag, and priority sub-skills."""
    rw_route = route_module_2(rw_m1)
    math_route = route_module_2(math_m1)
    rw_score = score_mock_section(rw_route, rw_m1, rw_m2)
    math_score = score_mock_section(math_route, math_m1, math_m2)

    miss_counts = Counter(
        q.sub_skill
        for module in (rw_m1, rw_m2, math_m1, math_m2)
        for q, is_correct in module
        if not is_correct
    )
    priority_subskills = [sub_skill for sub_skill, _ in miss_counts.most_common()]

    return MockScoreResult(
        rw_route=rw_route,
        math_route=math_route,
        rw_score=rw_score,
        math_score=math_score,
        total_score=rw_score + math_score,
        apply_rating_updates=not attempt.is_retake,
        priority_subskills=priority_subskills,
    )


def build_pacing_report(item_timings: list[tuple[str, int, bool]]) -> PacingReport:
    """Summarize average seconds per item, >150s time sinks, and <20s rushed misses."""
    if not item_timings:
        return PacingReport(avg_seconds=0.0, time_sinks=[], rushed_misses=[])

    avg_seconds = sum(elapsed for _, elapsed, _ in item_timings) / len(item_timings)
    time_sinks = [qid for qid, elapsed, _ in item_timings if elapsed > 150]
    rushed_misses = [
        qid for qid, elapsed, is_correct in item_timings if not is_correct and elapsed < 20
    ]
    return PacingReport(
        avg_seconds=avg_seconds,
        time_sinks=time_sinks,
        rushed_misses=rushed_misses,
    )
