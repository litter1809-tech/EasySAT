"""Adaptive drill selector, Leitner spaced-review queue, and diagnostic picker."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import uuid

from easysat.models import Question, ReviewItem, SkillState, ensure_utc
from easysat.rating import sat_to_elo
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


def _tie(qid: str, seed: int | None) -> str:
    if seed is None:
        return qid
    return hashlib.blake2b(f"{seed}:{qid}".encode(), digest_size=8).hexdigest()


def _elo_jitter(qid: str, seed: int | None) -> float:
    if seed is None:
        return 0.0
    digest = hashlib.blake2b(f"j:{seed}:{qid}".encode(), digest_size=4).digest()
    return float((int.from_bytes(digest, "big") % 151) - 75)


def _target_score_to_elo(target_score: int) -> float:
    return max(1200.0, min(1850.0, sat_to_elo(target_score / 2.0)))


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
    fresh_by_subskill: dict[str, list[Question]] = {}
    for q in fresh:
        fresh_by_subskill.setdefault(q.sub_skill, []).append(q)

    for item in due_items:
        isomorphic = [
            q
            for q in fresh_by_subskill.get(item.sub_skill, ())
            if abs(q.band - item.band) <= 1 and q.id != item.question_id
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
    seed: int | None = None,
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
                    _tie(q.id, seed),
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
    seed: int | None = None,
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
    weakness_turn = sum(
        1
        for i in range(session_index)
        if (i % 20) not in _REVIEW_SLOTS and (i % 20) not in _STRETCH_SLOTS
    )
    chosen_sub = top[weakness_turn % min(3, len(top))]
    user_rating = _skill_rating(skills, chosen_sub)

    candidates = sorted(
        fresh_by_sub[chosen_sub],
        key=lambda q: (
            abs((q.band_elo + _elo_jitter(q.id, seed)) - (user_rating + 50.0)),
            q.id in recent_attempts,
            _tie(q.id, seed),
        ),
    )
    return SelectionResult(question=candidates[0], reason="weakness")


def _question_has_trap(question: Question, trap_type: str) -> bool:
    return bool(
        question.choices and any(choice.trap_type == trap_type for choice in question.choices)
    )


def _pick_for_trap(
    eligible: list[Question],
    skills: dict[str, SkillState],
    recent_attempts: dict[str, datetime],
    trap_filter: str,
) -> SelectionResult | None:
    min_dt = datetime.min.replace(tzinfo=timezone.utc)
    trap_eligible = [q for q in eligible if _question_has_trap(q, trap_filter)]
    trap_unseen = [q for q in trap_eligible if q.id not in recent_attempts]
    if trap_unseen:
        trap_unseen.sort(
            key=lambda q: (
                abs(q.band_elo - (_skill_rating(skills, q.sub_skill) + 50.0)),
                q.id,
            )
        )
        return SelectionResult(question=trap_unseen[0], reason="trap_target")

    matching_subskills = {q.sub_skill for q in trap_eligible}
    if matching_subskills:
        sub_unseen = [
            q for q in eligible if q.sub_skill in matching_subskills and q.id not in recent_attempts
        ]
        if sub_unseen:
            sub_unseen.sort(
                key=lambda q: (
                    abs(q.band_elo - (_skill_rating(skills, q.sub_skill) + 50.0)),
                    q.id,
                )
            )
            return SelectionResult(question=sub_unseen[0], reason="trap_subskill_fallback")

    matching_domains = {q.domain for q in trap_eligible}
    if matching_domains:
        dom_unseen = [
            q for q in eligible if q.domain in matching_domains and q.id not in recent_attempts
        ]
        if dom_unseen:
            dom_unseen.sort(
                key=lambda q: (
                    abs(q.band_elo - (_skill_rating(skills, q.sub_skill) + 50.0)),
                    q.id,
                )
            )
            return SelectionResult(question=dom_unseen[0], reason="trap_domain_fallback")

    if trap_eligible:
        oldest = min(
            trap_eligible,
            key=lambda q: (ensure_utc(recent_attempts.get(q.id, min_dt)), q.id),
        )
        return SelectionResult(question=oldest, reason="trap_pool_exhausted", exhausted_pool=True)

    return None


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
    trap_filter: str | None = None,
    elo_matched: bool = False,
    shuffle_seed: int | None = None,
) -> SelectionResult:
    """Select the next adaptive drill question using a 20-slot bucket schedule."""
    effective_section = "rw" if trap_filter else section_filter
    eligible = [
        q
        for q in questions
        if q.pool == "drill"
        and q.status == "active"
        and (effective_section is None or q.section == effective_section)
        and (subskill_filter is None or q.sub_skill == subskill_filter)
    ]
    if not eligible:
        return SelectionResult(question=None, reason="empty_pool")

    if trap_filter:
        trap_res = _pick_for_trap(eligible, skills, recent_attempts, trap_filter)
        if trap_res is not None:
            return trap_res

    now_utc = ensure_utc(now)
    fresh = [
        q
        for q in eligible
        if q.id not in recent_attempts
        or (now_utc - ensure_utc(recent_attempts[q.id])) >= timedelta(days=14)
    ]

    if elo_matched:
        section_elo = (
            _section_mean_rating(skills, effective_section)
            if effective_section
            else _DEFAULT_RATING
        )
        pool = fresh if fresh else eligible
        candidates = sorted(
            pool,
            key=lambda q: (
                q.id in recent_attempts,
                abs((q.band_elo + _elo_jitter(q.id, shuffle_seed)) - section_elo),
                _tie(q.id, shuffle_seed),
            ),
        )
        return SelectionResult(
            question=candidates[0],
            reason="elo_matched",
            exhausted_pool=not fresh,
        )

    slot = session_index % 20
    if slot in _REVIEW_SLOTS:
        primary = _pick_due_review(
            eligible,
            fresh,
            review_queue,
            recent_attempts,
            now_utc,
            section_filter,
            subskill_filter,
            allow_resurface=True,
        )
        if primary is not None:
            return primary
        res = _pick_weakness(fresh, skills, recent_attempts, target_score, session_index, seed=shuffle_seed)
        if res is not None:
            return res
    elif slot in _STRETCH_SLOTS:
        primary = _pick_recovery_or_stretch(fresh, skills, recent_attempts, band13_capped_sections, seed=shuffle_seed)
        if primary is not None:
            return primary
    else:
        primary = _pick_weakness(fresh, skills, recent_attempts, target_score, session_index, seed=shuffle_seed)
        if primary is not None:
            return primary

    res = _pick_due_review(
        eligible,
        fresh,
        review_queue,
        recent_attempts,
        now_utc,
        section_filter,
        subskill_filter,
        allow_resurface=False,
    )
    if res is not None:
        return res

    min_dt = datetime.min.replace(tzinfo=timezone.utc)
    oldest = min(eligible, key=lambda q: (ensure_utc(recent_attempts.get(q.id, min_dt)), _tie(q.id, shuffle_seed)))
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
