from __future__ import annotations

from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import uuid

import pytest
from streamlit.testing.v1 import AppTest

from easysat.db import AuthResult
from easysat.legal import (
    PRIVACY_POLICY_MD,
    TERMS_OF_SERVICE_MD,
    TOS_VERSION,
    TRADEMARK_DISCLAIMER,
)
from easysat.mock_engine import MockScoreResult, finalize_mock
from easysat.models import (
    BluebookLog,
    MicroLesson,
    MockAttempt,
    MockExam,
    MockExamItem,
    Question,
    ReviewItem,
    ScoreEstimate,
    SkillState,
)
from easysat.rating import (
    clamp_elapsed_seconds,
    estimate_scores,
    seed_section_skills_from_diagnostic,
    update_skill_state,
)
from easysat.selector import update_review_item
from easysat.taxonomy import DOMAINS, ERROR_REASONS, SUBSKILLS
from easysat.ui.styles import (
    sanitize_stimulus_html,
    sanitize_svg,
)

APP_PATH = Path(__file__).resolve().parent.parent / "app.py"
SEED_ROOT = Path(__file__).resolve().parent.parent / "content" / "seed"


def _load_seed_drill_questions() -> list[Question]:
    raw = json.loads((SEED_ROOT / "starter_drills.json").read_text(encoding="utf-8"))
    return [Question.model_validate(row) for row in raw]


def _load_seed_micro_lessons() -> dict[str, MicroLesson]:
    raw = json.loads((SEED_ROOT / "micro_lessons.json").read_text(encoding="utf-8"))
    lessons = [MicroLesson.model_validate(row) for row in raw]
    return {lesson.sub_skill: lesson for lesson in lessons}


def _load_seed_smoke_mock() -> tuple[MockExam, list[Question], list[MockExamItem]]:
    raw = json.loads((SEED_ROOT / "smoke_mock.json").read_text(encoding="utf-8"))
    exam = MockExam.model_validate(raw["mock_exam"])
    questions = [Question.model_validate(row) for row in raw["questions"]]
    items = [MockExamItem.model_validate(row) for row in raw["items"]]
    return exam, questions, items


