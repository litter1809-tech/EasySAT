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
from easysat.models import (
    BluebookLog,
    MicroLesson,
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
from easysat.taxonomy import DOMAINS, SUBSKILLS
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


class FakeAppDB:
    """In-memory EasySATDB double for Streamlit AppTest integration flows."""

    def __init__(self) -> None:
        self.profiles: dict[str, dict] = {}
        self.questions: list[Question] = _load_seed_drill_questions()
        self.micro_lessons: dict[str, MicroLesson] = _load_seed_micro_lessons()
        self.skill_states: dict[tuple[str, str], SkillState] = {}
        self.review_queue: dict[tuple[str, str], ReviewItem] = {}
        self.attempts: list[dict] = []
        self.mock_questions: dict[str, Question] = {}
        self.mock_attempts: list = []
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
        self.suggestions: list[dict] = []

    def submit_suggestion(self, user_id: str | None, category: str, message: str) -> None:
        self.suggestions.append(
            {
                "user_id": user_id,
                "category": category.strip(),
                "message": message.strip(),
            }
        )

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
        profile["diagnostic_state_json"] = None

    def save_diagnostic_progress(self, user_id: str, state_json: dict | None) -> None:
        profile = self.profiles.setdefault(
            user_id, {"user_id": user_id, "target_score": 1500}
        )
        profile["diagnostic_state_json"] = state_json

    def save_sprint_bests(self, user_id: str, sprint_bests: dict) -> None:
        profile = self.profiles.setdefault(
            user_id, {"user_id": user_id, "target_score": 1500}
        )
        profile["sprint_bests_json"] = dict(sprint_bests)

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

    def get_missed_question_ids(self, user_id: str) -> list[str]:
        latest_by_qid: dict[str, tuple[bool, datetime]] = {}
        for att in self.attempts:
            if att["user_id"] != user_id:
                continue
            qid = str(att["question_id"])
            ts = att["created_at"]
            prev = latest_by_qid.get(qid)
            if prev is None or ts >= prev[1]:
                latest_by_qid[qid] = (bool(att["is_correct"]), ts)
        unresolved = [
            (qid, ts)
            for qid, (is_correct, ts) in latest_by_qid.items()
            if not is_correct
        ]
        unresolved.sort(key=lambda item: (item[1], item[0]))
        return [qid for qid, _ in unresolved]

    def get_recent_band13_outcomes(
        self, user_id: str, limit: int = 15, *, retake_ids: set[str] | None = None
    ) -> dict[str, list[bool]]:
        if limit <= 0:
            return {"rw": [], "math": []}
        if retake_ids is None:
            retake_ids = {
                ma.id
                for ma in self.mock_attempts
                if ma.user_id == user_id and ma.is_retake
            }
        q_map = {q.id: q for q in self.questions}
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

    def get_attempt_counts(
        self, user_id: str, *, retake_ids: set[str] | None = None
    ) -> tuple[int, int]:
        if retake_ids is None:
            retake_ids = {
                ma.id
                for ma in self.mock_attempts
                if ma.user_id == user_id and ma.is_retake
            }
        q_map = {q.id: q for q in self.questions}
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

    def get_performance_diagnostics(
        self, user_id: str, *, retake_ids: set[str] | None = None
    ) -> dict:
        if retake_ids is None:
            retake_ids = {
                ma.id
                for ma in self.mock_attempts
                if ma.user_id == user_id and ma.is_retake
            }
        q_map = {q.id: q for q in self.questions}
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

    def save_study_prefs(self, user_id: str, study_prefs: dict) -> None:
        self.profiles[user_id]["study_prefs_json"] = study_prefs

    def count_attempts_today(self, user_id: str) -> int:
        today_start = datetime.now(timezone.utc).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        return sum(
            1
            for att in self.attempts
            if att["user_id"] == user_id and att["created_at"] >= today_start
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


def _choice_button(at, choice_key: str):
    matches = [b for b in at.button if b.key and b.key.endswith(f"_choice_{choice_key}")]
    assert matches, f"MCQ choice {choice_key!r} not found"
    return matches[0]


def _has_mcq_choices(at) -> bool:
    return any(b.key and b.key.endswith("_choice_A") for b in at.button)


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

    malformed_svg = (
        '<svg viewBox="0 0 100 100" onload="alert(1)">'
        "<script>alert(2)</script>"
        "<scr<script>alert(2)</script>ipt>alert(2)</script>"
        '<a xlink:href="javascript:alert(3)"><circle cx="50" cy="50" r="10" onclick="evil()"/></a>'
        "</svg>"
    )
    assert sanitize_svg(malformed_svg) == ""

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

    at.text_input(key="signup_email").set_value("student@example.com")
    at.text_input(key="signup_password").set_value("strongpass1")
    at.text_input(key="signup_confirm_password").set_value("strongpass1")
    at.button(key="signup_submit").click().run()
    assert not at.exception
    assert len(fake_db.sign_up_calls) == 0
    assert any("13" in e.value or "terms" in e.value.lower() for e in at.error)
    assert at.session_state["signup_password"] == ""
    assert at.session_state["signup_confirm_password"] == ""

    at.checkbox(key="signup_tos_accepted").check()
    at.text_input(key="signup_password").set_value("short7")
    at.text_input(key="signup_confirm_password").set_value("short7")
    at.button(key="signup_submit").click().run()
    assert not at.exception
    assert len(fake_db.sign_up_calls) == 0
    assert any("8" in e.value for e in at.error)
    assert at.session_state["signup_password"] == ""
    assert at.session_state["signup_confirm_password"] == ""

    at.text_input(key="signup_password").set_value("strongpass1")
    at.text_input(key="signup_confirm_password").set_value("different1")
    at.button(key="signup_submit").click().run()
    assert not at.exception
    assert len(fake_db.sign_up_calls) == 0
    assert any("match" in e.value.lower() for e in at.error)
    assert at.session_state["signup_password"] == ""
    assert at.session_state["signup_confirm_password"] == ""

    at.text_input(key="signup_password").set_value("strongpass1")
    at.text_input(key="signup_confirm_password").set_value("strongpass1")
    at.button(key="signup_submit").click().run()
    assert not at.exception
    assert len(fake_db.sign_up_calls) == 1
    assert fake_db.sign_up_calls[0]["tos_version"] == TOS_VERSION
    assert any("confirm" in s.value.lower() or "email" in s.value.lower() for s in at.success)

    for k in ("signup_password", "signup_confirm_password"):
        assert not at.session_state[k] if k in at.session_state else True


def test_login_generic_error_and_successful_login_without_password_in_session_state():
    fake_db = FakeAppDB()
    at = AppTest.from_file(APP_PATH, default_timeout=10)
    at.session_state["_test_db"] = fake_db
    at.run()

    at.text_input(key="login_email").set_value("student@example.com")
    at.text_input(key="login_password").set_value("wrongpass1")
    at.button(key="login_submit").click().run()
    assert not at.exception
    assert any("Invalid email or password" in e.value for e in at.error)
    assert "user" not in at.session_state
    assert at.session_state["login_password"] == ""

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

    pre_md = "\n".join(m.value for m in at.markdown)
    assert "https://litter1809-tech.github.io/privacy.html" in pre_md
    assert "https://litter1809-tech.github.io/terms.html" in pre_md

    at.query_params["page"] = "terms"
    at.run()
    assert not at.exception
    assert TRADEMARK_DISCLAIMER in "\n".join(m.value for m in at.markdown)

    at.query_params["page"] = "privacy"
    at.run()
    assert not at.exception
    assert "never sold" in "\n".join(m.value for m in at.markdown).lower()
    at.button(key="legal_qp_back_btn").click().run()
    assert not at.exception
    assert "page" not in at.query_params

    fake_db.profiles["u-1"] = {"user_id": "u-1", "target_score": 1500, "diagnostic_completed": False}
    at.session_state["user"] = {"id": "u-1", "email": "student@example.com"}
    at.session_state["access_token"] = "jwt-1"
    at.session_state["current_page"] = "Dashboard"
    at.run()
    post_md = "\n".join(m.value for m in at.markdown)
    assert "https://litter1809-tech.github.io/privacy.html" in post_md
    assert "https://litter1809-tech.github.io/terms.html" in post_md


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

    assert len(at.sidebar.button) == 0
    at.button(key="nav_Account Settings").click().run()
    assert not at.exception
    assert at.button(key="back_to_dashboard").label == "← Back to Dashboard"

    assert len(at.download_button) == 0
    _button_by_label(at.button, "Prepare Export").click().run()
    assert not at.exception
    assert len(at.download_button) == 1
    dl = at.download_button[0]
    assert dl.label == "Download My Data"
    assert dl.proto.url
    assert fake_db.export_user_data("u-1")["profile"]["user_id"] == "u-1"

    at.number_input(key="settings_target_score").set_value(850)
    _button_by_label(at.button, "Save Target Score").click().run()
    assert not at.exception
    assert fake_db.profiles["u-1"]["target_score"] == 850
    at.number_input(key="settings_target_score").set_value(1560)
    _button_by_label(at.button, "Save Target Score").click().run()
    assert not at.exception
    assert fake_db.profiles["u-1"]["target_score"] == 1560

    at.text_input(key="settings_new_password").set_value("newstrongpass9")
    at.text_input(key="settings_confirm_password").set_value("newstrongpass9")
    _button_by_label(at.button, "Update Password").click().run()
    assert not at.exception
    assert len(fake_db.update_password_calls) == 1
    assert at.session_state["settings_new_password"] == ""
    assert at.session_state["settings_confirm_password"] == ""

    at.text_input(key="settings_delete_confirm").set_value("delete")
    _button_by_label(at.button, "Delete My Account").click().run()
    assert not at.exception
    assert fake_db.delete_account_tokens == []
    assert any("DELETE" in e.value for e in at.error)

    at.text_input(key="settings_delete_confirm").set_value("DELETE")
    _button_by_label(at.button, "Delete My Account").click().run()
    assert not at.exception
    assert fake_db.delete_account_tokens == ["jwt-secret-1"]
    assert "user" not in at.session_state
    assert "access_token" not in at.session_state
    assert "refresh_token" not in at.session_state

    at.session_state["user"] = {"id": "u-1", "email": "student@example.com"}
    at.session_state["access_token"] = "jwt-secret-2"
    at.session_state["refresh_token"] = "ref-secret-2"
    at.run()
    at.button(key="nav_Account Settings").click().run()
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


def test_exam_widgets_svg_desmos_and_reference_sheet():
    at = AppTest.from_string(
        """
from easysat.ui.styles import (
    render_desmos_drawer,
    render_math_reference_sheet,
    render_svg,
)
render_svg('<svg viewBox="0 0 10 10" onload="evil()"><script>x</script><circle cx="5" cy="5" r="2"/></svg>')
render_desmos_drawer("t_")
render_math_reference_sheet()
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
    assert "load desmos" in at.toggle[0].label.lower()

    at.toggle(key="t_desmos_load").set_value(True).run()
    assert not at.exception
    at.toggle(key="t_desmos_float").set_value(True).run()
    assert not at.exception
    at.button(key="t_desmos_dock_btn").click().run()
    assert not at.exception
    assert at.toggle(key="t_desmos_float").value is False


def test_svg_xml_allowlist_blocks_bypass_vectors_and_preserves_seed_and_text():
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

    labeled = '<svg viewBox="0 0 100 40"><text x="5" y="20">Data: Trial 1</text></svg>'
    assert "Data: Trial 1" in sanitize_svg(labeled)

    seed_root = Path(__file__).resolve().parent.parent / "content" / "seed"
    drills = json.loads((seed_root / "starter_drills.json").read_text(encoding="utf-8"))
    seed_svgs = [q["svg_markup"] for q in drills if q.get("svg_markup")]
    assert len(seed_svgs) == 5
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
    _button_by_label(at.button, "Open Bluebook Tracker")

    for spec in DOMAINS.values():
        assert spec.label in text

    diag_cta.click().run()
    assert not at.exception
    assert at.session_state["current_page"] == "Baseline Diagnostic"


def test_baseline_diagnostic_adaptive_flow_hides_explanations_and_unlocks_dashboard():
    fake_db = FakeAppDB()
    at = _setup_authenticated_app(fake_db, diagnostic_completed=False)
    at.session_state["current_page"] = "Baseline Diagnostic"
    at.run()
    assert not at.exception

    intro_text = _all_rendered_text(at).lower()
    assert "12" in intro_text and "6" in intro_text
    _button_by_label(at.button, "Pause & Go to Drills")

    for step_idx in range(16):
        page_text = _all_rendered_text(at)
        assert "Core Takeaway" not in page_text
        assert "Clean Solution" not in page_text
        assert "Why Wrong Choices Fail" not in page_text

        if _has_mcq_choices(at):
            _choice_button(at, "A").click().run()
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
    assert "foundational reliability cap" not in dash_text.lower()


def test_drill_view_hides_band_validates_spr_inline_and_renders_3_block_explanation_and_flag():
    fake_db = FakeAppDB()
    spr_q = next(q for q in fake_db.questions if q.id == "10000000-0000-4000-8000-000000000039")
    rw_q = next(q for q in fake_db.questions if q.id == "10000000-0000-4000-8000-000000000001")
    fake_db.questions = [spr_q, rw_q]

    at = _setup_authenticated_app(fake_db, diagnostic_completed=True)
    at.session_state["current_page"] = "Adaptive Drills"
    at.run()
    assert not at.exception

    at.selectbox(key="drill_focus_filter").select("Math").run()
    assert not at.exception

    before_text = _all_rendered_text(at)
    assert "2/10" not in before_text
    assert DOMAINS[spr_q.domain].label not in before_text
    assert SUBSKILLS[spr_q.sub_skill].label not in before_text
    assert any("desmos" in exp.label.lower() for exp in at.expander)
    assert any("reference sheet" in exp.label.lower() for exp in at.expander)

    at.text_input[0].set_value("1/0")
    _button_by_label(at.button, "Submit Answer").click().run()
    assert not at.exception
    assert len(fake_db.attempts) == 0
    assert any("zero" in err.value.lower() for err in at.error)

    at.text_input[0].set_value("64")
    _button_by_label(at.button, "Submit Answer").click().run()
    assert not at.exception
    assert len(fake_db.attempts) == 1
    assert fake_db.attempts[0]["is_correct"] is True
    assert 0 <= fake_db.attempts[0]["elapsed_seconds"] <= 600

    after_spr_text = _all_rendered_text(at)
    assert "2/10" in after_spr_text
    assert DOMAINS[spr_q.domain].label in after_spr_text
    assert SUBSKILLS[spr_q.sub_skill].label in after_spr_text
    assert "Core Takeaway" in after_spr_text
    assert "Clean Solution" in after_spr_text
    assert "Why Wrong Choices Fail" not in after_spr_text

    at.selectbox(key="drill_focus_filter").select("Reading & Writing").run()
    assert not at.exception
    before_rw = _all_rendered_text(at)
    assert "2/10" not in before_rw
    assert DOMAINS[rw_q.domain].label not in before_rw
    assert "Nadia Okafor" in before_rw

    assert not any("crossout" in c.label.lower() or "strike " in c.label.lower() for c in at.checkbox)
    crossout_a = [b for b in at.button if b.key and b.key.endswith("_crossout_A")][0]
    crossout_a.click().run()
    assert not at.exception
    assert _choice_button(at, "A").label.startswith("~~")
    assert _choice_button(at, "A").proto.type == "secondary"
    assert len(fake_db.attempts) == 1

    _choice_button(at, "A").click().run()
    assert _choice_button(at, "A").proto.type == "primary"
    _choice_button(at, "A").click().run()
    assert _choice_button(at, "A").proto.type == "secondary"
    assert _choice_button(at, "A").label.startswith("~~")

    [b for b in at.button if b.key and b.key.endswith("_crossout_A")][0].click().run()
    assert not at.exception
    assert not _choice_button(at, "A").label.startswith("~~")

    _choice_button(at, "A").click().run()
    _button_by_label(at.button, "Submit Answer").click().run()
    assert not at.exception
    assert len(fake_db.attempts) == 2
    attempt_id = fake_db.attempts[1]["id"]

    after_rw_text = _all_rendered_text(at)
    assert "Core Takeaway" in after_rw_text
    assert "Clean Solution" in after_rw_text
    assert "Why Wrong Choices Fail" in after_rw_text
    assert "Reverse Logic" in after_rw_text
    assert "reverse_logic" not in after_rw_text
    assert "Contradicts the goal" in after_rw_text
    assert "Why I missed this" not in after_rw_text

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
    wic_questions = [q for q in fake_db.questions if q.sub_skill == "words_in_context"]
    assert len(wic_questions) == 2
    fake_db.questions = wic_questions
    lesson = fake_db.get_micro_lesson("words_in_context")
    assert lesson is not None

    at = _setup_authenticated_app(fake_db, diagnostic_completed=True)
    at.session_state["current_page"] = "Adaptive Drills"
    at.run()
    assert not at.exception

    first_prompt = _all_rendered_text(at)
    q1 = next(q for q in wic_questions if q.stimulus_md[:25] in first_prompt)
    wrong_1 = next(c.key for c in q1.choices if c.key != q1.correct_answer)
    _choice_button(at, wrong_1).click().run()
    _button_by_label(at.button, "Submit Answer").click().run()
    assert not at.exception
    assert fake_db.skill_states[("u-1", "words_in_context")].recent_misses_streak == 1
    assert "Quick Concept Card" not in _all_rendered_text(at)

    _button_by_label(at.button, "Next Question").click().run()
    assert not at.exception
    second_prompt = _all_rendered_text(at)
    q2 = next(q for q in wic_questions if q.stimulus_md[:25] in second_prompt)
    wrong_2 = next(c.key for c in q2.choices if c.key != q2.correct_answer)
    _choice_button(at, wrong_2).click().run()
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
    svg_q = next(q for q in fake_db.questions if q.id == "10000000-0000-4000-8000-000000000027")
    assert svg_q.svg_markup and svg_q.desmos_tip

    at = _setup_authenticated_app(fake_db, diagnostic_completed=False)
    at.session_state["current_page"] = "Baseline Diagnostic"
    at.run()
    assert not at.exception

    _choice_button(at, "A").click().run()
    _button_by_label(at.button, "Submit Answer").click().run()
    assert "Question 2 of 16" in at.progress[0].proto.text
    _button_by_label(at.button, "Pause & Go to Drills").click().run()
    assert not at.exception
    assert at.session_state["current_page"] == "Adaptive Drills"

    at.button(key="back_to_dashboard").click().run()
    at.button(key="nav_Baseline Diagnostic").click().run()
    assert not at.exception
    assert len(at.session_state["diag_state"]["rw_results"]) == 1

    at.button(key="back_to_dashboard").click().run()
    assert not at.exception
    _button_by_label(at.button, "Practice Linear Functions").click().run()
    assert not at.exception
    assert at.session_state["current_page"] == "Adaptive Drills"
    assert at.selectbox(key="drill_focus_filter").value == "Specific Sub-skill"
    assert at.selectbox(key="drill_subskill_filter").value == "linear_functions"

    fake_db.questions = [svg_q]
    at.session_state["drill_state"]["current_question"] = None
    at.run()
    assert not at.exception
    assert any("<svg" in h.value.lower() for h in at.html)

    _choice_button(at, svg_q.correct_answer).click().run()
    _button_by_label(at.button, "Submit Answer").click().run()
    assert not at.exception
    assert "Desmos Speed Trick" in _all_rendered_text(at)
    assert "Desmos Shortcut" not in _all_rendered_text(at)
    assert svg_q.desmos_tip in _all_rendered_text(at)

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


def test_official_bluebook_companion_tracker_logs_safely_and_escapes_notes():
    fake_db = FakeAppDB()
    at = _setup_authenticated_app(fake_db, diagnostic_completed=True)
    at.session_state["current_page"] = "Bluebook Tracker"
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
    at.session_state["current_page"] = "Bluebook Tracker"
    at.run()
    assert not at.exception

    at.date_input(key="bb_taken_date").set_value(None)
    at.button(key="bb_submit").click().run()
    assert not at.exception
    assert len(fake_db.bluebook_logs) == 0
    assert any("valid test date" in err.value.lower() for err in at.error)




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

    assert "Isomorphic passage" in _all_rendered_text(at)
    assert at.session_state["drill_state"]["current_question"].id == q_iso.id
    assert at.session_state["drill_state"].get("review_item_id") == due_item.id

    _choice_button(at, q_iso.correct_answer).click().run()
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

    assert len(at.sidebar.button) == 0
    assert at.button(key="back_to_dashboard").label == "← Back to Dashboard"
    assert "student@example.com" not in _all_rendered_text(at)

    lock_text = _all_rendered_text(at).lower()
    assert "already completed" in lock_text
    assert all(b.label != "Retake Baseline Diagnostic" for b in at.button)
    assert at.session_state["diag_state"]["current_question"] is None
    assert fake_db.skill_states[("u-1", "circles")] == prior_circles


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
    fake_db.questions = [q_wic_custom, q_math]

    now_utc = datetime.now(timezone.utc)
    fake_db.record_drill_attempt("u-1", q_wic_custom, "A", True, 30, now=now_utc - timedelta(minutes=10))
    fake_db.record_drill_attempt("u-1", q_wic_custom, "B", False, 35, now=now_utc - timedelta(minutes=9))
    fake_db.record_drill_attempt("u-1", q_wic_custom, "B", False, 35, now=now_utc - timedelta(minutes=8))
    fake_db.record_drill_attempt("u-1", q_wic_custom, "D", False, 35, now=now_utc - timedelta(minutes=7))
    fake_db.record_drill_attempt("u-1", q_math, q_math.correct_answer, True, 30, now=now_utc - timedelta(minutes=6))
    fake_db.record_drill_attempt("u-1", q_math, q_math.correct_answer, True, 30, now=now_utc - timedelta(minutes=5))

    at = _setup_authenticated_app(fake_db, diagnostic_completed=True)
    at.session_state["current_page"] = "Dashboard"
    at.run()
    assert not at.exception

    text = _all_rendered_text(at)
    assert "25%" in text
    assert "100%" in text
    assert "Top R&W Trap Types Missed" in text
    assert "Reverse Logic" in text
    assert "Out of Scope" in text
    assert "reverse_logic" not in text
    assert "out_of_scope" not in text
    assert "wrong_punctuation" not in text


def _make_test_jwt(exp: int) -> str:
    import base64
    hdr = base64.urlsafe_b64encode(b'{"alg":"HS256","typ":"JWT"}').rstrip(b"=").decode()
    pay = base64.urlsafe_b64encode(json.dumps({"sub": "u-1", "exp": exp}).encode()).rstrip(b"=").decode()
    return f"{hdr}.{pay}.sig"


def test_get_db_reuses_cached_client_and_refreshes_expiring_jwt():
    import time
    import app as easysat_app

    fake_secrets = {"SUPABASE_URL": "https://proj.supabase.co", "SUPABASE_ANON_KEY": "anon-key"}
    fresh_jwt = _make_test_jwt(int(time.time()) + 3600)
    expiring_jwt = _make_test_jwt(int(time.time()) + 10)
    fake_state = {"access_token": fresh_jwt, "refresh_token": "tok-r"}
    c1 = SimpleNamespace(name="c1", auth=SimpleNamespace(get_session=lambda: None))
    c2 = SimpleNamespace(name="c2", auth=SimpleNamespace(get_session=lambda: None))

    with (
        patch.object(easysat_app.st, "secrets", fake_secrets),
        patch.object(easysat_app.st, "session_state", fake_state),
        patch("app.create_supabase_client", side_effect=[c1, c2]) as mock_factory,
    ):
        db1 = easysat_app.get_db()
        db2 = easysat_app.get_db()
        assert db1 is db2
        assert mock_factory.call_count == 1

        fake_state["access_token"] = expiring_jwt
        db3 = easysat_app.get_db()
        assert db3.client is c2
        assert mock_factory.call_count == 2


def test_diagnostic_progress_persists_across_session_reload():
    fake_db = FakeAppDB()
    at1 = _setup_authenticated_app(fake_db, diagnostic_completed=False)
    at1.session_state["current_page"] = "Baseline Diagnostic"
    at1.run()
    assert not at1.exception

    _choice_button(at1, "A").click().run()
    _button_by_label(at1.button, "Submit Answer").click().run()
    assert not at1.exception
    assert fake_db.profiles["u-1"].get("diagnostic_state_json") is not None

    saved_diag = fake_db.profiles["u-1"]["diagnostic_state_json"]
    at2 = _setup_authenticated_app(fake_db, diagnostic_completed=False)
    fake_db.profiles["u-1"]["diagnostic_state_json"] = saved_diag
    at2.session_state["current_page"] = "Baseline Diagnostic"
    at2.run()
    assert not at2.exception
    assert len(at2.session_state["diag_state"]["rw_results"]) == 1
    assert "Question 2 of 16" in at2.get("progress")[0].proto.text


def test_escape_currency_dollars_handles_latex_and_prose_currency():
    from easysat.ui.styles import escape_currency_dollars

    assert (
        escape_currency_dollars(r"Adult $\$12$ and child $\$8$, total $\$960$.")
        == "Adult &#36;12 and child &#36;8, total &#36;960."
    )
    assert escape_currency_dollars(r"$250 \times 1.60 = \$400$") == r"$250 \times 1.60 = \textdollar 400$"
    assert escape_currency_dollars("$5 < AC < 23$") == "$5 < AC < 23$"
    assert escape_currency_dollars("($400 < $750) and ($ millions)") == "(&#36;400 < &#36;750) and (&#36; millions)"
    assert escape_currency_dollars("$2ab$ and $3x$ and $11$") == "$2ab$ and $3x$ and $11$"
    assert escape_currency_dollars(r"Costs $\$54$", html_entity=False) == r"Costs \$54"
    assert (
        escape_currency_dollars("Price Spikes (> $200/MWh) and ($46.2/MWh)")
        == "Price Spikes (> &#36;200/MWh) and (&#36;46.2/MWh)"
    )


def test_sanitize_stimulus_html_currency_math_and_seed_guard():
    import re
    from easysat.ui.styles import sanitize_stimulus_html

    tutor_raw = (
        r"A tutor charges $\$35$ per hour plus a one-time $\$20$ materials fee. "
        r"A student has a budget of at most $\$300$ for tutoring."
    )
    tutor_out = sanitize_stimulus_html(tutor_raw)
    assert tutor_out == (
        "A tutor charges &#36;35 per hour plus a one-time &#36;20 materials fee. "
        "A student has a budget of at most &#36;300 for tutoring."
    )
    assert "\\textdollar" not in tutor_out
    assert "$$" not in tutor_out

    ineq_out = sanitize_stimulus_html("1. Add $4$ to both sides: $3x > 15$.\n2. Of the choices, only $6 > 5$.")
    assert "$6 > 5$" in ineq_out
    assert "$6 < k < 12$" in sanitize_stimulus_html("$6 < k < 12$")
    assert r"\frac{40 - 28}{16 - 10} = \textdollar 2" in sanitize_stimulus_html(
        r"adds $\frac{40 - 28}{16 - 10} = \$2$."
    )

    seed_dir = Path(__file__).resolve().parents[1] / "content" / "seed"
    for path in sorted(seed_dir.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        strings: list[tuple[str, str]] = []
        if isinstance(data, list):
            for idx, item in enumerate(data):
                if isinstance(item, dict):
                    qid = str(item.get("id") or item.get("slug") or f"idx-{idx}")
                    for k, v in item.items():
                        if isinstance(v, str) and "$" in v:
                            strings.append((f"{qid}.{k}", v))
                        elif isinstance(v, list):
                            for sub in v:
                                if isinstance(sub, dict):
                                    for sk, sv in sub.items():
                                        if isinstance(sv, str) and "$" in sv:
                                            strings.append((f"{qid}.{k}.{sk}", sv))
        for label, raw in strings:
            out = sanitize_stimulus_html(raw)
            stripped = re.sub(r"\$\$[\s\S]*?\$\$", "", out).replace("\\$", "")
            assert stripped.count("$") % 2 == 0, f"Unbalanced $ in {path.name}:{label}: {out}"
            if "\\textdollar" in out:
                assert re.search(r"\$[^$\n]*\\textdollar[^$\n]*\$", out), (
                    f"Unclosed \\textdollar in {path.name}:{label}: {out}"
                )
            for m in re.finditer(r"\$\$([^$]+)\$\$", out):
                inner = re.sub(r"\\text\{[^}]*\}|\\[a-zA-Z]+", "", m.group(1))
                assert len(re.findall(r"\b[a-zA-Z]{3,}\b", inner)) < 3, (
                    f"Prose promoted to display math in {path.name}:{label}: {m.group(0)}"
                )


def test_sanitize_stimulus_html_blocks_xss_inside_math():
    from easysat.ui.styles import sanitize_stimulus_html

    xss = sanitize_stimulus_html("$<script>alert(1)</script>$")
    assert "<script" not in xss.lower()
    assert "&lt;script" in xss

    math_ineq = sanitize_stimulus_html("$x < 5$ and $a<b$")
    assert "$x < 5$" in math_ineq
    assert "$a<b$" in math_ineq


def test_auth_gate_guest_preview_sample_question():
    fake_db = FakeAppDB()
    at = AppTest.from_file(str(APP_PATH), default_timeout=15)
    at.session_state["_test_db"] = fake_db
    at.run()
    assert not at.exception

    at.button(key="auth_guest_preview_btn").click().run()
    assert not at.exception
    assert _has_mcq_choices(at)

    _choice_button(at, "B").click().run()
    at.button(key="guest_preview_submit").click().run()
    assert not at.exception
    assert "Correct!" in _all_rendered_text(at)
    assert "Core Takeaway" in _all_rendered_text(at)


def test_format_math_blocks_promotes_long_expressions_only():
    from easysat.ui.styles import format_math_blocks

    long_prompt = "Which expression is equivalent to $(3x^2 - 4x + 7) - (x^2 + 5x - 2)$?"
    formatted = format_math_blocks(long_prompt)
    assert r"$$(3x^2 - 4x + 7) - (x^2 + 5x - 2)\text{ ?}$$" in formatted
    assert not formatted.endswith("?")

    short_prompt = "If $x$ and $y$ satisfy $x + y = 5$, find $x$."
    assert format_math_blocks(short_prompt) == short_prompt


def test_dashboard_try_similar_trap_launches_and_clears_adaptive_drill():
    from easysat.taxonomy import format_label

    fake_db = FakeAppDB()
    rw_q = next(q for q in fake_db.questions if q.section == "rw" and q.choices)
    wrong_choice = next(c for c in rw_q.choices if c.key != rw_q.correct_answer and c.trap_type)
    target_trap = wrong_choice.trap_type
    fake_db.record_drill_attempt("u-1", rw_q, wrong_choice.key, is_correct=False, elapsed_seconds=30)

    at = _setup_authenticated_app(fake_db, diagnostic_completed=True)
    at.run()
    assert not at.exception

    try_btn = at.button(key=f"dash_try_trap_{target_trap}")
    try_btn.click().run()
    assert not at.exception
    assert at.session_state["current_page"] == "Adaptive Drills"
    assert f"Practicing trap: **{format_label(target_trap)}**" in _all_rendered_text(at)

    selected_q = at.session_state["drill_state"]["current_question"]
    assert selected_q is not None
    assert selected_q.section == "rw"
    assert any(c.trap_type == target_trap for c in (selected_q.choices or []))

    at.button(key="drill_clear_trap_filter").click().run()
    assert not at.exception
    assert at.session_state["drill_state"]["trap_filter"] is None
    assert "Practicing trap:" not in _all_rendered_text(at)


def test_math_explanation_shows_desmos_speed_trick():
    fake_db = FakeAppDB()
    math_q = next(
        q for q in fake_db.questions
        if q.section == "math" and q.sub_skill == "systems_linear_eq"
    )
    math_q = math_q.model_copy(update={"desmos_tip": None})
    fake_db.questions = [math_q]

    at = _setup_authenticated_app(fake_db, diagnostic_completed=True)
    at.session_state["current_page"] = "Adaptive Drills"
    at.run()
    assert not at.exception

    if _has_mcq_choices(at):
        _choice_button(at, math_q.correct_answer).click().run()
    else:
        at.text_input[0].set_value(math_q.correct_answer)
    _button_by_label(at.button, "Submit Answer").click().run()
    assert not at.exception
    text = _all_rendered_text(at)
    assert "Desmos Speed Trick" in text
    assert "Desmos" in text
    assert at.session_state["drill_state"]["elapsed_seconds"] >= 1
    assert "0s /" not in text


def test_five_minute_blitz_flow_summary_and_personal_best():
    fake_db = FakeAppDB()
    at = _setup_authenticated_app(fake_db, diagnostic_completed=True)
    at.session_state["current_page"] = "Adaptive Drills"
    at.run()
    assert not at.exception

    at.selectbox(key="drill_focus_filter").select("5-Minute Blitz").run()
    assert not at.exception
    assert at.selectbox(key="drill_sprint_section").value == "Reading & Writing (5:00)"

    for idx in range(6):
        assert f"Blitz #{idx + 1}" in _all_rendered_text(at)
        assert at.session_state["drill_state"]["selection_reason"] == "elo_matched"
        cur_q = at.session_state["drill_state"]["current_question"]
        if idx == 0 and _has_mcq_choices(at):
            wrong_key = next(c.key for c in cur_q.choices if c.key != cur_q.correct_answer)
            _choice_button(at, wrong_key).click().run()
        elif _has_mcq_choices(at):
            _choice_button(at, cur_q.correct_answer).click().run()
        else:
            at.text_input[0].set_value(cur_q.correct_answer)
        _button_by_label(at.button, "Submit Answer").click().run()
        assert not at.exception
        _button_by_label(at.button, "Next Question").click().run()
        assert not at.exception

    _button_by_label(at.button, "End Sprint").click().run()
    assert not at.exception
    summary_text = _all_rendered_text(at)
    assert "5-Minute Blitz Summary" in summary_text
    assert "New Personal Best!" in summary_text
    assert "5 correct" in summary_text
    assert "blitz pts" in summary_text
    rw_best = fake_db.profiles["u-1"]["sprint_bests_json"]["rw"]
    assert rw_best["correct"] == 5
    assert rw_best["weighted_score"] > 0
    assert rw_best["avg_difficulty"] >= 1.0

    _button_by_label(at.button, "Play Again")
    _button_by_label(at.button, "Review Missed Questions")

    at.button(key="back_to_dashboard").click().run()
    assert not at.exception
    dash_text = _all_rendered_text(at)
    assert "5-Minute Sprint Bests" in dash_text
    assert "R&W Best: 5 correct" in dash_text
    assert f"avg {rw_best['avg_difficulty']:.1f}/10" in dash_text


def test_review_missed_questions_spaced_order_and_empty_state():
    fake_db = FakeAppDB()
    at = _setup_authenticated_app(fake_db, diagnostic_completed=True)
    at.session_state["current_page"] = "Adaptive Drills"
    at.run()
    assert not at.exception

    at.selectbox(key="drill_focus_filter").select("Review Missed Questions").run()
    assert not at.exception
    assert "no missed questions waiting" in _all_rendered_text(at).lower()

    rw_qs = [q for q in fake_db.questions if q.section == "rw" and q.choices][:2]
    q_older, q_newer = rw_qs[0], rw_qs[1]
    fake_db.record_drill_attempt("u-1", q_older, "A" if q_older.correct_answer != "A" else "B", is_correct=False, elapsed_seconds=20)
    fake_db.attempts[-1]["created_at"] = datetime.now(timezone.utc) - timedelta(days=3)
    fake_db.record_drill_attempt("u-1", q_newer, "A" if q_newer.correct_answer != "A" else "B", is_correct=False, elapsed_seconds=20)
    fake_db.attempts[-1]["created_at"] = datetime.now(timezone.utc) - timedelta(days=1)

    at.session_state["drill_state"]["current_question"] = None
    at.run()
    assert not at.exception
    assert "Spaced Review" in _all_rendered_text(at)
    assert at.session_state["drill_state"]["current_question"].id == q_older.id

    _choice_button(at, q_older.correct_answer).click().run()
    _button_by_label(at.button, "Submit Answer").click().run()
    _button_by_label(at.button, "Next Question").click().run()
    assert not at.exception
    assert at.session_state["drill_state"]["current_question"].id == q_newer.id


def test_plain_language_math_and_desmos_formatting():
    from easysat.ui.drill_view import _format_desmos_math, _plain_language_math

    assert _plain_language_math("Use Factoring, Discriminant, and Vieta Shortcuts") == (
        "Count Solutions and Find Their Sum or Product"
    )
    cleaned = _plain_language_math(
        r"Check the discriminant $\Delta = b^2 - 4ac$. By Vieta's formula, sum is $-b/a$."
    )
    assert "discriminant" not in cleaned.lower()
    assert "vieta" not in cleaned.lower()
    assert r"\Delta" not in cleaned

    assert _format_desmos_math("Graph `y = 2x^2 + 5x - 12` in Desmos.") == (
        "Graph $y = 2x^2 + 5x - 12$ in Desmos."
    )
    assert _format_desmos_math("Run `y1 ~ m*x1 + b` in Desmos.") == (
        r"Run $y_1 \sim mx_1 + b$ in Desmos."
    )
    raw_tip = "Graph y=3*abs(2x-5)-4 and y=23, find both x-intercepts of their intersection, and multiply them."
    formatted_tip = _format_desmos_math(raw_tip)
    assert "$y = 3|2x - 5| - 4$" in formatted_tip
    assert "$y = 23$" in formatted_tip
    assert "the $x$-coordinates of both intersection points" in formatted_tip
    assert _format_desmos_math(formatted_tip) == formatted_tip


def test_courses_view_renders_lessons_and_hands_off_to_adaptive_drills():
    fake_db = FakeAppDB()
    at = _setup_authenticated_app(fake_db, diagnostic_completed=True)
    at.run()
    assert not at.exception

    at.button(key="nav_Courses").click().run()
    assert not at.exception
    assert at.session_state["current_page"] == "Courses"
    assert at.button(key="back_to_dashboard").label == "← Back to Dashboard"

    rw_text = _all_rendered_text(at)
    assert "Core Concept Breakdown" in rw_text
    assert "Step-by-Step Examples" in rw_text
    assert "Example 1 (Standard Foundation)" in rw_text
    assert "Example 2 (Hard 750+ Twist)" in rw_text
    assert "Watch Out For" in rw_text
    assert "3-Question Mini Mastery Check" in rw_text

    at.selectbox(key="courses_section").select("Math").run()
    assert not at.exception
    at.selectbox(key="courses_topic_math").select("systems_linear_eq").run()
    assert not at.exception

    math_text = _all_rendered_text(at)
    assert "Desmos Speed Trick" in math_text

    _button_by_label(at.button, "Practice This Topic").click().run()
    assert not at.exception
    assert at.session_state["current_page"] == "Adaptive Drills"
    assert at.selectbox(key="drill_focus_filter").value == "Specific Sub-skill"
    assert at.selectbox(key="drill_subskill_filter").value == "systems_linear_eq"


def test_courses_desmos_mastery_track_video_sandbox_check_and_handoff():
    fake_db = FakeAppDB()
    at = _setup_authenticated_app(fake_db, diagnostic_completed=True)
    at.session_state["current_page"] = "Courses"
    at.run()
    assert not at.exception

    at.selectbox(key="courses_section").select("Desmos Mastery").run()
    assert not at.exception

    assert any(
        lb.url == "https://www.youtube.com/watch?v=e-O4nwVHQ-Y"
        for lb in at.link_button
    )
    text = _all_rendered_text(at)
    assert "The Last SAT Desmos Guide You'll Need" in text
    assert "When to Use Desmos" in text
    assert "Exact Desmos Moves" in text
    assert "Walkthrough 1" in text
    assert "Walkthrough 2" in text
    assert "Live Desmos Sandbox" in text
    assert "Quick Practice Check" in text
    assert "Check 3 (Hard)" in text
    assert len(at.selectbox(key="courses_topic_desmos").options) == 6

    at.radio(key="desmos_chk_equations_systems_0").set_value("$(2, 5)$").run()
    at.button(key="desmos_chk_btn_equations_systems_0").click().run()
    assert not at.exception
    assert "Correct!" in _all_rendered_text(at)

    at.button(key="courses_desmos_practice_equations_systems").click().run()
    assert not at.exception
    assert at.session_state["current_page"] == "Adaptive Drills"
    assert at.selectbox(key="drill_focus_filter").value == "Specific Sub-skill"
    assert at.selectbox(key="drill_subskill_filter").value == "systems_linear_eq"


def test_suggestions_view_submits_and_enforces_cooldown():
    fake_db = FakeAppDB()
    at = _setup_authenticated_app(fake_db, diagnostic_completed=True)
    at.run()
    assert not at.exception

    at.button(key="nav_Suggestions").click().run()
    assert not at.exception
    assert at.session_state["current_page"] == "Suggestions"
    assert at.button(key="back_to_dashboard").label == "← Back to Dashboard"

    at.button(key="sugg_submit").click().run()
    assert not at.exception
    assert "enter a suggestion" in _all_rendered_text(at).lower()
    assert len(fake_db.suggestions) == 0

    at.selectbox(key="sugg_category").select("Courses & Desmos")
    at.text_area(key="sugg_message").set_value("Add more Desmos regression drills.")
    at.button(key="sugg_submit").click().run()
    assert not at.exception
    assert "thank you" in _all_rendered_text(at).lower()
    assert len(fake_db.suggestions) == 1
    assert fake_db.suggestions[0]["category"] == "Courses & Desmos"

    at.text_area(key="sugg_message").set_value("Second rapid message.")
    at.button(key="sugg_submit").click().run()
    assert not at.exception
    assert "please wait" in _all_rendered_text(at).lower()
    assert len(fake_db.suggestions) == 1


def test_study_loop_dashboard_courses_desmos_and_topic_blitz():
    fake_db = FakeAppDB()
    at = _setup_authenticated_app(fake_db, diagnostic_completed=True)
    at.run()
    assert not at.exception
    assert "Recommended Next Step" in _all_rendered_text(at)

    at.button(key="dash_rec_desmos").click().run()
    assert not at.exception
    assert at.session_state["current_page"] == "Courses"
    assert at.selectbox(key="courses_section").value == "Desmos Mastery"
    assert any(exp.label == "Desmos Keyboard Shortcuts" for exp in at.expander)
    assert "x1 = [1...10]" in _all_rendered_text(at)

    at.button(key="courses_desmos_blitz_equations_systems").click().run()
    assert not at.exception
    assert at.session_state["current_page"] == "Adaptive Drills"
    assert at.selectbox(key="drill_focus_filter").value == "5-Minute Blitz"
    assert at.selectbox(key="drill_sprint_section").value == "Math (5:00)"
    assert "Systems of Two Linear Equations" in _all_rendered_text(at)

    cur_q = at.session_state["drill_state"]["current_question"]
    if _has_mcq_choices(at):
        wrong_key = next(c.key for c in cur_q.choices if c.key != cur_q.correct_answer)
        _choice_button(at, wrong_key).click().run()
    else:
        at.text_input[0].set_value("9999")
    _button_by_label(at.button, "Submit Answer").click().run()
    _button_by_label(at.button, "End Sprint").click().run()
    assert not at.exception

    summary_text = _all_rendered_text(at)
    assert "Missed topics:" in summary_text
    assert fake_db.profiles["u-1"].get("sprint_bests_json", {}).get("math") is None
    _button_by_label(at.button, "Open Course Lesson")
    at.button(key="sprint_open_desmos").click().run()
    assert not at.exception
    assert at.session_state["current_page"] == "Courses"
    assert at.selectbox(key="courses_section").value == "Desmos Mastery"

    now_utc = datetime.now(timezone.utc)
    fake_db.skill_states[("u-1", "boundaries")] = SkillState(
        user_id="u-1",
        sub_skill="boundaries",
        rating=1020.0,
        rd=120.0,
        attempts_count=3,
        updated_at=now_utc,
    )
    fake_db.skill_states[("u-1", "linear_equations_1")] = SkillState(
        user_id="u-1",
        sub_skill="linear_equations_1",
        rating=1280.0,
        rd=120.0,
        attempts_count=3,
        updated_at=now_utc,
    )
    at.button(key="back_to_dashboard").click().run()
    assert "Boundaries" in _all_rendered_text(at)
    at.button(key="dash_rec_course").click().run()
    assert not at.exception
    assert at.session_state["current_page"] == "Courses"
    assert at.selectbox(key="courses_section").value == "Reading & Writing"
    assert at.selectbox(key="courses_topic_rw").value == "boundaries"


def test_study_goal_settings_and_dashboard_countdown():
    fake_db = FakeAppDB()
    at = _setup_authenticated_app(fake_db, diagnostic_completed=True)
    at.run()
    assert not at.exception

    at.button(key="nav_Account Settings").click().run()
    target_day = datetime.now(timezone.utc).date() + timedelta(days=30)
    at.date_input(key="settings_test_date").set_value(target_day)
    at.number_input(key="settings_daily_goal").set_value(25)
    at.button(key="settings_save_prefs").click().run()
    assert not at.exception
    saved_prefs = fake_db.profiles["u-1"]["study_prefs_json"]
    assert saved_prefs["test_date"] == target_day.isoformat()
    assert saved_prefs["daily_goal"] == 25

    at.button(key="back_to_dashboard").click().run()
    at.button(key="nav_Adaptive Drills").click().run()
    cur_q = at.session_state["drill_state"]["current_question"]
    if _has_mcq_choices(at):
        wrong_key = next(c.key for c in cur_q.choices if c.key != cur_q.correct_answer)
        _choice_button(at, wrong_key).click().run()
    else:
        at.text_input[0].set_value("9999")
    _button_by_label(at.button, "Submit Answer").click().run()
    assert not at.exception
    assert "Why did you miss this?" not in _all_rendered_text(at)

    at.button(key="back_to_dashboard").click().run()
    dash_text = _all_rendered_text(at)
    assert "Daily Goal & Countdown" in dash_text
    assert "30 days until SAT" in dash_text
    assert any(
        "Today: 1 / 25 questions" in getattr(getattr(p, "proto", None), "text", "")
        for p in at.get("progress")
    )







