"""Adaptive drill selector, Leitner spaced-review queue, and diagnostic picker."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import uuid

from easysat.models import Question, ReviewItem, SkillState
from easysat.taxonomy import (
    BAND_ELO,
    DOMAINS,
    subskill_blueprint_weight,
    subskills_for_section,
)

_DEFAULT_RATING = 1250.0
_DEFAULT_RD = 250.0
_REVIEW_SLOTS = frozenset({0, 3, 6, 9, 12, 15, 18})
_STRETCH_SLOTS = frozenset({5, 13, 19})

_SUBSKILL_TO_SECTION: dict[str, str] = {
    sub: section
    for section in ("rw", "math")
    for sub in subskills_for_section(section)
}


@dataclass(frozen=True)
class SelectionResult:
    """Outcome of a single adaptive drill selection pass."""

    question: Question | None
    reason: str
    exhausted_pool: bool = False
    review_item_id: str | None = None


def _skill_rating(skills: dict[str, SkillState], sub_skill: str) -> float:
    state = skills.get(sub_skill)
    return state.rating if state is not None else _DEFAULT_RATING


def _skill_rd(skills: dict[str, SkillState], sub_skill: str) -> float:
    state = skills.get(sub_skill)
    return state.rd if state is not None else _DEFAULT_RD


def _section_mean_rating(skills: dict[str, SkillState], section: str) -> float:
    present = [skills[sub].rating for sub in subskills_for_section(section) if sub in skills]
    if not present:
        return _DEFAULT_RATING
    return sum(present) / len(present)


def _target_score_to_elo(target_score: int) -> float:
    raw = 900.0 + ((target_score / 2.0) - 400.0) * 2.25
    return max(1200.0, min(1850.0, raw))


def update_review_item(
    existing: ReviewItem | None,
    user_id: str,
    question: Question,
    is_correct: bool,
    now: datetime,
) -> ReviewItem | None:
    """Advance or reset a Leitner spaced-review item after an attempt."""
    if existing is None and is_correct:
        return None

    if not is_correct:
        if existing is None:
            return ReviewItem(
                id=str(uuid.uuid4()),
                user_id=user_id,
                question_id=question.id,
                sub_skill=question.sub_skill,
                band=question.band,
                interval_days=1,
                due_at=now + timedelta(days=1),
                repetitions=0,
                status="due",
            )
        return existing.model_copy(
            update={
                "interval_days": 1,
                "repetitions": 0,
                "due_at": now + timedelta(days=1),
                "status": "due",
            }
        )

    assert existing is not None
    if existing.repetitions == 0:
        return existing.model_copy(
            update={
                "repetitions": 1,
                "interval_days": 4,
                "due_at": now + timedelta(days=4),
                "status": "due",
            }
        )
    if existing.repetitions == 1:
        return existing.model_copy(
            update={
                "repetitions": 2,
                "interval_days": 10,
                "due_at": now + timedelta(days=10),
                "status": "due",
            }
        )
    return existing.model_copy(
        update={
            "repetitions": existing.repetitions + 1,
            "status": "graduated",
        }
    )


def _pick_due_review(
    eligible: list[Question],
    fresh: list[Question],
    review_queue: list[ReviewItem],
    recent_attempts: dict[str, datetime],
    now: datetime,
    section_filter: str | None,
    subskill_filter: str | None,
    *,
    allow_resurface: bool,
) -> SelectionResult | None:
    due_items = [
        item
        for item in review_queue
        if item.status == "due"
        and item.due_at <= now
        and (subskill_filter is None or item.sub_skill == subskill_filter)
        and (section_filter is None or _SUBSKILL_TO_SECTION.get(item.sub_skill) == section_filter)
    ]
    if not due_items:
        return None

    due_items.sort(key=lambda item: (item.due_at, item.id))
    eligible_by_id = {q.id: q for q in eligible}

    for item in due_items:
        isomorphic = [
            q
            for q in fresh
            if q.sub_skill == item.sub_skill
            and abs(q.band - item.band) <= 1
            and q.id != item.question_id
        ]
        if isomorphic:
            isomorphic.sort(
                key=lambda q: (
                    q.id in recent_attempts,
                    abs(q.band - item.band),
                    q.id,
                )
            )
            return SelectionResult(
                question=isomorphic[0],
                reason="spaced_review",
                review_item_id=item.id,
            )

        if allow_resurface:
            missed_q = eligible_by_id.get(item.question_id)
            if missed_q is not None:
                last_seen = recent_attempts.get(item.question_id)
                if last_seen is None or (now - last_seen) >= timedelta(hours=48):
                    return SelectionResult(
                        question=missed_q,
                        reason="spaced_review",
                        review_item_id=item.id,
                    )

    return None


def _pick_recovery_or_stretch(
    fresh: list[Question],
    skills: dict[str, SkillState],
    recent_attempts: dict[str, datetime],
    band13_capped_sections: set[str] | None,
) -> SelectionResult | None:
    if not fresh:
        return None

    if band13_capped_sections:
        recovery = [
            q
            for q in fresh
            if q.section in band13_capped_sections and 2 <= q.band <= 3
        ]
        if recovery:
            recovery.sort(
                key=lambda q: (
                    -_skill_rd(skills, q.sub_skill),
                    q.id in recent_attempts,
                    q.band,
                    q.id,
                )
            )
            return SelectionResult(question=recovery[0], reason="band13_recovery")

    section_means = {
        sec: _section_mean_rating(skills, sec)
        for sec in {q.section for q in fresh}
    }
    stretch = [
        q
        for q in fresh
        if section_means[q.section] >= 1400.0 and q.band >= 5
    ]
    if stretch:
        stretch.sort(
            key=lambda q: (
                -_skill_rd(skills, q.sub_skill),
                q.id in recent_attempts,
                abs(BAND_ELO[q.band] - (_skill_rating(skills, q.sub_skill) + 100.0)),
                q.id,
            )
        )
        return SelectionResult(question=stretch[0], reason="stretch_breadth")

    breadth = sorted(
        fresh,
        key=lambda q: (
            -_skill_rd(skills, q.sub_skill),
            q.id in recent_attempts,
            abs(BAND_ELO[q.band] - _skill_rating(skills, q.sub_skill)),
            q.id,
        ),
    )
    return SelectionResult(question=breadth[0], reason="stretch_breadth")


def _pick_weakness(
    fresh: list[Question],
    skills: dict[str, SkillState],
    recent_attempts: dict[str, datetime],
    target_score: int,
    session_index: int,
) -> SelectionResult | None:
    if not fresh:
        return None

    fresh_by_sub: dict[str, list[Question]] = {}
    for q in fresh:
        fresh_by_sub.setdefault(q.sub_skill, []).append(q)

    target_elo = _target_score_to_elo(target_score)
    scored: list[tuple[float, str]] = []
    for sub in fresh_by_sub:
        rating = _skill_rating(skills, sub)
        rd = _skill_rd(skills, sub)
        score = subskill_blueprint_weight(sub) * max(0.0, target_elo - rating) + rd * 0.25
        scored.append((score, sub))

    scored.sort(key=lambda entry: (-entry[0], entry[1]))
    top = [sub for _, sub in scored[:3]]
    chosen_sub = top[session_index % min(3, len(top))]
    user_rating = _skill_rating(skills, chosen_sub)

    candidates = sorted(
        fresh_by_sub[chosen_sub],
        key=lambda q: (
            abs(q.band_elo - (user_rating + 50.0)),
            q.id in recent_attempts,
            q.id,
        ),
    )
    return SelectionResult(question=candidates[0], reason="weakness")


def select_next_drill(
    questions: list[Question],
    skills: dict[str, SkillState],
    review_queue: list[ReviewItem],
    recent_attempts: dict[str, datetime],
    target_score: int,
    session_index: int,
    now: datetime,
    section_filter: str | None = None,
    subskill_filter: str | None = None,
    band13_capped_sections: set[str] | None = None,
) -> SelectionResult:
    """Select the next adaptive drill question using a 20-slot bucket schedule."""
    eligible = [
        q
        for q in questions
        if q.pool == "drill"
        and q.status == "active"
        and (section_filter is None or q.section == section_filter)
        and (subskill_filter is None or q.sub_skill == subskill_filter)
    ]
    if not eligible:
        return SelectionResult(question=None, reason="empty_pool")

    fresh = [
        q
        for q in eligible
        if q.id not in recent_attempts or (now - recent_attempts[q.id]) >= timedelta(days=14)
    ]

    slot = session_index % 20
    if slot in _REVIEW_SLOTS:
        primary = _pick_due_review(
            eligible,
            fresh,
            review_queue,
            recent_attempts,
            now,
            section_filter,
            subskill_filter,
            allow_resurface=True,
        )
        if primary is not None:
            return primary
        fallback_order = ("weakness", "stretch")
    elif slot in _STRETCH_SLOTS:
        primary = _pick_recovery_or_stretch(fresh, skills, recent_attempts, band13_capped_sections)
        if primary is not None:
            return primary
        fallback_order = ("weakness", "review")
    else:
        primary = _pick_weakness(fresh, skills, recent_attempts, target_score, session_index)
        if primary is not None:
            return primary
        fallback_order = ("stretch", "review")

    for step in fallback_order:
        if step == "weakness":
            res = _pick_weakness(fresh, skills, recent_attempts, target_score, session_index)
        elif step == "stretch":
            res = _pick_recovery_or_stretch(fresh, skills, recent_attempts, band13_capped_sections)
        else:
            res = _pick_due_review(
                eligible,
                fresh,
                review_queue,
                recent_attempts,
                now,
                section_filter,
                subskill_filter,
                allow_resurface=False,
            )
        if res is not None:
            return res

    min_dt = datetime.min.replace(tzinfo=now.tzinfo if now.tzinfo is not None else timezone.utc)
    oldest = min(eligible, key=lambda q: (recent_attempts.get(q.id, min_dt), q.id))
    return SelectionResult(question=oldest, reason="pool_exhausted", exhausted_pool=True)


def select_next_diagnostic(
    questions: list[Question],
    completed_ids: set[str],
    section: str,
    covered_domains: list[str],
    target_band: int,
) -> Question | None:
    """Select the next diagnostic drill question prioritizing uncovered domains."""
    valid_sections = {spec.section for spec in DOMAINS.values()}
    if section not in valid_sections:
        raise ValueError(f"Unknown section: {section!r}")

    candidates = [
        q
        for q in questions
        if q.pool == "drill"
        and q.status == "active"
        and q.section == section
        and q.id not in completed_ids
    ]
    if not candidates:
        return None

    domain_counts = Counter(covered_domains)
    candidates.sort(
        key=lambda q: (
            domain_counts.get(q.domain, 0),
            abs(q.band - target_band),
            q.id,
        )
    )
    return candidates[0]