class FakeAppDB:
    """In-memory EasySATDB double for Streamlit AppTest integration flows."""

    def __init__(self) -> None:
        self.profiles: dict[str, dict] = {}
        self.questions: list[Question] = _load_seed_drill_questions()
        self.micro_lessons: dict[str, MicroLesson] = _load_seed_micro_lessons()
        smoke_exam, smoke_questions, smoke_items = _load_seed_smoke_mock()
        self.mock_exams: list[MockExam] = [smoke_exam]
        self.mock_questions: dict[str, Question] = {q.id: q for q in smoke_questions}
        self.mock_exam_items: list[MockExamItem] = smoke_items
        self.skill_states: dict[tuple[str, str], SkillState] = {}
        self.review_queue: dict[tuple[str, str], ReviewItem] = {}
        self.attempts: list[dict] = []
        self.mock_attempts: list[MockAttempt] = []
        self.score_snapshots: list[dict] = []
        self.bluebook_logs: list[BluebookLog] = []
        self.question_flags: dict[tuple[str, str], dict] = {}
        self.sign_up_calls: list[dict] = []
        self.sign_in_calls: list[dict] = []
        self.reset_calls: list[dict] = []
        self.update_password_calls: list[str] = []
        self.sign_out_calls: int = 0
        self.delete_account_tokens: list[str] = []
        self.next_sign_up_result: AuthResult | None = None
        self.next_sign_in_result: AuthResult | None = None
        self.get_profile_error: Exception | None = None

    def sign_up(
        self,
        email: str,
        password: str,
        target_score: int = 1500,
        tos_version: str = "1.0",
    ) -> AuthResult:
        self.sign_up_calls.append(
            {
                "email": email,
                "password_len": len(password),
                "target_score": target_score,
                "tos_version": tos_version,
            }
        )
        if self.next_sign_up_result is not None:
            return self.next_sign_up_result
        uid = "user-new-1"
        self.profiles[uid] = {
            "user_id": uid,
            "target_score": int(target_score),
            "diagnostic_completed": False,
            "tos_version": tos_version,
        }
        return AuthResult(
            ok=True,
            user_id=uid,
            email=email.strip(),
            access_token=None,
            refresh_token=None,
            needs_email_confirmation=True,
        )

    def sign_in(self, email: str, password: str) -> AuthResult:
        self.sign_in_calls.append({"email": email, "password_len": len(password)})
        if self.next_sign_in_result is not None:
            return self.next_sign_in_result
        return AuthResult(ok=False, error="Invalid email or password")

    def reset_password(self, email: str, redirect_to: str | None = None) -> None:
        self.reset_calls.append({"email": email, "redirect_to": redirect_to})

    def update_password(self, new_password: str) -> None:
        if len(new_password) < 8:
            raise ValueError("Password must be at least 8 characters.")
        self.update_password_calls.append(f"len={len(new_password)}")

    def sign_out(self) -> None:
        self.sign_out_calls += 1

    def get_profile(self, user_id: str) -> dict:
        if self.get_profile_error is not None:
            raise self.get_profile_error
        return dict(self.profiles.get(user_id, {}))

    def update_target_score(self, user_id: str, target_score: int) -> None:
        if not (400 <= target_score <= 1600):
            raise ValueError("target_score must be between 400 and 1600.")
        profile = self.profiles.setdefault(
            user_id, {"user_id": user_id, "diagnostic_completed": False}
        )
        profile["target_score"] = int(target_score)

    def mark_diagnostic_completed(self, user_id: str) -> None:
        profile = self.profiles.setdefault(
            user_id, {"user_id": user_id, "target_score": 1500}
        )
        profile["diagnostic_completed"] = True

    def list_drill_questions(self, section: str | None = None) -> list[Question]:
        return [
            q
            for q in self.questions
            if q.pool == "drill"
            and q.status == "active"
            and (section is None or q.section == section)
        ]

    def get_micro_lesson(self, sub_skill: str) -> MicroLesson | None:
        return self.micro_lessons.get(sub_skill)

    def get_skill_states(self, user_id: str) -> dict[str, SkillState]:
        return {
            sub: state
            for (uid, sub), state in self.skill_states.items()
            if uid == user_id
        }

    def get_review_queue(self, user_id: str) -> list[ReviewItem]:
        items = [
            item
            for (uid, _), item in self.review_queue.items()
            if uid == user_id
        ]
        return sorted(items, key=lambda item: item.due_at)

    def get_recent_attempt_timestamps(
        self, user_id: str, days: int = 14
    ) -> dict[str, datetime]:
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        latest: dict[str, datetime] = {}
        for att in self.attempts:
            if att["user_id"] != user_id:
                continue
            ts = att["created_at"]
            if ts < cutoff:
                continue
            qid = att["question_id"]
            if qid not in latest or ts > latest[qid]:
                latest[qid] = ts
        return latest

    def get_recent_band13_outcomes(
        self, user_id: str, limit: int = 15
    ) -> dict[str, list[bool]]:
        if limit <= 0:
            return {"rw": [], "math": []}
        retake_ids = {
            ma.id
            for ma in self.mock_attempts
            if ma.user_id == user_id and ma.is_retake
        }
        q_map = {**{q.id: q for q in self.questions}, **self.mock_questions}
        outcomes: dict[str, list[bool]] = {"rw": [], "math": []}
        ordered = sorted(
            self.attempts,
            key=lambda a: (a["created_at"], a["id"]),
            reverse=True,
        )
        for att in ordered:
            if att["user_id"] != user_id or att.get("mock_attempt_id") in retake_ids:
                continue
            q = q_map.get(att["question_id"])
            if q is None or q.band > 3:
                continue
            if len(outcomes[q.section]) < limit:
                outcomes[q.section].append(bool(att["is_correct"]))
            if len(outcomes["rw"]) >= limit and len(outcomes["math"]) >= limit:
                break
        return outcomes

    def get_attempt_counts(self, user_id: str) -> tuple[int, int]:
        retake_ids = {
            ma.id
            for ma in self.mock_attempts
            if ma.user_id == user_id and ma.is_retake
        }
        q_map = {**{q.id: q for q in self.questions}, **self.mock_questions}
        rw = 0
        math = 0
        for att in self.attempts:
            if att["user_id"] != user_id or att.get("mock_attempt_id") in retake_ids:
                continue
            q = q_map.get(att["question_id"])
            if q is None:
                continue
            if q.section == "rw":
                rw += 1
            elif q.section == "math":
                math += 1
        return rw, math

    def get_performance_diagnostics(self, user_id: str) -> dict:
        retake_ids = {
            ma.id
            for ma in self.mock_attempts
            if ma.user_id == user_id and ma.is_retake
        }
        q_map = {**{q.id: q for q in self.questions}, **self.mock_questions}
        subskill_counts: dict[str, list[int]] = {}
        domain_counts: dict[str, list[int]] = {}
        trap_counter: Counter[str] = Counter()
        for att in self.attempts:
            if att["user_id"] != user_id or att.get("mock_attempt_id") in retake_ids:
                continue
            q = q_map.get(att["question_id"])
            if q is None:
                continue
            is_correct = bool(att["is_correct"])
            sb = subskill_counts.setdefault(q.sub_skill, [0, 0])
            sb[1] += 1
            if is_correct:
                sb[0] += 1
            db = domain_counts.setdefault(q.domain, [0, 0])
            db[1] += 1
            if is_correct:
                db[0] += 1
            if q.section == "rw" and not is_correct and q.choices:
                selected = att.get("selected_answer")
                for choice in q.choices:
                    if choice.key == selected and choice.trap_type:
                        trap_counter[choice.trap_type] += 1
                        break
        ordered_traps = dict(
            sorted(trap_counter.items(), key=lambda kv: (-kv[1], kv[0]))
        )
        return {
            "subskill_accuracy": {k: (v[0], v[1]) for k, v in subskill_counts.items()},
            "domain_accuracy": {k: (v[0], v[1]) for k, v in domain_counts.items()},
            "rw_trap_counts": ordered_traps,
        }

    def count_drill_attempts(
        self, user_id: str, since: datetime | None = None
    ) -> int:
        since_utc = (
            since.replace(tzinfo=timezone.utc)
            if (since is not None and since.tzinfo is None)
            else (since.astimezone(timezone.utc) if since is not None else None)
        )
        return sum(
            1
            for att in self.attempts
            if att["user_id"] == user_id
            and att["mode"] == "drill"
            and (since_utc is None or att["created_at"] > since_utc)
        )

    def record_drill_attempt(
        self,
        user_id: str,
        question: Question,
        selected_answer: str,
        is_correct: bool,
        elapsed_seconds: int,
        now: datetime | None = None,
        review_item_id: str | None = None,
    ) -> tuple[str, SkillState]:
        if question.pool != "drill":
            raise ValueError("Drill attempts can only record pool='drill' questions.")
        now_dt = now or datetime.now(timezone.utc)
        clamped_elapsed = clamp_elapsed_seconds(elapsed_seconds)
        attempt_id = str(uuid.uuid4())
        self.attempts.append(
            {
                "id": attempt_id,
                "user_id": user_id,
                "question_id": question.id,
                "mode": "drill",
                "mock_attempt_id": None,
                "selected_answer": selected_answer,
                "is_correct": bool(is_correct),
                "elapsed_seconds": clamped_elapsed,
                "error_reason": None,
                "created_at": now_dt,
            }
        )
        cur_state = self.skill_states.get((user_id, question.sub_skill)) or SkillState(
            user_id=user_id,
            sub_skill=question.sub_skill,
            updated_at=now_dt,
        )
        updated_state = update_skill_state(
            cur_state,
            band=question.band,
            is_correct=is_correct,
            elapsed_seconds=clamped_elapsed,
            target_seconds=question.target_seconds,
            now=now_dt,
        )
        self.skill_states[(user_id, question.sub_skill)] = updated_state

        existing_review: ReviewItem | None = None
        if review_item_id:
            for (uid, _), item in self.review_queue.items():
                if uid == user_id and item.id == review_item_id:
                    existing_review = item
                    break
        if existing_review is None:
            existing_review = self.review_queue.get((user_id, question.id))

        updated_review = update_review_item(
            existing_review, user_id, question, is_correct, now_dt
        )
        if updated_review is not None:
            self.review_queue[(user_id, updated_review.question_id)] = updated_review
            if (
                not is_correct
                and existing_review is not None
                and review_item_id
                and existing_review.id == review_item_id
                and updated_review.question_id != question.id
            ):
                iso_existing = self.review_queue.get((user_id, question.id))
                if iso_existing is not None:
                    iso_reset = update_review_item(
                        iso_existing, user_id, question, is_correct=False, now=now_dt
                    )
                    if iso_reset is not None:
                        self.review_queue[(user_id, question.id)] = iso_reset

        drill_count = sum(
            1
            for a in self.attempts
            if a["user_id"] == user_id and a["mode"] == "drill"
        )
        if drill_count > 0 and drill_count % 10 == 0:
            est = estimate_scores(
                self.get_skill_states(user_id),
                self.get_recent_band13_outcomes(user_id),
                *self.get_attempt_counts(user_id),
            )
            if est.unlocked:
                self.score_snapshots.append(
                    {
                        "id": str(uuid.uuid4()),
                        "user_id": user_id,
                        "source": "drill_milestone",
                        "rw_score": est.rw_score,
                        "math_score": est.math_score,
                        "total_score": est.total_score,
                        "uncertainty": est.total_uncertainty,
                        "created_at": now_dt.isoformat(),
                    }
                )
        return attempt_id, updated_state

    def update_attempt_error_reason(
        self, attempt_id: str, user_id: str, reason: str
    ) -> None:
        for att in self.attempts:
            if att["id"] == attempt_id and att["user_id"] == user_id:
                att["error_reason"] = reason
                break

    def flag_question(self, user_id: str, question_id: str, reason: str) -> None:
        self.question_flags[(user_id, question_id)] = {
            "user_id": user_id,
            "question_id": question_id,
            "reason": reason.strip(),
        }

    def save_diagnostic_completion(
        self,
        user_id: str,
        rw_results: list[tuple[Question, str, bool, int]],
        math_results: list[tuple[Question, str, bool, int]],
        now: datetime | None = None,
    ) -> ScoreEstimate:
        now_dt = now or datetime.now(timezone.utc)
        all_results = [*rw_results, *math_results]
        for q, selected, is_correct, elapsed in all_results:
            self.attempts.append(
                {
                    "id": str(uuid.uuid4()),
                    "user_id": user_id,
                    "question_id": q.id,
                    "mode": "diagnostic",
                    "mock_attempt_id": None,
                    "selected_answer": selected,
                    "is_correct": bool(is_correct),
                    "elapsed_seconds": clamp_elapsed_seconds(elapsed),
                    "error_reason": None,
                    "created_at": now_dt,
                }
            )
        for sec, sec_results in (("rw", rw_results), ("math", math_results)):
            if not sec_results:
                continue
            seeded = seed_section_skills_from_diagnostic(
                user_id,
                sec,
                [
                    (
                        q.sub_skill,
                        q.band,
                        is_correct,
                        clamp_elapsed_seconds(elapsed),
                        q.target_seconds,
                    )
                    for q, _, is_correct, elapsed in sec_results
                ],
                now_dt,
            )
            results_by_sub: dict[str, list[tuple[Question, bool, int]]] = {}
            for q, _, is_correct, elapsed in sec_results:
                results_by_sub.setdefault(q.sub_skill, []).append(
                    (q, is_correct, clamp_elapsed_seconds(elapsed))
                )
            for st_obj in seeded:
                prior = self.skill_states.get((user_id, st_obj.sub_skill))
                if prior is not None and prior.attempts_count > 0:
                    diag_items = results_by_sub.get(st_obj.sub_skill)
                    if diag_items:
                        cur = prior
                        for q, is_correct, clamped_elapsed in diag_items:
                            cur = update_skill_state(
                                cur,
                                band=q.band,
                                is_correct=is_correct,
                                elapsed_seconds=clamped_elapsed,
                                target_seconds=q.target_seconds,
                                now=now_dt,
                            )
                        self.skill_states[(user_id, st_obj.sub_skill)] = cur
                else:
                    self.skill_states[(user_id, st_obj.sub_skill)] = st_obj
        for q, _, is_correct, _ in all_results:
            if not is_correct:
                existing_review = self.review_queue.get((user_id, q.id))
                updated_review = update_review_item(
                    existing_review, user_id, q, is_correct=False, now=now_dt
                )
                if updated_review is not None:
                    self.review_queue[(user_id, q.id)] = updated_review

        self.mark_diagnostic_completed(user_id)
        est = estimate_scores(
            self.get_skill_states(user_id),
            self.get_recent_band13_outcomes(user_id),
            *self.get_attempt_counts(user_id),
        )
        if est.unlocked:
            self.score_snapshots.append(
                {
                    "id": str(uuid.uuid4()),
                    "user_id": user_id,
                    "source": "diagnostic",
                    "rw_score": est.rw_score,
                    "math_score": est.math_score,
                    "total_score": est.total_score,
                    "uncertainty": est.total_uncertainty,
                    "created_at": now_dt.isoformat(),
                }
            )
        return est

    def list_mock_exams(self) -> list[MockExam]:
        return sorted(
            [exam for exam in self.mock_exams if exam.is_published],
            key=lambda e: e.sort_order,
        )

    def get_mock_module_questions(
        self, mock_exam_id: str, section: str, module_key: str
    ) -> list[Question]:
        items = sorted(
            [
                it
                for it in self.mock_exam_items
                if it.mock_exam_id == mock_exam_id
                and it.section == section
                and it.module_key == module_key
            ],
            key=lambda it: it.position,
        )
        return [
            self.mock_questions[it.question_id]
            for it in items
            if it.question_id in self.mock_questions
        ]

    def start_or_resume_mock(
        self,
        user_id: str,
        mock_exam_id: str,
        allow_retake: bool = False,
        now: datetime | None = None,
    ) -> MockAttempt:
        now_dt = now or datetime.now(timezone.utc)
        existing = self.list_mock_attempts(user_id)
        for ma in existing:
            if ma.mock_exam_id == mock_exam_id and ma.status == "in_progress":
                return ma
        has_completed = any(
            ma.mock_exam_id == mock_exam_id and ma.status == "completed"
            for ma in existing
        )
        if has_completed and not allow_retake:
            raise ValueError(
                "Mock exam already completed; explicit retake confirmation is required."
            )
        attempt = MockAttempt(
            id=str(uuid.uuid4()),
            user_id=user_id,
            mock_exam_id=mock_exam_id,
            is_retake=has_completed,
            status="in_progress",
            current_stage="rw_m1",
            stage_started_at=now_dt,
            draft_answers_json={},
            started_at=now_dt,
        )
        self.mock_attempts.append(attempt)
        return attempt

    def save_mock_draft(
        self, mock_attempt_id: str, draft_answers: dict[str, dict]
    ) -> None:
        for idx, ma in enumerate(self.mock_attempts):
            if ma.id == mock_attempt_id:
                self.mock_attempts[idx] = ma.model_copy(
                    update={"draft_answers_json": {k: dict(v) for k, v in draft_answers.items()}}
                )
                return

    def advance_mock_stage(
        self,
        mock_attempt_id: str,
        next_stage: str,
        now: datetime | None = None,
        rw_route: str | None = None,
        math_route: str | None = None,
    ) -> MockAttempt:
        now_dt = now or datetime.now(timezone.utc)
        for idx, ma in enumerate(self.mock_attempts):
            if ma.id == mock_attempt_id:
                updates: dict = {
                    "current_stage": next_stage,
                    "stage_started_at": now_dt,
                }
                if rw_route is not None:
                    updates["rw_route"] = rw_route
                if math_route is not None:
                    updates["math_route"] = math_route
                updated = ma.model_copy(update=updates)
                self.mock_attempts[idx] = updated
                return updated
        raise KeyError(f"Unknown mock_attempt_id: {mock_attempt_id}")

    def complete_mock(
        self,
        attempt: MockAttempt,
        rw_m1: list[tuple[Question, str, bool, int]],
        rw_m2: list[tuple[Question, str, bool, int]],
        math_m1: list[tuple[Question, str, bool, int]],
        math_m2: list[tuple[Question, str, bool, int]],
        now: datetime | None = None,
    ) -> MockScoreResult:
        if attempt.status == "abandoned":
            raise ValueError("Cannot complete an abandoned mock attempt.")
        now_dt = now or datetime.now(timezone.utc)
        result = finalize_mock(
            attempt,
            [(q, ok) for q, _, ok, _ in rw_m1],
            [(q, ok) for q, _, ok, _ in rw_m2],
            [(q, ok) for q, _, ok, _ in math_m1],
            [(q, ok) for q, _, ok, _ in math_m2],
        )
        idx = next(
            (i for i, ma in enumerate(self.mock_attempts) if ma.id == attempt.id and ma.status == "in_progress"),
            None,
        )
        if idx is None:
            return replace(result, apply_rating_updates=False)

        self.mock_attempts[idx] = self.mock_attempts[idx].model_copy(
            update={
                "status": "completed",
                "current_stage": "done",
                "rw_route": result.rw_route,
                "math_route": result.math_route,
                "rw_score": result.rw_score,
                "math_score": result.math_score,
                "total_score": result.total_score,
                "completed_at": now_dt,
            }
        )
        all_items = [*rw_m1, *rw_m2, *math_m1, *math_m2]
        for q, selected, is_correct, elapsed in all_items:
            self.attempts.append(
                {
                    "id": str(uuid.uuid4()),
                    "user_id": attempt.user_id,
                    "question_id": q.id,
                    "mode": "mock",
                    "mock_attempt_id": attempt.id,
                    "selected_answer": selected,
                    "is_correct": bool(is_correct),
                    "elapsed_seconds": clamp_elapsed_seconds(elapsed),
                    "error_reason": None,
                    "created_at": now_dt,
                }
            )
        if result.apply_rating_updates:
            for q, _, is_correct, elapsed in all_items:
                cur = self.skill_states.get((attempt.user_id, q.sub_skill)) or SkillState(
                    user_id=attempt.user_id,
                    sub_skill=q.sub_skill,
                    updated_at=now_dt,
                )
                self.skill_states[(attempt.user_id, q.sub_skill)] = update_skill_state(
                    cur,
                    band=q.band,
                    is_correct=is_correct,
                    elapsed_seconds=elapsed,
                    target_seconds=q.target_seconds,
                    now=now_dt,
                    k_multiplier=1.5,
                )
            est = estimate_scores(
                self.get_skill_states(attempt.user_id),
                self.get_recent_band13_outcomes(attempt.user_id),
                *self.get_attempt_counts(attempt.user_id),
            )
            self.score_snapshots.append(
                {
                    "id": str(uuid.uuid4()),
                    "user_id": attempt.user_id,
                    "source": "mock",
                    "rw_score": result.rw_score,
                    "math_score": result.math_score,
                    "total_score": result.total_score,
                    "uncertainty": est.total_uncertainty if est.unlocked and est.total_uncertainty is not None else 30,
                    "created_at": now_dt.isoformat(),
                }
            )
        return result

    def list_mock_attempts(self, user_id: str) -> list[MockAttempt]:
        attempts = [ma for ma in self.mock_attempts if ma.user_id == user_id]
        attempts.sort(key=lambda ma: ma.started_at, reverse=True)
        return attempts

    def add_bluebook_log(
        self,
        user_id: str,
        test_name: str,
        rw_score: int,
        math_score: int,
        weak_domains: list[str],
        notes: str,
        taken_at: datetime,
    ) -> BluebookLog:
        log = BluebookLog(
            id=str(uuid.uuid4()),
            user_id=user_id,
            test_name=test_name.strip(),
            rw_score=rw_score,
            math_score=math_score,
            weak_domains=list(weak_domains),
            notes=notes,
            taken_at=taken_at,
        )
        self.bluebook_logs.append(log)
        return log

    def list_score_snapshots(self, user_id: str) -> list[dict]:
        snaps = [dict(s) for s in self.score_snapshots if s["user_id"] == user_id]
        snaps.sort(key=lambda s: str(s["created_at"]))
        return snaps

    def list_bluebook_logs(self, user_id: str) -> list[BluebookLog]:
        logs = [log for log in self.bluebook_logs if log.user_id == user_id]
        logs.sort(key=lambda log: log.taken_at, reverse=True)
        return logs

    def export_user_data(self, user_id: str) -> dict:
        return {
            "exported_at": "2026-12-05T12:00:00+00:00",
            "profile": self.get_profile(user_id),
            "attempts": [dict(a) for a in self.attempts if a["user_id"] == user_id],
            "bluebook_logs": [
                log.model_dump(mode="json") for log in self.list_bluebook_logs(user_id)
            ],
        }

    def delete_user_account(self, access_token: str) -> None:
        if not access_token or not access_token.strip():
            raise ValueError("Missing access token for account deletion.")
        self.delete_account_tokens.append(access_token)


