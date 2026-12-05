"""Supabase auth and Postgres persistence repository for EasySAT."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
import json
from typing import Any
import uuid

from supabase import Client, ClientOptions, create_client

from easysat.mock_engine import MockScoreResult, finalize_mock
from easysat.models import (
    BluebookLog,
    MicroLesson,
    MockAttempt,
    MockExam,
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
from easysat.taxonomy import SUBSKILLS

_VALID_STAGES = frozenset({"rw_m1", "rw_m2", "break", "math_m1", "math_m2", "done"})
_SECRET_FIELDS = frozenset(
    {
        "password",
        "encrypted_password",
        "access_token",
        "refresh_token",
        "token",
        "secret",
        "service_role_key",
    }
)


@dataclass(frozen=True)
class AuthResult:
    """Outcome of a Supabase Auth sign-up or sign-in operation."""

    ok: bool
    user_id: str | None = None
    email: str | None = None
    access_token: str | None = None
    refresh_token: str | None = None
    needs_email_confirmation: bool = False
    error: str | None = None


def _ensure_utc(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(timezone.utc)
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _parse_dt(value: Any) -> datetime:
    if isinstance(value, datetime):
        return _ensure_utc(value)
    if isinstance(value, str):
        normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
        return _ensure_utc(datetime.fromisoformat(normalized))
    raise ValueError(f"Invalid datetime value: {value!r}")


def _row_to_question(row: dict[str, Any]) -> Question:
    data = dict(row)
    choices_val = data.pop("choices_json", data.get("choices"))
    data["choices"] = choices_val
    return Question.model_validate(data)


def _strip_secrets(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            k: _strip_secrets(v)
            for k, v in value.items()
            if k.lower() not in _SECRET_FIELDS
        }
    if isinstance(value, list):
        return [_strip_secrets(item) for item in value]
    return value


def _skill_state_row(state: SkillState) -> dict[str, Any]:
    return {
        "user_id": state.user_id,
        "sub_skill": state.sub_skill,
        "rating": state.rating,
        "rd": state.rd,
        "attempts_count": state.attempts_count,
        "recent_misses_streak": state.recent_misses_streak,
        "avg_time_ratio": state.avg_time_ratio,
        "updated_at": _ensure_utc(state.updated_at).isoformat(),
    }


def _review_item_row(item: ReviewItem) -> dict[str, Any]:
    return {
        "id": item.id,
        "user_id": item.user_id,
        "question_id": item.question_id,
        "sub_skill": item.sub_skill,
        "band": item.band,
        "interval_days": item.interval_days,
        "due_at": _ensure_utc(item.due_at).isoformat(),
        "repetitions": item.repetitions,
        "status": item.status,
    }


def create_supabase_client(
    url: str,
    anon_key: str,
    access_token: str | None = None,
    refresh_token: str | None = None,
) -> Client:
    """Build a stateless per-session anon Supabase client for Streamlit reruns."""
    # Disable auto-refresh timers and disk persistence so Streamlit reruns never leak threads or files.
    options = ClientOptions(
        auto_refresh_token=False,
        persist_session=False,
    )
    if access_token and not refresh_token:
        options.headers["Authorization"] = f"Bearer {access_token}"
    client = create_client(url, anon_key, options=options)
    if access_token and refresh_token:
        client.auth.set_session(access_token, refresh_token)
    elif access_token:
        client.postgrest.auth(access_token)
    return client


class EasySATDB:
    """Supabase persistence and authentication boundary for EasySAT."""

    def __init__(self, client: Client) -> None:
        self.client = client

    # ------------------------------------------------------------------
    # Authentication
    # ------------------------------------------------------------------

    def sign_up(
        self,
        email: str,
        password: str,
        target_score: int = 1500,
        tos_version: str = "1.0",
    ) -> AuthResult:
        clean_email = email.strip()
        if not clean_email or "@" not in clean_email:
            return AuthResult(ok=False, error="Please enter a valid email address.")
        if len(password) < 8:
            return AuthResult(ok=False, error="Password must be at least 8 characters.")

        now_iso = datetime.now(timezone.utc).isoformat()
        try:
            resp = self.client.auth.sign_up(
                {
                    "email": clean_email,
                    "password": password,
                    "options": {
                        "data": {
                            "target_score": int(target_score),
                            "tos_version": tos_version,
                            "tos_accepted_at": now_iso,
                        }
                    },
                }
            )
        except Exception:
            return AuthResult(
                ok=False,
                error="Unable to create account. Please verify your email and try again.",
            )

        user = getattr(resp, "user", None)
        session = getattr(resp, "session", None)
        if user is None:
            return AuthResult(ok=False, error="Unable to create account.")

        return AuthResult(
            ok=True,
            user_id=user.id,
            email=getattr(user, "email", clean_email) or clean_email,
            access_token=getattr(session, "access_token", None) if session else None,
            refresh_token=getattr(session, "refresh_token", None) if session else None,
            needs_email_confirmation=session is None,
        )

    def sign_in(self, email: str, password: str) -> AuthResult:
        clean_email = email.strip()
        if not clean_email or not password:
            return AuthResult(ok=False, error="Invalid email or password")

        try:
            resp = self.client.auth.sign_in_with_password(
                {"email": clean_email, "password": password}
            )
        except Exception:
            return AuthResult(ok=False, error="Invalid email or password")

        user = getattr(resp, "user", None)
        session = getattr(resp, "session", None)
        if user is None or session is None:
            return AuthResult(ok=False, error="Invalid email or password")

        return AuthResult(
            ok=True,
            user_id=user.id,
            email=getattr(user, "email", clean_email) or clean_email,
            access_token=session.access_token,
            refresh_token=session.refresh_token,
            needs_email_confirmation=False,
        )

    def reset_password(self, email: str, redirect_to: str | None = None) -> None:
        clean_email = email.strip()
        if redirect_to:
            self.client.auth.reset_password_for_email(
                clean_email, {"redirect_to": redirect_to}
            )
        else:
            self.client.auth.reset_password_for_email(clean_email)

    def update_password(self, new_password: str) -> None:
        if len(new_password) < 8:
            raise ValueError("Password must be at least 8 characters.")
        self.client.auth.update_user({"password": new_password})

    def sign_out(self) -> None:
        self.client.auth.sign_out()

    # ------------------------------------------------------------------
    # Profiles
    # ------------------------------------------------------------------

    def get_profile(self, user_id: str) -> dict[str, Any]:
        resp = (
            self.client.table("profiles")
            .select("*")
            .eq("user_id", user_id)
            .limit(1)
            .execute()
        )
        rows = resp.data or []
        return dict(rows[0]) if rows else {}

    def update_target_score(self, user_id: str, target_score: int) -> None:
        if not (400 <= target_score <= 1600):
            raise ValueError("target_score must be between 400 and 1600.")
        (
            self.client.table("profiles")
            .update({"target_score": int(target_score)})
            .eq("user_id", user_id)
            .execute()
        )

    def mark_diagnostic_completed(self, user_id: str) -> None:
        (
            self.client.table("profiles")
            .update({"diagnostic_completed": True})
            .eq("user_id", user_id)
            .execute()
        )

    # ------------------------------------------------------------------
    # Content & Adaptive State Queries
    # ------------------------------------------------------------------

    def list_drill_questions(self, section: str | None = None) -> list[Question]:
        page_size = 1000
        offset = 0
        questions: list[Question] = []
        while True:
            query = (
                self.client.table("questions")
                .select("*")
                .eq("pool", "drill")
                .eq("status", "active")
            )
            if section is not None:
                query = query.eq("section", section)
            resp = query.order("id").range(offset, offset + page_size - 1).execute()
            rows = resp.data or []
            if not rows:
                break
            for row in rows:
                q = _row_to_question(row)
                if (
                    q.pool == "drill"
                    and q.status == "active"
                    and (section is None or q.section == section)
                ):
                    questions.append(q)
            if len(rows) < page_size:
                break
            offset += page_size
        return questions

    def get_micro_lesson(self, sub_skill: str) -> MicroLesson | None:
        resp = (
            self.client.table("micro_lessons")
            .select("*")
            .eq("sub_skill", sub_skill)
            .limit(1)
            .execute()
        )
        rows = resp.data or []
        return MicroLesson.model_validate(rows[0]) if rows else None

    def get_skill_states(self, user_id: str) -> dict[str, SkillState]:
        resp = (
            self.client.table("user_skill_state")
            .select("*")
            .eq("user_id", user_id)
            .execute()
        )
        return {
            row["sub_skill"]: SkillState.model_validate(row)
            for row in (resp.data or [])
        }

    def get_review_queue(self, user_id: str) -> list[ReviewItem]:
        resp = (
            self.client.table("review_queue")
            .select("*")
            .eq("user_id", user_id)
            .order("due_at")
            .execute()
        )
        return [ReviewItem.model_validate(row) for row in (resp.data or [])]

    def get_recent_attempt_timestamps(
        self, user_id: str, days: int = 14
    ) -> dict[str, datetime]:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        resp = (
            self.client.table("attempts")
            .select("question_id, created_at")
            .eq("user_id", user_id)
            .gte("created_at", cutoff)
            .order("created_at", desc=True)
            .execute()
        )
        latest: dict[str, datetime] = {}
        for row in resp.data or []:
            qid = row["question_id"]
            ts = _parse_dt(row["created_at"])
            prev = latest.get(qid)
            if prev is None or ts > prev:
                latest[qid] = ts
        return latest

    def _get_retake_mock_attempt_ids(self, user_id: str) -> set[str]:
        return {ma.id for ma in self.list_mock_attempts(user_id) if ma.is_retake}

    def get_recent_band13_outcomes(
        self, user_id: str, limit: int = 15
    ) -> dict[str, list[bool]]:
        if limit <= 0:
            return {"rw": [], "math": []}

        outcomes: dict[str, list[bool]] = {"rw": [], "math": []}
        retake_ids = self._get_retake_mock_attempt_ids(user_id)
        page_size = max(limit * 4, 60)

        for sec in ("rw", "math"):
            offset = 0
            seen_ids: set[str] = set()
            prev_page_ids: list[str] | None = None

            while len(outcomes[sec]) < limit:
                query = (
                    self.client.table("attempts")
                    .select("id, is_correct, mock_attempt_id, created_at, questions!inner(section, band)")
                    .eq("user_id", user_id)
                    .eq("questions.section", sec)
                    .lte("questions.band", 3)
                    .order("created_at", desc=True)
                    .order("id", desc=True)
                )
                if offset == 0:
                    query = query.limit(page_size)
                else:
                    query = query.range(offset, offset + page_size - 1)

                rows = query.execute().data or []
                if not rows:
                    break

                page_ids = [r["id"] for r in rows if r.get("id") is not None]
                if page_ids and prev_page_ids is not None and page_ids == prev_page_ids:
                    break
                if page_ids:
                    prev_page_ids = page_ids

                for row in rows:
                    row_id = row.get("id")
                    if row_id is not None:
                        if row_id in seen_ids:
                            continue
                        seen_ids.add(row_id)

                    q_info = row.get("questions") or {}
                    if q_info.get("section") != sec:
                        continue
                    band = q_info.get("band")
                    if band is None or band > 3:
                        continue
                    if retake_ids and row.get("mock_attempt_id") in retake_ids:
                        continue
                    outcomes[sec].append(bool(row["is_correct"]))
                    if len(outcomes[sec]) >= limit:
                        break

                if len(rows) < page_size:
                    break
                offset += page_size

        return outcomes

    def get_attempt_counts(self, user_id: str) -> tuple[int, int]:
        retake_ids = self._get_retake_mock_attempt_ids(user_id)
        counts: dict[str, int] = {"rw": 0, "math": 0}

        for sec in ("rw", "math"):
            resp = (
                self.client.table("attempts")
                .select("id, mock_attempt_id, questions!inner(section)", count="exact")
                .eq("user_id", user_id)
                .eq("questions.section", sec)
                .execute()
            )
            raw_count = getattr(resp, "count", None)
            if type(raw_count) is int:
                sec_count = raw_count
                if retake_ids:
                    retake_resp = (
                        self.client.table("attempts")
                        .select("id, questions!inner(section)", count="exact")
                        .eq("user_id", user_id)
                        .eq("questions.section", sec)
                        .in_("mock_attempt_id", list(retake_ids))
                        .execute()
                    )
                    retake_raw = getattr(retake_resp, "count", None)
                    if type(retake_raw) is int:
                        sec_count = max(0, sec_count - retake_raw)
                    else:
                        sec_count = max(0, sec_count - len(retake_resp.data or []))
            else:
                sec_count = sum(
                    1
                    for row in (resp.data or [])
                    if (row.get("questions") or {}).get("section") == sec
                    and row.get("mock_attempt_id") not in retake_ids
                )
            counts[sec] = sec_count

        return counts["rw"], counts["math"]

    def count_drill_attempts(
        self, user_id: str, since: datetime | None = None
    ) -> int:
        query = (
            self.client.table("attempts")
            .select("id", count="exact", head=True)
            .eq("user_id", user_id)
            .eq("mode", "drill")
        )
        if since is not None:
            query = query.gt("created_at", _ensure_utc(since).isoformat())
        resp = query.execute()
        raw_count = getattr(resp, "count", None)
        if type(raw_count) is int:
            return raw_count
        return len(resp.data or [])

    def get_performance_diagnostics(self, user_id: str) -> dict[str, Any]:
        retake_ids = self._get_retake_mock_attempt_ids(user_id)
        subskill_counts: dict[str, list[int]] = {}
        domain_counts: dict[str, list[int]] = {}
        trap_counter: Counter[str] = Counter()

        page_size = 1000
        offset = 0
        seen_ids: set[str] = set()
        prev_page_ids: list[str] | None = None

        while True:
            query = (
                self.client.table("attempts")
                .select(
                    "id, question_id, mock_attempt_id, selected_answer, is_correct, created_at, "
                    "questions!inner(section, domain, sub_skill, choices_json)"
                )
                .eq("user_id", user_id)
                .order("created_at", desc=True)
                .order("id", desc=True)
            )
            if offset == 0:
                query = query.limit(page_size)
            else:
                query = query.range(offset, offset + page_size - 1)

            rows = query.execute().data or []
            if not rows:
                break

            page_ids = [r["id"] for r in rows if r.get("id") is not None]
            if page_ids and prev_page_ids is not None and page_ids == prev_page_ids:
                break
            if page_ids:
                prev_page_ids = page_ids

            for row in rows:
                row_id = row.get("id")
                if row_id is not None:
                    if row_id in seen_ids:
                        continue
                    seen_ids.add(row_id)

                if retake_ids and row.get("mock_attempt_id") in retake_ids:
                    continue

                q_info = row.get("questions")
                if not isinstance(q_info, dict):
                    continue

                sub_skill = q_info.get("sub_skill")
                domain = q_info.get("domain") or (
                    SUBSKILLS[sub_skill].domain if sub_skill in SUBSKILLS else None
                )
                is_correct = bool(row.get("is_correct"))

                if isinstance(sub_skill, str) and sub_skill:
                    bucket = subskill_counts.setdefault(sub_skill, [0, 0])
                    bucket[1] += 1
                    if is_correct:
                        bucket[0] += 1

                if isinstance(domain, str) and domain:
                    dbucket = domain_counts.setdefault(domain, [0, 0])
                    dbucket[1] += 1
                    if is_correct:
                        dbucket[0] += 1

                if q_info.get("section") == "rw" and not is_correct:
                    selected = row.get("selected_answer")
                    choices = q_info.get("choices_json") or q_info.get("choices") or []
                    for choice in choices:
                        if isinstance(choice, dict) and choice.get("key") == selected:
                            trap = choice.get("trap_type")
                            if isinstance(trap, str) and trap.strip():
                                trap_counter[trap.strip()] += 1
                            break

            if len(rows) < page_size:
                break
            offset += page_size

        ordered_traps = dict(
            sorted(trap_counter.items(), key=lambda kv: (-kv[1], kv[0]))
        )
        return {
            "subskill_accuracy": {k: (v[0], v[1]) for k, v in subskill_counts.items()},
            "domain_accuracy": {k: (v[0], v[1]) for k, v in domain_counts.items()},
            "rw_trap_counts": ordered_traps,
        }

    # ------------------------------------------------------------------
    # Drills, Diagnostic, Flags, and Snapshots
    # ------------------------------------------------------------------

    def _insert_score_snapshot_if_unlocked(
        self,
        user_id: str,
        source: str,
        skills: dict[str, SkillState],
        now_dt: datetime,
    ) -> ScoreEstimate:
        recent_b13 = self.get_recent_band13_outcomes(user_id)
        rw_count, math_count = self.get_attempt_counts(user_id)
        estimate = estimate_scores(skills, recent_b13, rw_count, math_count)
        if estimate.unlocked:
            (
                self.client.table("score_snapshots")
                .insert(
                    {
                        "id": str(uuid.uuid4()),
                        "user_id": user_id,
                        "source": source,
                        "rw_score": estimate.rw_score,
                        "math_score": estimate.math_score,
                        "total_score": estimate.total_score,
                        "uncertainty": estimate.total_uncertainty,
                        "created_at": now_dt.isoformat(),
                    }
                )
                .execute()
            )
        return estimate

    def _update_review_row(self, user_id: str, item: ReviewItem) -> None:
        (
            self.client.table("review_queue")
            .update(
                {
                    "interval_days": item.interval_days,
                    "due_at": _ensure_utc(item.due_at).isoformat(),
                    "repetitions": item.repetitions,
                    "status": item.status,
                }
            )
            .eq("id", item.id)
            .eq("user_id", user_id)
            .execute()
        )

    def _sync_review_item(
        self,
        user_id: str,
        question: Question,
        is_correct: bool,
        now_dt: datetime,
        review_item_id: str | None = None,
    ) -> None:
        existing_review: ReviewItem | None = None
        if review_item_id:
            by_id_resp = (
                self.client.table("review_queue")
                .select("*")
                .eq("user_id", user_id)
                .eq("id", review_item_id)
                .limit(1)
                .execute()
            )
            by_id_rows = by_id_resp.data or []
            if by_id_rows:
                existing_review = ReviewItem.model_validate(by_id_rows[0])

        if existing_review is None:
            rq_resp = (
                self.client.table("review_queue")
                .select("*")
                .eq("user_id", user_id)
                .eq("question_id", question.id)
                .limit(1)
                .execute()
            )
            rq_rows = rq_resp.data or []
            existing_review = ReviewItem.model_validate(rq_rows[0]) if rq_rows else None

        updated_review = update_review_item(
            existing_review, user_id, question, is_correct, now_dt
        )
        if updated_review is None:
            return

        if existing_review is not None and review_item_id and existing_review.id == review_item_id:
            self._update_review_row(user_id, updated_review)
            if not is_correct and updated_review.question_id != question.id:
                # Reset any pre-existing queue row for the newly missed isomorphic item without adding duplicate due entries.
                iso_resp = (
                    self.client.table("review_queue")
                    .select("*")
                    .eq("user_id", user_id)
                    .eq("question_id", question.id)
                    .limit(1)
                    .execute()
                )
                iso_rows = iso_resp.data or []
                if iso_rows:
                    iso_existing = ReviewItem.model_validate(iso_rows[0])
                    iso_reset = update_review_item(
                        iso_existing, user_id, question, is_correct=False, now=now_dt
                    )
                    if iso_reset is not None:
                        self._update_review_row(user_id, iso_reset)
            return

        (
            self.client.table("review_queue")
            .upsert(
                _review_item_row(updated_review),
                on_conflict="user_id,question_id",
            )
            .execute()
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

        now_dt = _ensure_utc(now)
        clamped_elapsed = clamp_elapsed_seconds(elapsed_seconds)
        attempt_id = str(uuid.uuid4())

        ins_resp = (
            self.client.table("attempts")
            .insert(
                {
                    "id": attempt_id,
                    "user_id": user_id,
                    "question_id": question.id,
                    "mode": "drill",
                    "mock_attempt_id": None,
                    "selected_answer": selected_answer,
                    "is_correct": bool(is_correct),
                    "elapsed_seconds": clamped_elapsed,
                    "created_at": now_dt.isoformat(),
                }
            )
            .execute()
        )
        if ins_resp and ins_resp.data:
            attempt_id = ins_resp.data[0].get("id", attempt_id)

        skill_resp = (
            self.client.table("user_skill_state")
            .select("*")
            .eq("user_id", user_id)
            .eq("sub_skill", question.sub_skill)
            .limit(1)
            .execute()
        )
        skill_rows = skill_resp.data or []
        current_state = (
            SkillState.model_validate(skill_rows[0])
            if skill_rows
            else SkillState(
                user_id=user_id,
                sub_skill=question.sub_skill,
                updated_at=now_dt,
            )
        )
        updated_state = update_skill_state(
            current_state,
            band=question.band,
            is_correct=is_correct,
            elapsed_seconds=clamped_elapsed,
            target_seconds=question.target_seconds,
            now=now_dt,
        )
        (
            self.client.table("user_skill_state")
            .upsert(_skill_state_row(updated_state), on_conflict="user_id,sub_skill")
            .execute()
        )

        self._sync_review_item(
            user_id, question, is_correct, now_dt, review_item_id=review_item_id
        )

        drill_count = self.count_drill_attempts(user_id)
        if drill_count > 0 and drill_count % 10 == 0:
            skills = self.get_skill_states(user_id)
            skills[updated_state.sub_skill] = updated_state
            self._insert_score_snapshot_if_unlocked(
                user_id, "drill_milestone", skills, now_dt
            )

        return attempt_id, updated_state

    def update_attempt_error_reason(
        self, attempt_id: str, user_id: str, reason: str
    ) -> None:
        (
            self.client.table("attempts")
            .update({"error_reason": reason})
            .eq("id", attempt_id)
            .eq("user_id", user_id)
            .execute()
        )

    def flag_question(self, user_id: str, question_id: str, reason: str) -> None:
        (
            self.client.table("question_flags")
            .upsert(
                {
                    "user_id": user_id,
                    "question_id": question_id,
                    "reason": reason.strip(),
                },
                on_conflict="user_id,question_id",
            )
            .execute()
        )

    def save_diagnostic_completion(
        self,
        user_id: str,
        rw_results: list[tuple[Question, str, bool, int]],
        math_results: list[tuple[Question, str, bool, int]],
        now: datetime | None = None,
    ) -> ScoreEstimate:
        now_dt = _ensure_utc(now)
        all_results = [*rw_results, *math_results]
        if all_results:
            attempt_rows = [
                {
                    "id": str(uuid.uuid4()),
                    "user_id": user_id,
                    "question_id": q.id,
                    "mode": "diagnostic",
                    "mock_attempt_id": None,
                    "selected_answer": selected,
                    "is_correct": bool(is_correct),
                    "elapsed_seconds": clamp_elapsed_seconds(elapsed),
                    "created_at": now_dt.isoformat(),
                }
                for q, selected, is_correct, elapsed in all_results
            ]
            self.client.table("attempts").insert(attempt_rows).execute()

        existing_skills = self.get_skill_states(user_id)
        states_to_upsert: list[SkillState] = []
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

            for st in seeded:
                prior = existing_skills.get(st.sub_skill)
                if prior is not None and prior.attempts_count > 0:
                    diag_items = results_by_sub.get(st.sub_skill)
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
                        states_to_upsert.append(cur)
                else:
                    states_to_upsert.append(st)

        if states_to_upsert:
            (
                self.client.table("user_skill_state")
                .upsert(
                    [_skill_state_row(st) for st in states_to_upsert],
                    on_conflict="user_id,sub_skill",
                )
                .execute()
            )

        for q, _, is_correct, _ in all_results:
            if not is_correct:
                self._sync_review_item(user_id, q, is_correct=False, now_dt=now_dt)

        self.mark_diagnostic_completed(user_id)

        skills = self.get_skill_states(user_id)
        for st in states_to_upsert:
            skills[st.sub_skill] = st
        return self._insert_score_snapshot_if_unlocked(
            user_id, "diagnostic", skills, now_dt
        )

    # ------------------------------------------------------------------
    # Timed Mock Exams
    # ------------------------------------------------------------------

    def list_mock_exams(self) -> list[MockExam]:
        resp = (
            self.client.table("mock_exams")
            .select("*")
            .eq("is_published", True)
            .order("sort_order")
            .execute()
        )
        return [
            MockExam.model_validate(row)
            for row in (resp.data or [])
            if row.get("is_published", True)
        ]

    def get_mock_module_questions(
        self, mock_exam_id: str, section: str, module_key: str
    ) -> list[Question]:
        resp = (
            self.client.table("mock_exam_items")
            .select("position, question_id, questions(*)")
            .eq("mock_exam_id", mock_exam_id)
            .eq("section", section)
            .eq("module_key", module_key)
            .order("position")
            .execute()
        )
        rows = sorted(resp.data or [], key=lambda r: r.get("position", 0))
        missing_ids = [
            r["question_id"] for r in rows if not isinstance(r.get("questions"), dict)
        ]
        fallback_map: dict[str, dict[str, Any]] = {}
        if missing_ids:
            q_resp = (
                self.client.table("questions")
                .select("*")
                .in_("id", missing_ids)
                .execute()
            )
            fallback_map = {q["id"]: q for q in (q_resp.data or [])}

        questions: list[Question] = []
        for row in rows:
            q_data = row.get("questions")
            if not isinstance(q_data, dict):
                q_data = fallback_map.get(row["question_id"])
            if q_data is not None:
                questions.append(_row_to_question(q_data))
        return questions

    def start_or_resume_mock(
        self,
        user_id: str,
        mock_exam_id: str,
        allow_retake: bool = False,
        now: datetime | None = None,
    ) -> MockAttempt:
        now_dt = _ensure_utc(now)
        resp = (
            self.client.table("mock_attempts")
            .select("*")
            .eq("user_id", user_id)
            .eq("mock_exam_id", mock_exam_id)
            .order("started_at", desc=True)
            .execute()
        )
        attempts = [MockAttempt.model_validate(r) for r in (resp.data or [])]

        for existing in attempts:
            if existing.status == "in_progress":
                return existing

        has_completed = any(a.status == "completed" for a in attempts)
        if has_completed and not allow_retake:
            raise ValueError(
                "Mock exam already completed; explicit retake confirmation is required."
            )

        new_row = {
            "id": str(uuid.uuid4()),
            "user_id": user_id,
            "mock_exam_id": mock_exam_id,
            "is_retake": has_completed,
            "status": "in_progress",
            "current_stage": "rw_m1",
            "stage_started_at": now_dt.isoformat(),
            "draft_answers_json": {},
            "rw_route": None,
            "math_route": None,
            "rw_score": None,
            "math_score": None,
            "total_score": None,
            "started_at": now_dt.isoformat(),
            "completed_at": None,
        }
        ins = self.client.table("mock_attempts").insert(new_row).execute()
        if ins and ins.data:
            return MockAttempt.model_validate(ins.data[0])
        return MockAttempt.model_validate(new_row)

    def save_mock_draft(
        self, mock_attempt_id: str, draft_answers: dict[str, dict]
    ) -> None:
        (
            self.client.table("mock_attempts")
            .update({"draft_answers_json": draft_answers})
            .eq("id", mock_attempt_id)
            .execute()
        )

    def advance_mock_stage(
        self,
        mock_attempt_id: str,
        next_stage: str,
        now: datetime | None = None,
        rw_route: str | None = None,
        math_route: str | None = None,
    ) -> MockAttempt:
        if next_stage not in _VALID_STAGES:
            raise ValueError(f"Invalid mock stage: {next_stage!r}")

        now_dt = _ensure_utc(now)
        payload: dict[str, Any] = {
            "current_stage": next_stage,
            "stage_started_at": now_dt.isoformat(),
        }
        if rw_route is not None:
            payload["rw_route"] = rw_route
        if math_route is not None:
            payload["math_route"] = math_route

        resp = (
            self.client.table("mock_attempts")
            .update(payload)
            .eq("id", mock_attempt_id)
            .execute()
        )
        if resp and resp.data:
            return MockAttempt.model_validate(resp.data[0])

        fetch = (
            self.client.table("mock_attempts")
            .select("*")
            .eq("id", mock_attempt_id)
            .limit(1)
            .execute()
        )
        return MockAttempt.model_validate(fetch.data[0])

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

        now_dt = _ensure_utc(now)
        result = finalize_mock(
            attempt,
            [(q, ok) for q, _, ok, _ in rw_m1],
            [(q, ok) for q, _, ok, _ in rw_m2],
            [(q, ok) for q, _, ok, _ in math_m1],
            [(q, ok) for q, _, ok, _ in math_m2],
        )

        if attempt.status != "in_progress":
            return replace(result, apply_rating_updates=False)

        # Claim the in_progress -> completed transition atomically before inserting attempts/ratings.
        update_resp = (
            self.client.table("mock_attempts")
            .update(
                {
                    "status": "completed",
                    "current_stage": "done",
                    "rw_route": result.rw_route,
                    "math_route": result.math_route,
                    "rw_score": result.rw_score,
                    "math_score": result.math_score,
                    "total_score": result.total_score,
                    "completed_at": now_dt.isoformat(),
                }
            )
            .eq("id", attempt.id)
            .eq("user_id", attempt.user_id)
            .eq("status", "in_progress")
            .execute()
        )
        updated_rows = update_resp.data if update_resp is not None else None
        if not updated_rows:
            return replace(result, apply_rating_updates=False)

        all_items = [*rw_m1, *rw_m2, *math_m1, *math_m2]
        if all_items:
            attempt_rows = [
                {
                    "id": str(uuid.uuid4()),
                    "user_id": attempt.user_id,
                    "question_id": q.id,
                    "mode": "mock",
                    "mock_attempt_id": attempt.id,
                    "selected_answer": selected,
                    "is_correct": bool(is_correct),
                    "elapsed_seconds": clamp_elapsed_seconds(elapsed),
                    "created_at": now_dt.isoformat(),
                }
                for q, selected, is_correct, elapsed in all_items
            ]
            self.client.table("attempts").insert(attempt_rows).execute()

        # Retake isolation: retaken mocks never mutate user_skill_state or score_snapshots.
        if result.apply_rating_updates:
            skills = self.get_skill_states(attempt.user_id)
            touched: set[str] = set()
            for q, _, is_correct, elapsed in all_items:
                cur = skills.get(q.sub_skill) or SkillState(
                    user_id=attempt.user_id,
                    sub_skill=q.sub_skill,
                    updated_at=now_dt,
                )
                skills[q.sub_skill] = update_skill_state(
                    cur,
                    band=q.band,
                    is_correct=is_correct,
                    elapsed_seconds=elapsed,
                    target_seconds=q.target_seconds,
                    now=now_dt,
                    k_multiplier=1.5,
                )
                touched.add(q.sub_skill)

            if touched:
                (
                    self.client.table("user_skill_state")
                    .upsert(
                        [_skill_state_row(skills[sub]) for sub in sorted(touched)],
                        on_conflict="user_id,sub_skill",
                    )
                    .execute()
                )

            recent_b13 = self.get_recent_band13_outcomes(attempt.user_id)
            rw_count, math_count = self.get_attempt_counts(attempt.user_id)
            est = estimate_scores(skills, recent_b13, rw_count, math_count)
            uncertainty = (
                est.total_uncertainty
                if est.unlocked and est.total_uncertainty is not None
                else 30
            )
            (
                self.client.table("score_snapshots")
                .insert(
                    {
                        "id": str(uuid.uuid4()),
                        "user_id": attempt.user_id,
                        "source": "mock",
                        "rw_score": result.rw_score,
                        "math_score": result.math_score,
                        "total_score": result.total_score,
                        "uncertainty": uncertainty,
                        "created_at": now_dt.isoformat(),
                    }
                )
                .execute()
            )

        return result

    def list_mock_attempts(self, user_id: str) -> list[MockAttempt]:
        resp = (
            self.client.table("mock_attempts")
            .select("*")
            .eq("user_id", user_id)
            .order("started_at", desc=True)
            .execute()
        )
        return [MockAttempt.model_validate(row) for row in (resp.data or [])]

    # ------------------------------------------------------------------
    # Score Snapshots, Bluebook Logs, Export, and Account Deletion
    # ------------------------------------------------------------------

    def list_score_snapshots(self, user_id: str) -> list[dict[str, Any]]:
        resp = (
            self.client.table("score_snapshots")
            .select("*")
            .eq("user_id", user_id)
            .order("created_at")
            .execute()
        )
        return [dict(row) for row in (resp.data or [])]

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
        taken_dt = _ensure_utc(taken_at)
        log = BluebookLog(
            id=str(uuid.uuid4()),
            user_id=user_id,
            test_name=test_name.strip(),
            rw_score=rw_score,
            math_score=math_score,
            weak_domains=list(weak_domains),
            notes=notes,
            taken_at=taken_dt,
        )
        row = {
            "id": log.id,
            "user_id": log.user_id,
            "test_name": log.test_name,
            "rw_score": log.rw_score,
            "math_score": log.math_score,
            "weak_domains": log.weak_domains,
            "notes": log.notes,
            "taken_at": taken_dt.isoformat(),
        }
        ins = self.client.table("bluebook_logs").insert(row).execute()
        if ins and ins.data:
            return BluebookLog.model_validate(ins.data[0])
        return log

    def list_bluebook_logs(self, user_id: str) -> list[BluebookLog]:
        resp = (
            self.client.table("bluebook_logs")
            .select("*")
            .eq("user_id", user_id)
            .order("taken_at", desc=True)
            .execute()
        )
        return [BluebookLog.model_validate(row) for row in (resp.data or [])]

    def export_user_data(self, user_id: str) -> dict[str, Any]:
        attempts_resp = (
            self.client.table("attempts")
            .select("*")
            .eq("user_id", user_id)
            .order("created_at")
            .execute()
        )
        flags_resp = (
            self.client.table("question_flags")
            .select("*")
            .eq("user_id", user_id)
            .order("created_at")
            .execute()
        )
        raw_export = {
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "profile": self.get_profile(user_id),
            "skill_states": [
                st.model_dump(mode="json")
                for st in self.get_skill_states(user_id).values()
            ],
            "review_queue": [
                item.model_dump(mode="json")
                for item in self.get_review_queue(user_id)
            ],
            "attempts": [dict(r) for r in (attempts_resp.data or [])],
            "mock_attempts": [
                ma.model_dump(mode="json")
                for ma in self.list_mock_attempts(user_id)
            ],
            "score_snapshots": self.list_score_snapshots(user_id),
            "bluebook_logs": [
                log.model_dump(mode="json")
                for log in self.list_bluebook_logs(user_id)
            ],
            "question_flags": [dict(r) for r in (flags_resp.data or [])],
        }
        return _strip_secrets(raw_export)

    def delete_user_account(self, access_token: str) -> None:
        if not access_token or not access_token.strip():
            raise ValueError("Missing access token for account deletion.")
        result = self.client.functions.invoke(
            "delete-account",
            invoke_options={
                "headers": {"Authorization": f"Bearer {access_token.strip()}"},
                "body": {},
                "responseType": "json",
            },
        )
        parsed: Any = result
        if isinstance(result, (bytes, bytearray)):
            try:
                parsed = json.loads(bytes(result).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise RuntimeError("Account deletion did not complete.") from exc
        elif isinstance(result, str):
            try:
                parsed = json.loads(result)
            except json.JSONDecodeError as exc:
                raise RuntimeError("Account deletion did not complete.") from exc

        if not (isinstance(parsed, dict) and parsed.get("deleted") is True):
            raise RuntimeError("Account deletion did not complete.")