def _button_by_label(buttons, label: str):
    matches = [b for b in buttons if b.label == label]
    assert matches, f"No button with label {label!r} in {[b.label for b in buttons]}"
    return matches[0]


def test_legal_copy_includes_mandatory_trademark_disclaimer_and_privacy_terms():
    assert TOS_VERSION == "1.0"
    assert (
        TRADEMARK_DISCLAIMER
        == "SAT® and Bluebook™ are trademarks registered by the College Board, which is not affiliated with, and does not endorse, EasySAT."
    )
    assert TRADEMARK_DISCLAIMER in TERMS_OF_SERVICE_MD
    lower_priv = PRIVACY_POLICY_MD.lower()
    assert "never sold" in lower_priv or "do not sell" in lower_priv
    assert "export" in lower_priv or "download" in lower_priv
    assert "delet" in lower_priv


def test_stimulus_and_svg_sanitizers_strip_xss_vectors():
    safe = sanitize_stimulus_html(
        "The <u>author's</u> <em>main</em> <strong>claim</strong><br/>"
        '<script>alert(1)</script><u onclick="evil()">x</u>'
        '<iframe src="https://evil.example"></iframe>'
    )
    assert "<u>author's</u>" in safe
    assert "<em>main</em>" in safe
    assert "<strong>claim</strong>" in safe
    assert "<br/>" in safe
    assert "<script>" not in safe
    assert "<u onclick" not in safe
    assert "<iframe" not in safe

    # Malformed XML/HTML SVG payloads are rejected outright
    malformed_svg = (
        '<svg viewBox="0 0 100 100" onload="alert(1)">'
        "<script>alert(2)</script>"
        "<scr<script>alert(2)</script>ipt>alert(2)</script>"
        '<a xlink:href="javascript:alert(3)"><circle cx="50" cy="50" r="10" onclick="evil()"/></a>'
        "</svg>"
    )
    assert sanitize_svg(malformed_svg) == ""

    # Valid XML containing <script> and on*= strips unsafe tags/attrs while keeping geometry
    valid_xml_dirty_svg = (
        '<svg viewBox="0 0 100 100" onload="alert(1)">'
        "<script>alert(2)</script>"
        '<circle cx="50" cy="50" r="10" onclick="evil()"/>'
        "</svg>"
    )
    safe_svg = sanitize_svg(valid_xml_dirty_svg)
    lower_svg = safe_svg.lower()
    assert "<svg" in lower_svg
    assert "<circle" in lower_svg
    assert "<script" not in lower_svg
    assert "onload" not in lower_svg
    assert "onclick" not in lower_svg


def test_unauthenticated_visitor_works_without_secrets_and_shows_signup_gate():
    at = AppTest.from_file(APP_PATH, default_timeout=10).run()
    assert not at.exception
    markdown_text = "\n".join(m.value for m in at.markdown)
    assert "save your progress" in markdown_text.lower()
    assert "13" in "\n".join(c.label for c in at.checkbox)


def test_signup_validation_requires_tos_and_8_char_password_and_never_stores_password():
    fake_db = FakeAppDB()
    at = AppTest.from_file(APP_PATH, default_timeout=10)
    at.session_state["_test_db"] = fake_db
    at.run()
    assert not at.exception

    # Attempt signup with unchecked 13+ / ToS box -> blocked and clears password keys
    at.text_input(key="signup_email").set_value("student@example.com")
    at.text_input(key="signup_password").set_value("strongpass1")
    at.text_input(key="signup_confirm_password").set_value("strongpass1")
    at.button(key="signup_submit").click().run()
    assert not at.exception
    assert len(fake_db.sign_up_calls) == 0
    assert any("13" in e.value or "terms" in e.value.lower() for e in at.error)
    assert at.session_state["signup_password"] == ""
    assert at.session_state["signup_confirm_password"] == ""

    # Check ToS box but provide < 8 char password -> blocked and clears password keys
    at.checkbox(key="signup_tos_accepted").check()
    at.text_input(key="signup_password").set_value("short7")
    at.text_input(key="signup_confirm_password").set_value("short7")
    at.button(key="signup_submit").click().run()
    assert not at.exception
    assert len(fake_db.sign_up_calls) == 0
    assert any("8" in e.value for e in at.error)
    assert at.session_state["signup_password"] == ""
    assert at.session_state["signup_confirm_password"] == ""

    # Mismatched confirm password -> blocked and clears password keys
    at.text_input(key="signup_password").set_value("strongpass1")
    at.text_input(key="signup_confirm_password").set_value("different1")
    at.button(key="signup_submit").click().run()
    assert not at.exception
    assert len(fake_db.sign_up_calls) == 0
    assert any("match" in e.value.lower() for e in at.error)
    assert at.session_state["signup_password"] == ""
    assert at.session_state["signup_confirm_password"] == ""

    # Valid signup -> calls db.sign_up and shows verification message
    at.text_input(key="signup_password").set_value("strongpass1")
    at.text_input(key="signup_confirm_password").set_value("strongpass1")
    at.button(key="signup_submit").click().run()
    assert not at.exception
    assert len(fake_db.sign_up_calls) == 1
    assert fake_db.sign_up_calls[0]["tos_version"] == TOS_VERSION
    assert any("confirm" in s.value.lower() or "email" in s.value.lower() for s in at.success)

    # Verify password is never retained in session_state after submission
    for k in ("signup_password", "signup_confirm_password"):
        assert not at.session_state[k] if k in at.session_state else True


def test_login_generic_error_and_successful_login_without_password_in_session_state():
    fake_db = FakeAppDB()
    at = AppTest.from_file(APP_PATH, default_timeout=10)
    at.session_state["_test_db"] = fake_db
    at.run()

    # Failed login shows generic error and clears login_password
    at.text_input(key="login_email").set_value("student@example.com")
    at.text_input(key="login_password").set_value("wrongpass1")
    at.button(key="login_submit").click().run()
    assert not at.exception
    assert any("Invalid email or password" in e.value for e in at.error)
    assert "user" not in at.session_state
    assert at.session_state["login_password"] == ""

    # Successful login sets user + tokens and clears password from session_state
    fake_db.profiles["u-1"] = {
        "user_id": "u-1",
        "target_score": 1520,
        "diagnostic_completed": False,
        "tos_version": "1.0",
    }
    fake_db.next_sign_in_result = AuthResult(
        ok=True,
        user_id="u-1",
        email="student@example.com",
        access_token="jwt-abc",
        refresh_token="ref-xyz",
    )
    at.text_input(key="login_email").set_value("student@example.com")
    at.text_input(key="login_password").set_value("correctpass9")
    at.button(key="login_submit").click().run()
    assert not at.exception
    assert at.session_state["user"] == {"id": "u-1", "email": "student@example.com"}
    assert at.session_state["access_token"] == "jwt-abc"
    assert at.session_state["refresh_token"] == "ref-xyz"
    assert "login_password" not in at.session_state


def test_legal_footer_accessible_pre_and_post_login():
    fake_db = FakeAppDB()
    at = AppTest.from_file(APP_PATH, default_timeout=10)
    at.session_state["_test_db"] = fake_db
    at.run()

    # Pre-login footer -> Terms of Service
    at.button(key="footer_tos_btn").click().run()
    assert not at.exception
    assert TRADEMARK_DISCLAIMER in "\n".join(m.value for m in at.markdown)

    # Pre-login footer -> Privacy Policy
    at.button(key="footer_privacy_btn").click().run()
    assert not at.exception
    assert "never sold" in "\n".join(m.value for m in at.markdown).lower()

    # Post-login footer -> Terms of Service
    fake_db.profiles["u-1"] = {"user_id": "u-1", "target_score": 1500, "diagnostic_completed": False}
    at.session_state["user"] = {"id": "u-1", "email": "student@example.com"}
    at.session_state["access_token"] = "jwt-1"
    at.session_state["current_page"] = "Dashboard"
    at.run()
    at.button(key="footer_tos_btn").click().run()
    assert not at.exception
    assert TRADEMARK_DISCLAIMER in "\n".join(m.value for m in at.markdown)


def test_settings_export_delete_guard_and_logout_wipe():
    fake_db = FakeAppDB()
    fake_db.profiles["u-1"] = {
        "user_id": "u-1",
        "target_score": 1500,
        "diagnostic_completed": True,
        "tos_version": "1.0",
    }

    at = AppTest.from_file(APP_PATH, default_timeout=10)
    at.session_state["_test_db"] = fake_db
    at.session_state["user"] = {"id": "u-1", "email": "student@example.com"}
    at.session_state["access_token"] = "jwt-secret-1"
    at.session_state["refresh_token"] = "ref-secret-1"
    at.run()
    assert not at.exception

    _button_by_label(at.sidebar.button, "Account Settings").click().run()
    assert not at.exception

    # Export button exists and returns valid JSON
    assert len(at.download_button) == 1
    dl = at.download_button[0]
    assert dl.label == "Download My Data"
    assert dl.proto.url
    assert fake_db.export_user_data("u-1")["profile"]["user_id"] == "u-1"

    # Update target score
    at.number_input(key="settings_target_score").set_value(1560)
    _button_by_label(at.button, "Save Target Score").click().run()
    assert not at.exception
    assert fake_db.profiles["u-1"]["target_score"] == 1560

    # Update password validates length and clears password keys
    at.text_input(key="settings_new_password").set_value("newstrongpass9")
    at.text_input(key="settings_confirm_password").set_value("newstrongpass9")
    _button_by_label(at.button, "Update Password").click().run()
    assert not at.exception
    assert len(fake_db.update_password_calls) == 1
    assert at.session_state["settings_new_password"] == ""
    assert at.session_state["settings_confirm_password"] == ""

    # Delete My Account requires exact "DELETE"
    at.text_input(key="settings_delete_confirm").set_value("delete")
    _button_by_label(at.button, "Delete My Account").click().run()
    assert not at.exception
    assert fake_db.delete_account_tokens == []
    assert any("DELETE" in e.value for e in at.error)

    # Typing "DELETE" deletes account and wipes session state
    at.text_input(key="settings_delete_confirm").set_value("DELETE")
    _button_by_label(at.button, "Delete My Account").click().run()
    assert not at.exception
    assert fake_db.delete_account_tokens == ["jwt-secret-1"]
    assert "user" not in at.session_state
    assert "access_token" not in at.session_state
    assert "refresh_token" not in at.session_state

    # Log back in, open Settings, and verify Log Out wipes session state
    at.session_state["user"] = {"id": "u-1", "email": "student@example.com"}
    at.session_state["access_token"] = "jwt-secret-2"
    at.session_state["refresh_token"] = "ref-secret-2"
    at.run()
    _button_by_label(at.sidebar.button, "Account Settings").click().run()
    _button_by_label(at.button, "Log Out").click().run()
    assert not at.exception
    assert fake_db.sign_out_calls == 1
    assert "user" not in at.session_state
    assert "access_token" not in at.session_state
    assert "refresh_token" not in at.session_state


def test_get_db_reads_secrets_and_tokens_when_not_in_test_mode():
    import app as easysat_app

    fake_secrets = {"SUPABASE_URL": "https://proj.supabase.co", "SUPABASE_ANON_KEY": "anon-key"}
    fake_state = {"access_token": "tok-a", "refresh_token": "tok-r"}
    sentinel_client = SimpleNamespace(name="client")

    with (
        patch.object(easysat_app.st, "secrets", fake_secrets),
        patch.object(easysat_app.st, "session_state", fake_state),
        patch("app.create_supabase_client", return_value=sentinel_client) as mock_factory,
    ):
        db = easysat_app.get_db()
        assert db is not None
        assert db.client is sentinel_client
        mock_factory.assert_called_once_with(
            "https://proj.supabase.co",
            "anon-key",
            access_token="tok-a",
            refresh_token="tok-r",
        )


def test_exam_widgets_svg_desmos_reference_sheet_and_timer():
    at = AppTest.from_string(
        """
from easysat.ui.styles import (
    render_countdown_timer,
    render_desmos_drawer,
    render_math_reference_sheet,
    render_svg,
)
render_svg('<svg viewBox="0 0 10 10" onload="evil()"><script>x</script><circle cx="5" cy="5" r="2"/></svg>')
render_desmos_drawer("t_")
render_math_reference_sheet()
render_countdown_timer(90)
"""
    ).run()
    assert not at.exception
    assert len(at.html) == 1
    rendered_svg = at.html[0].value.lower()
    assert "<circle" in rendered_svg
    assert "<script" not in rendered_svg
    assert "onload" not in rendered_svg
    assert any("desmos" in b.label.lower() for b in at.expander)
    assert any("reference sheet" in b.label.lower() for b in at.expander)
    assert any("desmos.com/calculator" in lb.url for lb in at.link_button)
    assert len(at.toggle) == 1

    # Wall-clock timer JS must anchor to Date.now() + visibilitychange (no rem - 1 drift loop)
    timer_docs = [
        getattr(el.proto, "srcdoc", "")
        for el in at.get("iframe")
        if "Time Remaining:" in getattr(el.proto, "srcdoc", "")
    ]
    assert timer_docs, "Expected rendered countdown timer iframe srcdoc"
    timer_js = timer_docs[0]
    assert "Date.now()" in timer_js
    assert "visibilitychange" in timer_js
    assert "rem - 1" not in timer_js
    assert "rem -= 1" not in timer_js


def test_svg_xml_allowlist_blocks_bypass_vectors_and_preserves_seed_and_text():
    # Malformed HTML5 / XML bypass vectors must be rejected completely
    rejected_vectors = [
        '<svg><a/href="&#106;avascript:alert(1)"><circle/></a></svg>',
        '<svg><a id="x"href="&#106;avascript:alert(1)"><circle/></a></svg>',
        '<svg viewBox="0 0 10 10"onload="alert(1)"><circle cx="5" cy="5" r="2"/></svg>',
        '<svg onload="a"onclick="b"><circle cx="5" cy="5" r="2"/></svg>',
        '<svg><circle cx="5" cy="5" r="2"/></svg><img src="x" onerror="alert(1)">',
        '<!DOCTYPE svg [<!ENTITY xxe "boom">]><svg><text>&xxe;</text></svg>',
    ]
    for payload in rejected_vectors:
        assert sanitize_svg(payload) == ""

    # Valid XML wrapping disallowed SMIL/style/HTML elements drops disallowed elements & attrs
    smil_payload = (
        '<svg viewBox="0 0 100 100">'
        '<animate attributeName="href" to="javascript:alert(1)"/>'
        '<set attributeName="onmouseover" to="alert(1)"/>'
        "<style>body{display:none}</style>"
        "<foreignObject><div>evil</div></foreignObject>"
        '<img src="x" onerror="alert(1)"/>'
        '<circle cx="50" cy="50" r="10"/>'
        "</svg>"
    )
    cleaned = sanitize_svg(smil_payload)
    lower = cleaned.lower()
    assert "<circle" in lower
    for forbidden in ("animate", "set", "style", "foreignobject", "img", "onerror", "javascript:"):
        assert forbidden not in lower

    # Valid text labels containing "Data:" must survive intact
    labeled = '<svg viewBox="0 0 100 40"><text x="5" y="20">Data: Trial 1</text></svg>'
    assert "Data: Trial 1" in sanitize_svg(labeled)

    # All 7 seed SVGs pass sanitize_svg cleanly with geometry intact
    seed_root = Path(__file__).resolve().parent.parent / "content" / "seed"
    drills = json.loads((seed_root / "starter_drills.json").read_text(encoding="utf-8"))
    mock_pack = json.loads((seed_root / "smoke_mock.json").read_text(encoding="utf-8"))
    seed_svgs = [q["svg_markup"] for q in [*drills, *mock_pack["questions"]] if q.get("svg_markup")]
    assert len(seed_svgs) == 7
    for raw_svg in seed_svgs:
        sanitized = sanitize_svg(raw_svg)
        assert sanitized.startswith("<svg")
        assert "viewBox=" in sanitized


def test_get_db_syncs_rotated_tokens_and_handles_expired_session():
    import app as easysat_app

    fake_secrets = {"SUPABASE_URL": "https://proj.supabase.co", "SUPABASE_ANON_KEY": "anon-key"}
    rotated_session = SimpleNamespace(access_token="new-acc", refresh_token="new-ref")
    client_with_rotated = SimpleNamespace(
        auth=SimpleNamespace(get_session=lambda: rotated_session)
    )
    state_rotated = {
        "user": {"id": "u-1", "email": "s@example.com"},
        "access_token": "old-acc",
        "refresh_token": "old-ref",
    }

    with (
        patch.object(easysat_app.st, "secrets", fake_secrets),
        patch.object(easysat_app.st, "session_state", state_rotated),
        patch("app.create_supabase_client", return_value=client_with_rotated),
    ):
        db = easysat_app.get_db()
        assert db is not None
        assert state_rotated["access_token"] == "new-acc"
        assert state_rotated["refresh_token"] == "new-ref"

    # Expired session during set_session clears auth state and falls back to anon client
    anon_client = SimpleNamespace(auth=SimpleNamespace(get_session=lambda: None))
    state_expired = {
        "user": {"id": "u-1", "email": "s@example.com"},
        "access_token": "expired-acc",
        "refresh_token": "expired-ref",
    }

    def fake_factory(url, key, access_token=None, refresh_token=None):
        if access_token or refresh_token:
            raise RuntimeError("Invalid Refresh Token: Already Used")
        return anon_client

    with (
        patch.object(easysat_app.st, "secrets", fake_secrets),
        patch.object(easysat_app.st, "session_state", state_expired),
        patch("app.create_supabase_client", side_effect=fake_factory),
    ):
        db = easysat_app.get_db()
        assert db is not None
        assert db.client is anon_client
        assert "user" not in state_expired
        assert "access_token" not in state_expired
        assert "refresh_token" not in state_expired
        assert "session expired" in state_expired.get("auth_error_notice", "").lower()


def test_expired_profile_fetch_clears_session_and_returns_to_auth_gate():
    fake_db = FakeAppDB()
    fake_db.get_profile_error = RuntimeError("JWT expired")

    at = AppTest.from_file(APP_PATH, default_timeout=10)
    at.session_state["_test_db"] = fake_db
    at.session_state["user"] = {"id": "u-1", "email": "student@example.com"}
    at.session_state["access_token"] = "expired-jwt"
    at.run()

    assert not at.exception
    assert "user" not in at.session_state
    assert "access_token" not in at.session_state
    warnings = "\n".join(w.value for w in at.warning)
    assert "session expired" in warnings.lower()
    assert "save your progress" in "\n".join(m.value for m in at.markdown).lower()


# ---------------------------------------------------------------------------
# Part 2: Dashboard, Baseline Diagnostic, and Targeted Adaptive Drill UI
# ---------------------------------------------------------------------------


def _all_rendered_text(at: AppTest) -> str:
    parts = [
        *(el.value for el in at.markdown),
        *(el.value for el in at.caption),
        *(el.value for el in at.header),
        *(el.value for el in at.subheader),
        *(el.value for el in at.title),
        *(el.value for el in at.text),
        *(el.value for el in at.info),
        *(el.value for el in at.warning),
        *(el.value for el in at.success),
        *(el.value for el in at.error),
    ]
    for m in at.metric:
        parts.append(f"{m.label} {m.value} {m.delta}")
    return "\n".join(parts)


def _setup_authenticated_app(fake_db: FakeAppDB, user_id: str = "u-1", *, diagnostic_completed: bool = False) -> AppTest:
    fake_db.profiles[user_id] = {
        "user_id": user_id,
        "target_score": 1500,
        "diagnostic_completed": diagnostic_completed,
        "tos_version": "1.0",
    }
    at = AppTest.from_file(APP_PATH, default_timeout=15)
    at.session_state["_test_db"] = fake_db
    at.session_state["user"] = {"id": user_id, "email": "student@example.com"}
    at.session_state["access_token"] = "jwt-test-1"
    return at


def test_new_user_dashboard_shows_locked_score_and_baseline_diagnostic_cta():
    fake_db = FakeAppDB()
    at = _setup_authenticated_app(fake_db, diagnostic_completed=False)
    at.run()
    assert not at.exception

    text = _all_rendered_text(at)
    lower = text.lower()
    assert "locked" in lower
    assert "6" in text
    assert "baseline diagnostic" in lower

    diag_cta = _button_by_label(at.button, "Start Baseline Diagnostic")
    _button_by_label(at.button, "Start Targeted Practice")
    _button_by_label(at.button, "Open Timed Mocks")

    for spec in DOMAINS.values():
        assert spec.label in text

    # Clicking the Baseline Diagnostic CTA routes straight to Baseline Diagnostic
    diag_cta.click().run()
    assert not at.exception
    assert at.session_state["current_page"] == "Baseline Diagnostic"


def test_baseline_diagnostic_adaptive_flow_hides_explanations_and_unlocks_dashboard():
    fake_db = FakeAppDB()
    at = _setup_authenticated_app(fake_db, diagnostic_completed=False)
    at.session_state["current_page"] = "Baseline Diagnostic"
    at.run()
    assert not at.exception

    # Unlock explanation & Pause/Skip to Drills option must be visible upfront
    intro_text = _all_rendered_text(at).lower()
    assert "12" in intro_text and "6" in intro_text
    _button_by_label(at.button, "Pause & Go to Drills")

    # Complete all 16 adaptive diagnostic items (8 R&W then 8 Math)
    for step_idx in range(16):
        page_text = _all_rendered_text(at)
        assert "Core Takeaway" not in page_text
        assert "Clean Solution" not in page_text
        assert "Why Wrong Choices Fail" not in page_text

        if len(at.radio) > 0:
            at.radio[0].set_value("A")
        else:
            assert len(at.text_input) > 0
            at.text_input[0].set_value("5")
        _button_by_label(at.button, "Submit Answer").click().run()
        assert not at.exception

    assert fake_db.profiles["u-1"]["diagnostic_completed"] is True
    assert len(fake_db.attempts) == 16
    assert sum(1 for a in fake_db.attempts if a["mode"] == "diagnostic") == 16
    assert len(fake_db.skill_states) == len(SUBSKILLS)
    assert len(fake_db.score_snapshots) == 1

    summary_text = _all_rendered_text(at)
    assert "Diagnostic Complete" in summary_text
    assert "±" in summary_text

    # Add a Bluebook log and >=5 Band 1-3 misses to verify trend chart + Band 1-3 cap warning on Dashboard
    fake_db.bluebook_logs.append(
        BluebookLog(
            id="bb-1",
            user_id="u-1",
            test_name="Bluebook Practice Test 4",
            rw_score=640,
            math_score=660,
            weak_domains=["algebra"],
            notes="Baseline official check",
            taken_at=datetime.now(timezone.utc) - timedelta(days=1),
        )
    )
    b13_math = [q for q in fake_db.questions if q.section == "math" and q.band <= 3][:5]
    for q in b13_math:
        fake_db.record_drill_attempt("u-1", q, "wrong", is_correct=False, elapsed_seconds=45)

    _button_by_label(at.button, "View Dashboard").click().run()
    assert not at.exception
    assert at.session_state["current_page"] == "Dashboard"

    dash_text = _all_rendered_text(at)
    assert "±" in dash_text
    assert "1500" in dash_text
    assert len(at.progress) >= 1
    assert "band 1–3" in dash_text.lower() or "band 1-3" in dash_text.lower()


def test_drill_view_hides_band_validates_spr_inline_and_renders_3_block_explanation_and_flag():
    fake_db = FakeAppDB()
    # Keep 1 Math SPR item (percentages, Band 2) and 1 R&W MCQ item (words_in_context, Band 2)
    spr_q = next(q for q in fake_db.questions if q.id == "10000000-0000-4000-8000-000000000039")
    rw_q = next(q for q in fake_db.questions if q.id == "10000000-0000-4000-8000-000000000001")
    fake_db.questions = [spr_q, rw_q]

    at = _setup_authenticated_app(fake_db, diagnostic_completed=True)
    at.session_state["current_page"] = "Adaptive Drills"
    at.run()
    assert not at.exception

    # Switch filter to Math -> picks spr_q without exposing domain/sub-skill/band in filter or card
    at.selectbox(key="drill_focus_filter").select("Math").run()
    assert not at.exception

    before_text = _all_rendered_text(at)
    assert "Band 2" not in before_text
    assert DOMAINS[spr_q.domain].label not in before_text
    assert SUBSKILLS[spr_q.sub_skill].label not in before_text
    assert any("desmos" in exp.label.lower() for exp in at.expander)
    assert any("reference sheet" in exp.label.lower() for exp in at.expander)

    # Malformed SPR ("1/0") shows inline validation error WITHOUT recording an attempt
    at.text_input[0].set_value("1/0")
    _button_by_label(at.button, "Submit Answer").click().run()
    assert not at.exception
    assert len(fake_db.attempts) == 0
    assert any("zero" in err.value.lower() for err in at.error)

    # Valid SPR ("64") records attempt and reveals Band, Domain, Sub-skill, and all 3 explanation blocks
    at.text_input[0].set_value("64")
    _button_by_label(at.button, "Submit Answer").click().run()
    assert not at.exception
    assert len(fake_db.attempts) == 1
    assert fake_db.attempts[0]["is_correct"] is True
    assert 0 <= fake_db.attempts[0]["elapsed_seconds"] <= 600

    after_spr_text = _all_rendered_text(at)
    assert "Band 2" in after_spr_text
    assert DOMAINS[spr_q.domain].label in after_spr_text
    assert SUBSKILLS[spr_q.sub_skill].label in after_spr_text
    assert "Core Takeaway" in after_spr_text
    assert "Clean Solution" in after_spr_text
    assert "Why Wrong Choices Fail" in after_spr_text

    # Switch to Reading & Writing -> test strikethrough, wrong MCQ submit, distractor traps, error reason, and flag
    at.selectbox(key="drill_focus_filter").select("Reading & Writing").run()
    assert not at.exception
    before_rw = _all_rendered_text(at)
    assert "Band 2" not in before_rw
    assert DOMAINS[rw_q.domain].label not in before_rw
    assert "Nadia Okafor" in before_rw

    # Toggle a strikethrough checkbox -> stays unsubmitted on same question
    assert len(at.checkbox) >= 4
    at.checkbox[0].check().run()
    assert not at.exception
    assert len(fake_db.attempts) == 1

    # Pick wrong answer "A" and submit
    at.radio[0].set_value("A")
    _button_by_label(at.button, "Submit Answer").click().run()
    assert not at.exception
    assert len(fake_db.attempts) == 2
    attempt_id = fake_db.attempts[1]["id"]

    after_rw_text = _all_rendered_text(at)
    assert "Core Takeaway" in after_rw_text
    assert "Clean Solution" in after_rw_text
    assert "Why Wrong Choices Fail" in after_rw_text
    assert "reverse_logic" in after_rw_text
    assert "Contradicts the goal" in after_rw_text
    assert "Why I missed this" in after_rw_text

    # Click 1-click error reason button for "trap_choice"
    trap_btn = [b for b in at.button if "trap" in b.label.lower()][0]
    trap_btn.click().run()
    assert not at.exception
    assert fake_db.attempts[1]["error_reason"] == "trap_choice"

    # Flag confusing question safely (XSS payload does not break or render raw script)
    assert any("flag confusing question" in exp.label.lower() for exp in at.expander)
    flag_inputs = [ti for ti in at.text_input if "confusing" in ti.label.lower()]
    assert flag_inputs
    flag_inputs[0].set_value("<script>alert(1)</script> Ambiguous wording")
    _button_by_label(at.button, "Submit Flag").click().run()
    assert not at.exception
    assert ("u-1", rw_q.id) in fake_db.question_flags
    assert "<script>" not in _all_rendered_text(at)


def test_drill_two_consecutive_misses_triggers_inline_quick_concept_card():
    fake_db = FakeAppDB()
    # Keep 2 questions on words_in_context so consecutive misses hit the same sub-skill
    wic_questions = [q for q in fake_db.questions if q.sub_skill == "words_in_context"]
    assert len(wic_questions) == 2
    fake_db.questions = wic_questions
    lesson = fake_db.get_micro_lesson("words_in_context")
    assert lesson is not None

    at = _setup_authenticated_app(fake_db, diagnostic_completed=True)
    at.session_state["current_page"] = "Adaptive Drills"
    at.run()
    assert not at.exception

    # Miss #1: streak becomes 1 -> no Quick Concept Card yet
    first_prompt = _all_rendered_text(at)
    q1 = next(q for q in wic_questions if q.stimulus_md[:25] in first_prompt)
    wrong_1 = next(c.key for c in q1.choices if c.key != q1.correct_answer)
    at.radio[0].set_value(wrong_1)
    _button_by_label(at.button, "Submit Answer").click().run()
    assert not at.exception
    assert fake_db.skill_states[("u-1", "words_in_context")].recent_misses_streak == 1
    assert "Quick Concept Card" not in _all_rendered_text(at)

    # Advance to Question #2 and miss again: streak becomes 2 -> inline Quick Concept Card appears
    _button_by_label(at.button, "Next Question").click().run()
    assert not at.exception
    second_prompt = _all_rendered_text(at)
    q2 = next(q for q in wic_questions if q.stimulus_md[:25] in second_prompt)
    wrong_2 = next(c.key for c in q2.choices if c.key != q2.correct_answer)
    at.radio[0].set_value(wrong_2)
    _button_by_label(at.button, "Submit Answer").click().run()
    assert not at.exception

    assert fake_db.skill_states[("u-1", "words_in_context")].recent_misses_streak == 2
    rendered = _all_rendered_text(at)
    assert "Quick Concept Card" in rendered
    assert lesson.title in rendered
    assert lesson.rule_summary_md in rendered
    assert lesson.common_trap_md in rendered


def test_drill_svg_desmos_tip_pool_exhausted_and_diagnostic_pause_resume():
    fake_db = FakeAppDB()
    # Question 27 (linear_functions) includes both inline SVG and a Desmos Shortcut tip
    svg_q = next(q for q in fake_db.questions if q.id == "10000000-0000-4000-8000-000000000027")
    assert svg_q.svg_markup and svg_q.desmos_tip

    at = _setup_authenticated_app(fake_db, diagnostic_completed=False)
    at.session_state["current_page"] = "Baseline Diagnostic"
    at.run()
    assert not at.exception

    # Answer 1 diagnostic item, pause to Drills, then return and verify progress persisted (2 of 16)
    at.radio[0].set_value("A")
    _button_by_label(at.button, "Submit Answer").click().run()
    assert "Question 2 of 16" in at.progress[0].proto.text
    _button_by_label(at.button, "Pause & Go to Drills").click().run()
    assert not at.exception
    assert at.session_state["current_page"] == "Adaptive Drills"

    _button_by_label(at.sidebar.button, "Baseline Diagnostic").click().run()
    assert not at.exception
    assert len(at.session_state["diag_state"]["rw_results"]) == 1

    # Jump from Dashboard sub-skill practice button into Specific Sub-skill drill (circles -> 1 question -> pool exhausted on next)
    _button_by_label(at.sidebar.button, "Dashboard").click().run()
    assert not at.exception
    _button_by_label(at.button, "Practice Linear Functions").click().run()
    assert not at.exception
    assert at.session_state["current_page"] == "Adaptive Drills"
    assert at.selectbox(key="drill_focus_filter").value == "Specific Sub-skill"
    assert at.selectbox(key="drill_subskill_filter").value == "linear_functions"

    # Restrict questions to just svg_q so SVG + Desmos Shortcut + pool exhaustion are deterministic
    fake_db.questions = [svg_q]
    at.session_state["drill_state"]["current_question"] = None
    at.run()
    assert not at.exception
    assert any("<svg" in h.value.lower() for h in at.html)

    at.radio[0].set_value(svg_q.correct_answer)
    _button_by_label(at.button, "Submit Answer").click().run()
    assert not at.exception
    assert "Desmos Shortcut" in _all_rendered_text(at)
    assert svg_q.desmos_tip in _all_rendered_text(at)

    # Advancing with only 1 question in the pool surfaces the polite 14-day pool_exhausted notice
    _button_by_label(at.button, "Next Question").click().run()
    assert not at.exception
    assert "14 days" in _all_rendered_text(at)


def test_diagnostic_empty_pool_shows_warning_without_completing_profile():
    fake_db = FakeAppDB()
    fake_db.questions = []

    at = _setup_authenticated_app(fake_db, diagnostic_completed=False)
    at.session_state["current_page"] = "Baseline Diagnostic"
    at.run()
    assert not at.exception

    assert fake_db.profiles["u-1"]["diagnostic_completed"] is False
    assert len(fake_db.attempts) == 0
    assert at.session_state["diag_state"]["completed"] is False
    rendered = _all_rendered_text(at)
    assert "No diagnostic drill questions are available right now." in rendered
    assert "Diagnostic Complete" not in rendered


def test_dashboard_mock_readiness_counts_only_drill_attempts_after_non_retake_mock():
    fake_db = FakeAppDB()
    t_diag = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    t_old_drill = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
    t_mock_done = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
    t_new_drill = datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc)

    rw_qs = [q for q in fake_db.questions if q.section == "rw"]
    math_qs = [q for q in fake_db.questions if q.section == "math"]
    fake_db.save_diagnostic_completion(
        "u-1",
        [(q, q.correct_answer, True, 45) for q in rw_qs[:6]],
        [(q, q.correct_answer, True, 45) for q in math_qs[:6]],
        now=t_diag,
    )

    for q in rw_qs[6:10]:
        fake_db.record_drill_attempt("u-1", q, q.correct_answer, True, 40, now=t_old_drill)

    mock_id = str(uuid.uuid4())
    fake_db.mock_attempts.append(
        MockAttempt(
            id=mock_id,
            user_id="u-1",
            mock_exam_id=str(uuid.uuid4()),
            is_retake=False,
            status="completed",
            current_stage="done",
            rw_route="hard",
            math_route="hard",
            rw_score=650,
            math_score=660,
            total_score=1310,
            started_at=t_mock_done - timedelta(minutes=30),
            completed_at=t_mock_done,
        )
    )
    for q in math_qs[6:10]:
        fake_db.attempts.append(
            {
                "id": str(uuid.uuid4()),
                "user_id": "u-1",
                "question_id": q.id,
                "mode": "mock",
                "mock_attempt_id": mock_id,
                "selected_answer": q.correct_answer,
                "is_correct": True,
                "elapsed_seconds": 45,
                "error_reason": None,
                "created_at": t_mock_done,
            }
        )

    for idx, q in enumerate(math_qs[10:13]):
        fake_db.record_drill_attempt(
            "u-1",
            q,
            q.correct_answer,
            True,
            40,
            now=t_new_drill + timedelta(minutes=idx),
        )

    at = _setup_authenticated_app(fake_db, diagnostic_completed=True)
    at.run()
    assert not at.exception

    rendered = _all_rendered_text(at)
    assert "(3/30)" in rendered
    assert "27 more drills" in rendered


# ---------------------------------------------------------------------------
# Part 3: Timed 2-Module MST Mocks, Retake Isolation, and Bluebook Tracker
# ---------------------------------------------------------------------------


def _complete_smoke_mock_via_ui(
    at: AppTest,
    fake_db: FakeAppDB,
    *,
    rw_m1_all_correct: bool = True,
    math_m1_all_correct: bool = False,
    miss_one_rw_m2: bool = True,
    inject_pacing_outliers: bool = False,
) -> None:
    """Drive all 4 MST stages + break through AppTest UI."""
    exam_id = fake_db.mock_exams[0].id

    # Stage 1: R&W Module 1 (6 items)
    rw_m1_qs = fake_db.get_mock_module_questions(exam_id, "rw", "m1")
    assert len(rw_m1_qs) == 6
    for idx, q in enumerate(rw_m1_qs):
        page_text = _all_rendered_text(at)
        assert "Core Takeaway" not in page_text
        assert "Clean Solution" not in page_text
        assert "Why Wrong Choices Fail" not in page_text
        assert f"Band {q.band}" not in page_text

        ans = (
            q.correct_answer
            if rw_m1_all_correct
            else next(c.key for c in q.choices if c.key != q.correct_answer)
        )
        at.radio[0].set_value(ans).run()
        assert not at.exception

        if idx < len(rw_m1_qs) - 1:
            _button_by_label(at.button, "Next Question").click().run()
            assert not at.exception

    _button_by_label(at.button, "Submit R&W Module 1").click().run()
    assert not at.exception

    # Stage 2: R&W Module 2 (routed hard or easy)
    rw_mod_key = "m2_hard" if rw_m1_all_correct else "m2_easy"
    rw_m2_qs = fake_db.get_mock_module_questions(exam_id, "rw", rw_mod_key)
    assert rw_m2_qs[0].stimulus_md[:25] in _all_rendered_text(at)
    for idx, q in enumerate(rw_m2_qs):
        page_text = _all_rendered_text(at)
        assert "Core Takeaway" not in page_text
        assert "Why Wrong Choices Fail" not in page_text
        if miss_one_rw_m2 and idx == 0:
            ans = next(c.key for c in q.choices if c.key != q.correct_answer)
        else:
            ans = q.correct_answer
        at.radio[0].set_value(ans).run()
        assert not at.exception
        if idx < len(rw_m2_qs) - 1:
            _button_by_label(at.button, "Next Question").click().run()
            assert not at.exception

    _button_by_label(at.button, "Submit R&W Module 2").click().run()
    assert not at.exception

    # Break screen
    break_text = _all_rendered_text(at)
    assert "break" in break_text.lower()
    assert "Core Takeaway" not in break_text
    _button_by_label(at.button, "Continue to Math Module 1").click().run()
    assert not at.exception

    # Stage 3: Math Module 1 (includes MCQ + SPR + Desmos + Reference Sheet)
    math_m1_qs = fake_db.get_mock_module_questions(exam_id, "math", "m1")
    for idx, q in enumerate(math_m1_qs):
        page_text = _all_rendered_text(at)
        assert "Core Takeaway" not in page_text
        assert any("desmos" in exp.label.lower() for exp in at.expander)
        assert any("reference sheet" in exp.label.lower() for exp in at.expander)

        if q.format == "mcq":
            if math_m1_all_correct or idx == 0:
                ans = q.correct_answer
            else:
                ans = next(c.key for c in q.choices if c.key != q.correct_answer)
            at.radio[0].set_value(ans).run()
        else:
            if idx == 1:
                # Verify malformed SPR ("1/0") shows inline validation error before valid answer
                at.text_input[0].set_value("1/0").run()
                assert not at.exception
                assert any("zero" in e.value.lower() for e in at.error)
            spr_val = q.correct_answer if math_m1_all_correct else "999"
            at.text_input[0].set_value(spr_val).run()
        assert not at.exception
        if idx < len(math_m1_qs) - 1:
            _button_by_label(at.button, "Next Question").click().run()
            assert not at.exception

    _button_by_label(at.button, "Submit Math Module 1").click().run()
    assert not at.exception

    # Stage 4: Math Module 2 (routed easy or hard)
    math_mod_key = "m2_hard" if math_m1_all_correct else "m2_easy"
    math_m2_qs = fake_db.get_mock_module_questions(exam_id, "math", math_mod_key)
    for idx, q in enumerate(math_m2_qs):
        page_text = _all_rendered_text(at)
        assert "Core Takeaway" not in page_text

        if inject_pacing_outliers and idx == 0 and "mock_ui_state" in at.session_state:
            # Simulate >150s spent on Q1 before answering
            at.session_state["mock_ui_state"]["q_shown_at"] = (
                datetime.now(timezone.utc) - timedelta(seconds=165)
            )
        if inject_pacing_outliers and idx == 1:
            # Simulate rushed <20s miss on Q2
            if q.format == "mcq":
                wrong = next(c.key for c in q.choices if c.key != q.correct_answer)
                at.radio[0].set_value(wrong).run()
            else:
                at.text_input[0].set_value("999").run()
        else:
            if q.format == "mcq":
                at.radio[0].set_value(q.correct_answer).run()
            else:
                at.text_input[0].set_value(q.correct_answer).run()
        assert not at.exception
        if idx < len(math_m2_qs) - 1:
            _button_by_label(at.button, "Next Question").click().run()
            assert not at.exception

    _button_by_label(at.button, "Finish Mock Exam").click().run()
    assert not at.exception


def test_mocks_unready_user_sees_mastery_callout_drill_cta_and_soft_override():
    fake_db = FakeAppDB()
    at = _setup_authenticated_app(fake_db, diagnostic_completed=False)
    at.session_state["current_page"] = "Timed Mocks"
    at.run()
    assert not at.exception

    text = _all_rendered_text(at)
    lower = text.lower()
    assert "memorization" in lower
    assert "(0/16)" in text
    assert not any(b.label == "Start Mock" for b in at.button)

    # Prominent primary CTA routes straight to Adaptive Drills
    drill_cta = _button_by_label(at.button, "Drill Weak Skills First (Recommended)")
    drill_cta.click().run()
    assert not at.exception
    assert at.session_state["current_page"] == "Adaptive Drills"

    # Returning to Timed Mocks and checking "Take Mock Anyway" reveals Start Mock
    _button_by_label(at.sidebar.button, "Timed Mocks").click().run()
    assert not at.exception
    override_cb = next(c for c in at.checkbox if "take mock anyway" in c.label.lower())
    override_cb.check().run()
    assert not at.exception
    _button_by_label(at.button, "Start Mock")


def test_mock_full_4_stage_mst_runner_routing_pacing_and_report():
    fake_db = FakeAppDB()
    at = _setup_authenticated_app(fake_db, diagnostic_completed=True)
    at.session_state["current_page"] = "Timed Mocks"
    at.run()
    assert not at.exception

    _button_by_label(at.button, "Start Mock").click().run()
    assert not at.exception
    assert len(fake_db.mock_attempts) == 1
    attempt = fake_db.mock_attempts[0]
    assert attempt.current_stage == "rw_m1"

    # Question Navigator shows Unanswered initially; answering + flagging Q1 autosaves to draft_answers_json
    assert any("Unanswered" in b.label for b in at.button)
    rw_m1_q1 = fake_db.get_mock_module_questions(fake_db.mock_exams[0].id, "rw", "m1")[0]
    at.radio[0].set_value(rw_m1_q1.correct_answer).run()
    assert not at.exception
    flag_cb = next(c for c in at.checkbox if "flag" in c.label.lower())
    flag_cb.check().run()
    assert not at.exception

    saved_q1 = fake_db.mock_attempts[0].draft_answers_json[rw_m1_q1.id]
    assert saved_q1["answer"] == rw_m1_q1.correct_answer
    assert saved_q1["flagged"] is True
    assert any("Answered" in b.label and "Flagged" in b.label for b in at.button)

    # Jump via Question Navigator to Q3 and back to Q1 -> persisted answer & flag restore
    q3_btn = next(b for b in at.button if b.label.startswith("Q3:"))
    q3_btn.click().run()
    assert not at.exception
    rw_m1_q3 = fake_db.get_mock_module_questions(fake_db.mock_exams[0].id, "rw", "m1")[2]
    assert rw_m1_q3.stimulus_md[:20] in _all_rendered_text(at)
    q1_btn = next(b for b in at.button if b.label.startswith("Q1:"))
    q1_btn.click().run()
    assert not at.exception
    assert at.radio[0].value == rw_m1_q1.correct_answer
    assert next(c for c in at.checkbox if "flag" in c.label.lower()).value is True

    # Complete all 4 stages: R&W routes Hard, Math routes Easy, plus pacing outliers
    _complete_smoke_mock_via_ui(
        at,
        fake_db,
        rw_m1_all_correct=True,
        math_m1_all_correct=False,
        miss_one_rw_m2=True,
        inject_pacing_outliers=True,
    )

    finished = fake_db.mock_attempts[0]
    assert finished.status == "completed"
    assert finished.rw_route == "hard"
    assert finished.math_route == "easy"
    assert finished.total_score == (finished.rw_score or 0) + (finished.math_score or 0)
    assert 400 <= (finished.total_score or 0) <= 1600
    assert fake_db.get_review_queue("u-1") == []
    assert len(fake_db.score_snapshots) == 1
    assert fake_db.score_snapshots[0]["source"] == "mock"
    assert len(fake_db.skill_states) > 0
    assert all(
        att["question_id"] in fake_db.mock_questions
        for att in fake_db.attempts
        if att["mode"] == "mock"
    )

    # Post-Mock Score Report displays scores, routing badges, pacing insights, priority drills, and 3-block review
    report_text = _all_rendered_text(at)
    assert str(finished.total_score) in report_text
    assert "Routed to Hard Module 2" in report_text
    assert "Routed to Easy Module 2" in report_text
    assert "Retake (Practice Only)" not in report_text
    assert "165s" in report_text or "Time Sinks" in report_text
    assert "Rushed Misses" in report_text
    assert "Core Takeaway" in report_text
    assert "Clean Solution" in report_text
    assert "Why Wrong Choices Fail" in report_text
    # Item-by-Item Review includes MCQ choice texts (both correct option and distractors)
    rw_m1_q1_review = fake_db.get_mock_module_questions(fake_db.mock_exams[0].id, "rw", "m1")[0]
    rw_m2_q1_review = fake_db.get_mock_module_questions(fake_db.mock_exams[0].id, "rw", "m2_hard")[0]
    for choice in (rw_m1_q1_review.choices or []):
        assert choice.text in report_text
    for choice in (rw_m2_q1_review.choices or []):
        assert choice.text in report_text

    # Clicking a priority sub-skill drill button routes cleanly to Adaptive Drills (pool='drill' only)
    drill_sub_btn = next(b for b in at.button if b.label.startswith("Drill "))
    drill_sub_btn.click().run()
    assert not at.exception
    assert at.session_state["current_page"] == "Adaptive Drills"
    assert all(
        q.pool == "drill"
        for q in [at.session_state["drill_state"]["current_question"]]
        if q is not None
    )


def test_mock_utc_expiry_locks_inputs_and_submits_saved_draft():
    fake_db = FakeAppDB()
    at = _setup_authenticated_app(fake_db, diagnostic_completed=True)
    at.session_state["current_page"] = "Timed Mocks"
    at.run()

    _button_by_label(at.button, "Start Mock").click().run()
    rw_m1_qs = fake_db.get_mock_module_questions(fake_db.mock_exams[0].id, "rw", "m1")
    at.radio[0].set_value(rw_m1_qs[0].correct_answer).run()
    assert not at.exception

    # Expire stage_started_at in UTC (> 10 minutes ago for smoke mock)
    expired_start = datetime.now(timezone.utc) - timedelta(minutes=11)
    fake_db.mock_attempts[0] = fake_db.mock_attempts[0].model_copy(
        update={"stage_started_at": expired_start}
    )
    at.run()
    assert not at.exception

    assert at.radio[0].disabled is True
    assert not any(b.label == "Submit R&W Module 1" for b in at.button)
    lock_btn = _button_by_label(at.button, "Lock & Advance Module")
    lock_btn.click().run()
    assert not at.exception

    assert fake_db.mock_attempts[0].current_stage == "rw_m2"
    assert fake_db.mock_attempts[0].rw_route == "easy"
    assert fake_db.mock_attempts[0].draft_answers_json[rw_m1_qs[0].id]["answer"] == rw_m1_qs[0].correct_answer


def test_completed_mock_requires_retake_confirmation_and_isolates_skill_state():
    fake_db = FakeAppDB()
    exam_id = fake_db.mock_exams[0].id
    completed_at = datetime(2026, 12, 4, 15, 30, tzinfo=timezone.utc)
    fake_db.mock_attempts.append(
        MockAttempt(
            id="mock-prev-1",
            user_id="u-1",
            mock_exam_id=exam_id,
            is_retake=False,
            status="completed",
            current_stage="done",
            rw_route="hard",
            math_route="hard",
            rw_score=690,
            math_score=690,
            total_score=1380,
            started_at=completed_at - timedelta(minutes=25),
            completed_at=completed_at,
        )
    )
    fake_db.skill_states[("u-1", "words_in_context")] = SkillState(
        user_id="u-1",
        sub_skill="words_in_context",
        rating=1420.0,
        rd=120.0,
        attempts_count=5,
        updated_at=completed_at,
    )
    fake_db.score_snapshots.append(
        {
            "id": "snap-prev-1",
            "user_id": "u-1",
            "source": "mock",
            "rw_score": 690,
            "math_score": 690,
            "total_score": 1380,
            "uncertainty": 40,
            "created_at": completed_at.isoformat(),
        }
    )

    at = _setup_authenticated_app(fake_db, diagnostic_completed=True)
    at.session_state["current_page"] = "Timed Mocks"
    at.run()
    assert not at.exception

    # Mock #2+ readiness gate requires 30 drills -> override to inspect exam card
    assert "(0/30)" in _all_rendered_text(at)
    next(c for c in at.checkbox if "take mock anyway" in c.label.lower()).check().run()
    assert not at.exception

    lobby_text = _all_rendered_text(at)
    assert "Completed — Score 1380 on 2026-12-04" in lobby_text

    retake_btn = _button_by_label(at.button, "Start Retake (Practice Only)")
    assert retake_btn.disabled is True

    retake_cb = next(
        c
        for c in at.checkbox
        if "inflates my score through memorization" in c.label.lower()
    )
    retake_cb.check().run()
    assert not at.exception

    retake_btn = _button_by_label(at.button, "Start Retake (Practice Only)")
    assert retake_btn.disabled is False
    retake_btn.click().run()
    assert not at.exception

    assert len(fake_db.mock_attempts) == 2
    retake_attempt = fake_db.list_mock_attempts("u-1")[0]
    assert retake_attempt.is_retake is True

    skills_before = {k: v.model_dump() for k, v in fake_db.get_skill_states("u-1").items()}
    snapshots_before = list(fake_db.score_snapshots)
    counts_before = fake_db.get_attempt_counts("u-1")

    _complete_smoke_mock_via_ui(
        at,
        fake_db,
        rw_m1_all_correct=True,
        math_m1_all_correct=True,
        miss_one_rw_m2=False,
    )

    assert "Retake (Practice Only)" in _all_rendered_text(at)
    assert {k: v.model_dump() for k, v in fake_db.get_skill_states("u-1").items()} == skills_before
    assert fake_db.score_snapshots == snapshots_before
    assert fake_db.get_attempt_counts("u-1") == counts_before


def test_official_bluebook_companion_tracker_logs_safely_and_escapes_notes():
    fake_db = FakeAppDB()
    at = _setup_authenticated_app(fake_db, diagnostic_completed=True)
    at.session_state["current_page"] = "Timed Mocks"
    at.run()
    assert not at.exception

    text = _all_rendered_text(at)
    for num in range(4, 11):
        assert f"Bluebook Practice Test {num}" in text
    assert any(lb.url == "https://bluebook.app.collegeboard.org/" for lb in at.link_button)

    at.selectbox(key="bb_test_name").select("Bluebook Practice Test 5")
    at.number_input(key="bb_rw_score").set_value(680)
    at.number_input(key="bb_math_score").set_value(710)
    at.multiselect(key="bb_weak_domains").select("algebra")
    at.text_area(key="bb_notes").set_value('<script>alert("xss")</script> Rushed final 3 grid-ins.')
    at.button(key="bb_submit").click().run()
    assert not at.exception

    assert len(fake_db.bluebook_logs) == 1
    log = fake_db.bluebook_logs[0]
    assert log.test_name == "Bluebook Practice Test 5"
    assert log.rw_score == 680
    assert log.math_score == 710
    assert log.weak_domains == ["algebra"]

    rendered = _all_rendered_text(at)
    assert "Bluebook Practice Test 5" in rendered
    assert "1390" in rendered
    assert "Rushed final 3 grid-ins." in rendered
    assert "<script>" not in rendered
    assert "&lt;script&gt;" in rendered


def test_bluebook_tracker_cleared_date_shows_validation_error_without_crashing():
    fake_db = FakeAppDB()
    at = _setup_authenticated_app(fake_db, diagnostic_completed=True)
    at.session_state["current_page"] = "Timed Mocks"
    at.run()
    assert not at.exception

    at.date_input(key="bb_taken_date").set_value(None)
    at.button(key="bb_submit").click().run()
    assert not at.exception
    assert len(fake_db.bluebook_logs) == 0
    assert any("valid test date" in err.value.lower() for err in at.error)


# ---------------------------------------------------------------------------
# Final Review Fix Wave UI regressions (Findings 1, 2, 3, 5)
# ---------------------------------------------------------------------------


def test_drill_isomorphic_spaced_review_advances_original_review_item():
    fake_db = FakeAppDB()
    q_orig = next(q for q in fake_db.questions if q.sub_skill == "words_in_context")
    q_iso = q_orig.model_copy(
        update={
            "id": "10000000-0000-4000-8000-000000009901",
            "stimulus_md": "Isomorphic passage about urban architecture and daylighting.",
            "prompt_md": "Which choice most logically completes the isomorphic text?",
        }
    )
    fake_db.questions = [q_orig, q_iso]

    now_utc = datetime.now(timezone.utc)
    fake_db.attempts.append(
        {
            "id": "att-prev-1",
            "user_id": "u-1",
            "question_id": q_orig.id,
            "mode": "drill",
            "mock_attempt_id": None,
            "selected_answer": next(c.key for c in q_orig.choices if c.key != q_orig.correct_answer),
            "is_correct": False,
            "elapsed_seconds": 45,
            "error_reason": None,
            "created_at": now_utc - timedelta(days=2),
        }
    )
    due_item = ReviewItem(
        id="rev-iso-1",
        user_id="u-1",
        question_id=q_orig.id,
        sub_skill=q_orig.sub_skill,
        band=q_orig.band,
        interval_days=1,
        due_at=now_utc - timedelta(hours=3),
        repetitions=0,
        status="due",
    )
    fake_db.review_queue[("u-1", q_orig.id)] = due_item

    at = _setup_authenticated_app(fake_db, diagnostic_completed=True)
    at.session_state["current_page"] = "Adaptive Drills"
    at.run()
    assert not at.exception

    # Selector should surface q_iso for spaced_review and store review_item_id in drill_state
    assert "Isomorphic passage" in _all_rendered_text(at)
    assert at.session_state["drill_state"]["current_question"].id == q_iso.id
    assert at.session_state["drill_state"].get("review_item_id") == due_item.id

    # Passing q_iso advances the original due_item (id=rev-iso-1, question_id=q_orig.id)
    at.radio[0].set_value(q_iso.correct_answer)
    _button_by_label(at.button, "Submit Answer").click().run()
    assert not at.exception

    queue = fake_db.get_review_queue("u-1")
    assert len(queue) == 1
    assert queue[0].id == due_item.id
    assert queue[0].question_id == q_orig.id
    assert queue[0].repetitions == 1
    assert queue[0].interval_days == 4
    assert queue[0].status == "due"


def test_diagnostic_retake_preserves_existing_skill_states_and_shows_note():
    fake_db = FakeAppDB()
    # Exclude circles so it remains untested during retake, while words_in_context is tested
    fake_db.questions = [q for q in fake_db.questions if q.sub_skill != "circles"]

    prior_time = datetime.now(timezone.utc) - timedelta(days=3)
    prior_circles = SkillState(
        user_id="u-1",
        sub_skill="circles",
        rating=1540.0,
        rd=82.0,
        attempts_count=7,
        recent_misses_streak=1,
        avg_time_ratio=1.12,
        updated_at=prior_time,
    )
    # Also seed the very first R&W band-4 question so diagnostic definitely tests it
    first_rw = min(
        (q for q in fake_db.questions if q.section == "rw"),
        key=lambda q: (abs(q.band - 4), q.id),
    )
    prior_tested = SkillState(
        user_id="u-1",
        sub_skill=first_rw.sub_skill,
        rating=1490.0,
        rd=95.0,
        attempts_count=9,
        recent_misses_streak=0,
        avg_time_ratio=0.78,
        updated_at=prior_time,
    )
    fake_db.skill_states[("u-1", "circles")] = prior_circles
    fake_db.skill_states[("u-1", first_rw.sub_skill)] = prior_tested

    at = _setup_authenticated_app(fake_db, diagnostic_completed=True)
    at.session_state["current_page"] = "Baseline Diagnostic"
    at.run()
    assert not at.exception

    # Retake screen explains existing skill progress is preserved
    pre_retake_text = _all_rendered_text(at).lower()
    assert "preserved" in pre_retake_text
    assert "refine" in pre_retake_text

    _button_by_label(at.button, "Retake Baseline Diagnostic").click().run()
    assert not at.exception

    tested_diag_qs: list[Question] = []
    for _ in range(16):
        cur_q = at.session_state["diag_state"]["current_question"]
        if cur_q is not None:
            tested_diag_qs.append(cur_q)
        if len(at.radio) > 0:
            at.radio[0].set_value("A")
        else:
            at.text_input[0].set_value("5")
        _button_by_label(at.button, "Submit Answer").click().run()
        assert not at.exception

    assert fake_db.skill_states[("u-1", "circles")] == prior_circles
    assert any(q.sub_skill == first_rw.sub_skill for q in tested_diag_qs)
    updated_tested = fake_db.skill_states[("u-1", first_rw.sub_skill)]
    assert updated_tested.attempts_count > prior_tested.attempts_count
    assert updated_tested.rd < prior_tested.rd
    assert abs(updated_tested.rating - prior_tested.rating) < 80.0


def test_dashboard_renders_domain_subskill_accuracy_and_top_rw_traps():
    fake_db = FakeAppDB()
    q_wic = next(q for q in fake_db.questions if q.sub_skill == "words_in_context")
    q_wic_custom = q_wic.model_copy(
        update={
            "choices": [
                c.model_copy(update={"trap_type": "reverse_logic"})
                if c.key == "B"
                else c.model_copy(update={"trap_type": "out_of_scope"})
                if c.key == "D"
                else c
                for c in (q_wic.choices or [])
            ],
            "correct_answer": "A",
        }
    )
    q_math = next(q for q in fake_db.questions if q.sub_skill == "linear_eq_one_var" and q.format == "mcq")
    q_retake_rw = next(
        q for q in fake_db.mock_questions.values() if q.section == "rw" and q.format == "mcq"
    )
    q_retake_custom = q_retake_rw.model_copy(
        update={
            "choices": [
                c.model_copy(update={"trap_type": "wrong_punctuation"})
                if c.key != q_retake_rw.correct_answer
                else c
                for c in (q_retake_rw.choices or [])
            ]
        }
    )
    fake_db.questions = [q_wic_custom, q_math]
    fake_db.mock_questions[q_retake_custom.id] = q_retake_custom

    now_utc = datetime.now(timezone.utc)
    # 2 R&W misses on reverse_logic, 1 miss on out_of_scope, 1 correct (25% accuracy on words_in_context)
    fake_db.record_drill_attempt("u-1", q_wic_custom, "A", True, 30, now=now_utc - timedelta(minutes=10))
    fake_db.record_drill_attempt("u-1", q_wic_custom, "B", False, 35, now=now_utc - timedelta(minutes=9))
    fake_db.record_drill_attempt("u-1", q_wic_custom, "B", False, 35, now=now_utc - timedelta(minutes=8))
    fake_db.record_drill_attempt("u-1", q_wic_custom, "D", False, 35, now=now_utc - timedelta(minutes=7))
    # 2 Math correct (100% accuracy on linear_eq_one_var)
    fake_db.record_drill_attempt("u-1", q_math, q_math.correct_answer, True, 30, now=now_utc - timedelta(minutes=6))
    fake_db.record_drill_attempt("u-1", q_math, q_math.correct_answer, True, 30, now=now_utc - timedelta(minutes=5))

    # Add a retake mock attempt missing wrong_punctuation -> MUST be excluded from accuracy and traps
    retake_id = "mock-retake-dash-1"
    fake_db.mock_attempts.append(
        MockAttempt(
            id=retake_id,
            user_id="u-1",
            mock_exam_id=fake_db.mock_exams[0].id,
            is_retake=True,
            status="completed",
            current_stage="done",
            started_at=now_utc - timedelta(minutes=3),
            completed_at=now_utc - timedelta(minutes=1),
        )
    )
    wrong_retake_key = next(
        c.key for c in (q_retake_custom.choices or []) if c.key != q_retake_custom.correct_answer
    )
    fake_db.attempts.append(
        {
            "id": "att-retake-trap-1",
            "user_id": "u-1",
            "question_id": q_retake_custom.id,
            "mode": "mock",
            "mock_attempt_id": retake_id,
            "selected_answer": wrong_retake_key,
            "is_correct": False,
            "elapsed_seconds": 30,
            "error_reason": None,
            "created_at": now_utc - timedelta(minutes=1),
        }
    )

    at = _setup_authenticated_app(fake_db, diagnostic_completed=True)
    at.session_state["current_page"] = "Dashboard"
    at.run()
    assert not at.exception

    text = _all_rendered_text(at)
    assert "25%" in text
    assert "100%" in text
    assert "Top R&W Trap Types Missed" in text
    assert "reverse_logic" in text
    assert "out_of_scope" in text
    assert "wrong_punctuation" not in text


def test_mock_invalid_spr_blocks_navigation_and_submit_and_preserves_draft():
    fake_db = FakeAppDB()
    exam_id = fake_db.mock_exams[0].id
    # Start directly in math_m1 at Q2 (SPR item)
    attempt = fake_db.start_or_resume_mock("u-1", exam_id, allow_retake=False)
    attempt = fake_db.advance_mock_stage(
        attempt.id, "math_m1", now=datetime.now(timezone.utc), rw_route="hard"
    )
    math_m1_qs = fake_db.get_mock_module_questions(exam_id, "math", "m1")
    spr_q2 = math_m1_qs[1]
    assert spr_q2.format == "spr"

    at = _setup_authenticated_app(fake_db, diagnostic_completed=True)
    at.session_state["current_page"] = "Timed Mocks"
    at.session_state["mock_ui_state"] = {
        "attempt_id": attempt.id,
        "stage": "math_m1",
        "q_idx": 1,
        "active_q_id": spr_q2.id,
        "q_shown_at": datetime.now(timezone.utc),
    }
    at.run()
    assert not at.exception

    # Save valid draft answer first
    at.text_input[0].set_value("5").run()
    assert not at.exception
    assert fake_db.mock_attempts[0].draft_answers_json[spr_q2.id]["answer"] == "5"

    # Enter malformed SPR ("1/0") and immediately click Next Question -> blocked, error visible, draft kept
    at.text_input[0].set_value("1/0")
    _button_by_label(at.button, "Next Question").click().run()
    assert not at.exception
    assert any("zero" in e.value.lower() for e in at.error)
    assert at.session_state["mock_ui_state"]["q_idx"] == 1
    assert fake_db.mock_attempts[0].current_stage == "math_m1"
    assert fake_db.mock_attempts[0].draft_answers_json[spr_q2.id]["answer"] == "5"

    # Clicking Previous Question, Navigator Q1, or Submit Math Module 1 also blocks while invalid SPR remains
    _button_by_label(at.button, "Previous Question").click().run()
    assert not at.exception
    assert any("zero" in e.value.lower() for e in at.error)
    assert at.session_state["mock_ui_state"]["q_idx"] == 1

    q1_nav = next(b for b in at.button if b.label.startswith("Q1:"))
    q1_nav.click().run()
    assert not at.exception
    assert any("zero" in e.value.lower() for e in at.error)
    assert at.session_state["mock_ui_state"]["q_idx"] == 1

    _button_by_label(at.button, "Submit Math Module 1").click().run()
    assert not at.exception
    assert any("zero" in e.value.lower() for e in at.error)
    assert fake_db.mock_attempts[0].current_stage == "math_m1"
    assert fake_db.mock_attempts[0].draft_answers_json[spr_q2.id]["answer"] == "5"

    # Entering overlength SPR ("0.333333") also blocks Next Question
    at.text_input[0].set_value("0.333333")
    _button_by_label(at.button, "Next Question").click().run()
    assert not at.exception
    assert at.error
    assert at.session_state["mock_ui_state"]["q_idx"] == 1
    assert fake_db.mock_attempts[0].draft_answers_json[spr_q2.id]["answer"] == "5"

    # Fixing to valid SPR allows advancing to Q3
    at.text_input[0].set_value("12")
    _button_by_label(at.button, "Next Question").click().run()
    assert not at.exception
    assert not at.error
    assert at.session_state["mock_ui_state"]["q_idx"] == 2
    assert fake_db.mock_attempts[0].draft_answers_json[spr_q2.id]["answer"] == "12"






