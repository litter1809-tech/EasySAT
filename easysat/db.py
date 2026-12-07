"""Supabase auth and Postgres persistence repository for EasySAT."""

from __future__ import annotations

from collections import Counter
import concurrent.futures
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import logging
from typing import Any
import uuid

from supabase import Client, ClientOptions, create_client

_LOG = logging.getLogger(__name__)

from easysat.models import (
    BluebookLog,
    MicroLesson,
    Question,
    ReviewItem,
    ScoreEstimate,
    SkillState,
    ensure_utc,
    parse_utc,
)
from easysat.rating import (
    clamp_elapsed_seconds,
    estimate_scores,
    seed_section_skills_from_diagnostic,
    update_skill_state,
)
from easysat.selector import update_review_item
from easysat.taxonomy import SUBSKILLS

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
        "updated_at": ensure_utc(state.updated_at).isoformat(),
    }


def _review_item_row(item: ReviewItem) -> dict[str, Any]:
    return {
        "id": item.id,
        "user_id": item.user_id,
        "question_id": item.question_id,
        "sub_skill": item.sub_skill,
        "band": item.band,
        "interval_days": item.interval_days,
        "due_at": ensure_utc(item.due_at).isoformat(),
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
        try:
            (
                self.client.table("profiles")
                .update({"diagnostic_completed": True, "diagnostic_state_json": None})
                .eq("user_id", user_id)
                .execute()
            )
        except Exception as exc:
            if "PGRST204" not in str(exc):
                raise
            (
                self.client.table("profiles")
                .update({"diagnostic_completed": True})
                .eq("user_id", user_id)
                .execute()
            )

    def save_diagnostic_progress(
        self, user_id: str, state_json: dict[str, Any] | None
    ) -> None:
        try:
            (
                self.client.table("profiles")
                .update({"diagnostic_state_json": state_json})
                .eq("user_id", user_id)
                .eq("diagnostic_completed", False)
                .execute()
            )
        except Exception as exc:
            if "PGRST204" not in str(exc):
                raise

    def save_sprint_bests(self, user_id: str, sprint_bests: dict[str, Any]) -> None:
        """Persist 5-Minute Blitz personal bests on profile if column exists."""
        try:
            (
                self.client.table("profiles")
                .update({"sprint_bests_json": sprint_bests})
                .eq("user_id", user_id)
                .execute()
            )
        except Exception as exc:
            if "PGRST204" not in str(exc):
                raise

    def save_study_prefs(self, user_id: str, study_prefs: dict[str, Any]) -> None:
        """Persist study preferences (test date, daily goal) on profile if column exists."""
        try:
            (
                self.client.table("profiles")
                .update({"study_prefs_json": study_prefs})
                .eq("user_id", user_id)
                .execute()
            )
        except Exception as exc:
            if "PGRST204" not in str(exc) and "study_prefs_json" not in str(exc):
                raise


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
                questions.append(_row_to_question(row))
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

    def get_review_queue(
        self, user_id: str, due_only: bool = False
    ) -> list[ReviewItem]:
        page_size = 1000
        offset = 0
        items: list[ReviewItem] = []
        while True:
            query = (
                self.client.table("review_queue")
                .select("*")
                .eq("user_id", user_id)
            )
            if due_only:
                query = query.eq("status", "due")
            resp = query.order("due_at").range(offset, offset + page_size - 1).execute()
            rows = resp.data or []
            items.extend(ReviewItem.model_validate(row) for row in rows)
            if len(rows) < page_size:
                break
            offset += page_size
        return items

    def get_recent_attempt_timestamps(
        self, user_id: str, days: int = 14
    ) -> dict[str, datetime]:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        latest: dict[str, datetime] = {}
        page_size = 1000
        offset = 0
        while True:
            resp = (
                self.client.table("attempts")
                .select("question_id, created_at")
                .eq("user_id", user_id)
                .gte("created_at", cutoff)
                .order("created_at", desc=True)
                .range(offset, offset + page_size - 1)
                .execute()
            )
            rows = resp.data or []
            for row in rows:
                qid = row["question_id"]
                ts = parse_utc(row["created_at"])
                prev = latest.get(qid)
                if prev is None or ts > prev:
                    latest[qid] = ts
            if len(rows) < page_size:
                break
            offset += page_size
        return latest

    def get_missed_question_ids(self, user_id: str) -> list[str]:
        """Return unresolved missed question IDs ordered oldest-missed first."""
        if hasattr(self.client, "rpc"):
            try:
                rpc_resp = self.client.rpc("get_missed_question_ids", {}).execute()
                data = getattr(rpc_resp, "data", None)
                if isinstance(data, list):
                    return [str(r["question_id"]) for r in data if isinstance(r, dict) and r.get("question_id")]
            except Exception as exc:
                msg = str(exc)
                if "PGRST202" not in msg and "get_missed_question_ids" not in msg:
                    _LOG.warning("get_missed_question_ids RPC fallback: %s", exc)

        latest_by_qid: dict[str, tuple[bool, datetime]] = {}
        page_size = 1000
        offset = 0
        while True:
            resp = (
                self.client.table("attempts")
                .select("question_id, is_correct, created_at")
                .eq("user_id", user_id)
                .order("created_at")
                .range(offset, offset + page_size - 1)
                .execute()
            )
            rows = resp.data or []
            for row in rows:
                qid = str(row["question_id"])
                ts = parse_utc(row["created_at"])
                prev = latest_by_qid.get(qid)
                if prev is None or ts >= prev[1]:
                    latest_by_qid[qid] = (bool(row["is_correct"]), ts)
            if len(rows) < page_size:
                break
            offset += page_size

        unresolved = [
            (qid, ts)
            for qid, (is_correct, ts) in latest_by_qid.items()
            if not is_correct
        ]
        unresolved.sort(key=lambda item: (item[1], item[0]))
        return [qid for qid, _ in unresolved]

    def get_recent_band13_outcomes(
        self,
        user_id: str,
        limit: int = 15,
    ) -> dict[str, list[bool]]:
        if limit <= 0:
            return {"rw": [], "math": []}

        outcomes: dict[str, list[bool]] = {"rw": [], "math": []}
        for sec in ("rw", "math"):
            rows = (
                self.client.table("attempts")
                .select("id, is_correct, created_at, questions!inner(section, band)")
                .eq("user_id", user_id)
                .eq("questions.section", sec)
                .lte("questions.band", 3)
                .order("created_at", desc=True)
                .order("id", desc=True)
                .limit(limit)
                .execute()
                .data
                or []
            )
            for row in rows:
                q_info = row.get("questions") or {}
                if q_info.get("section") != sec:
                    continue
                band = q_info.get("band")
                if band is None or band > 3:
                    continue
                outcomes[sec].append(bool(row["is_correct"]))
                if len(outcomes[sec]) >= limit:
                    break

        return outcomes

    def get_attempt_counts(self, user_id: str) -> tuple[int, int]:
        counts: dict[str, int] = {"rw": 0, "math": 0}
        for sec in ("rw", "math"):
            resp = (
                self.client.table("attempts")
                .select("id, questions!inner(section)", count="exact", head=True)
                .eq("user_id", user_id)
                .eq("questions.section", sec)
                .execute()
            )
            raw_count = getattr(resp, "count", None)
            if type(raw_count) is int:
                counts[sec] = raw_count
            else:
                counts[sec] = sum(
                    1
                    for row in (resp.data or [])
                    if (row.get("questions") or {}).get("section") == sec
                )
        return counts["rw"], counts["math"]

    def count_drill_attempts(self, user_id: str) -> int:
        resp = (
            self.client.table("attempts")
            .select("id", count="exact", head=True)
            .eq("user_id", user_id)
            .eq("mode", "drill")
            .execute()
        )
        raw_count = getattr(resp, "count", None)
        if type(raw_count) is int:
            return raw_count
        return len(resp.data or [])

    def count_attempts_today(self, user_id: str) -> int:
        """Count attempts submitted today (UTC) across all modes."""
        today_start = datetime.now(timezone.utc).replace(
            hour=0, minute=0, second=0, microsecond=0
        ).isoformat()
        resp = (
            self.client.table("attempts")
            .select("id", count="exact", head=True)
            .eq("user_id", user_id)
            .gte("created_at", today_start)
            .execute()
        )
        raw_count = getattr(resp, "count", None)
        if type(raw_count) is int:
            return raw_count
        return len(resp.data or [])

    def get_performance_diagnostics(self, user_id: str) -> dict[str, Any]:
        if hasattr(self.client, "rpc"):
            try:
                rpc_resp = self.client.rpc("get_performance_diagnostics", {}).execute()
                data = getattr(rpc_resp, "data", None)
                if isinstance(data, dict) and "subskill_accuracy" in data:
                    raw_traps = data.get("rw_trap_counts") or {}
                    ordered_traps = dict(
                        sorted(
                            ((str(k), int(v)) for k, v in raw_traps.items()),
                            key=lambda kv: (-kv[1], kv[0]),
                        )
                    )
                    result: dict[str, Any] = {
                        "subskill_accuracy": {
                            str(k): (int(v[0]), int(v[1]))
                            for k, v in (data.get("subskill_accuracy") or {}).items()
                        },
                        "domain_accuracy": {
                            str(k): (int(v[0]), int(v[1]))
                            for k, v in (data.get("domain_accuracy") or {}).items()
                        },
                        "rw_trap_counts": ordered_traps,
                    }
                    if "rw_count" in data and "math_count" in data:
                        result["rw_count"] = int(data["rw_count"] or 0)
                        result["math_count"] = int(data["math_count"] or 0)
                    if "today_count" in data:
                        result["today_count"] = int(data["today_count"] or 0)
                    return result
            except Exception as exc:
                _LOG.warning("get_performance_diagnostics RPC fallback: %s", exc)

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
                    "id, question_id, selected_answer, is_correct, created_at, "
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


    def _insert_score_snapshot_if_unlocked(
        self,
        user_id: str,
        source: str,
        skills: dict[str, SkillState],
        now_dt: datetime,
        recent_b13: dict[str, list[bool]] | None = None,
        attempt_counts: tuple[int, int] | None = None,
    ) -> ScoreEstimate:
        if recent_b13 is None:
            recent_b13 = self.get_recent_band13_outcomes(user_id)
        if attempt_counts is None:
            rw_count, math_count = self.get_attempt_counts(user_id)
        else:
            rw_count, math_count = attempt_counts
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
                    "due_at": ensure_utc(item.due_at).isoformat(),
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
        current_state: SkillState | None = None,
        drill_count_after: int | None = None,
        skills: dict[str, SkillState] | None = None,
        recent_b13: dict[str, list[bool]] | None = None,
        attempt_counts: tuple[int, int] | None = None,
        skip_review_sync: bool = False,
    ) -> tuple[str, SkillState]:
        if question.pool != "drill":
            raise ValueError("Drill attempts can only record pool='drill' questions.")

        now_dt = ensure_utc(now)
        clamped_elapsed = clamp_elapsed_seconds(elapsed_seconds)
        attempt_id = str(uuid.uuid4())

        attempt_row = {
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

        if current_state is not None:
            updated_state = update_skill_state(
                current_state,
                band=question.band,
                is_correct=is_correct,
                elapsed_seconds=clamped_elapsed,
                target_seconds=question.target_seconds,
                now=now_dt,
            )

            def _insert_attempt() -> Any:
                return self.client.table("attempts").insert(attempt_row).execute()

            def _upsert_skill() -> Any:
                return (
                    self.client.table("user_skill_state")
                    .upsert(_skill_state_row(updated_state), on_conflict="user_id,sub_skill")
                    .execute()
                )

            with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
                f_ins = pool.submit(_insert_attempt)
                f_skill = pool.submit(_upsert_skill)
                f_rev = (
                    pool.submit(
                        self._sync_review_item,
                        user_id,
                        question,
                        is_correct,
                        now_dt,
                        review_item_id=review_item_id,
                    )
                    if not skip_review_sync
                    else None
                )
            ins_resp = f_ins.result()
            f_skill.result()
            if f_rev is not None:
                f_rev.result()
            if ins_resp and ins_resp.data:
                attempt_id = ins_resp.data[0].get("id", attempt_id)
        else:
            ins_resp = self.client.table("attempts").insert(attempt_row).execute()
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
            fetched_state = (
                SkillState.model_validate(skill_rows[0])
                if skill_rows
                else SkillState(
                    user_id=user_id,
                    sub_skill=question.sub_skill,
                    updated_at=now_dt,
                )
            )
            updated_state = update_skill_state(
                fetched_state,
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

            if not skip_review_sync:
                self._sync_review_item(
                    user_id, question, is_correct, now_dt, review_item_id=review_item_id
                )

        drill_count = (
            drill_count_after
            if drill_count_after is not None
            else self.count_drill_attempts(user_id)
        )
        if drill_count > 0 and drill_count % 10 == 0:
            all_skills = dict(skills) if skills is not None else self.get_skill_states(user_id)
            all_skills[updated_state.sub_skill] = updated_state
            self._insert_score_snapshot_if_unlocked(
                user_id,
                "drill_milestone",
                all_skills,
                now_dt,
                recent_b13=recent_b13,
                attempt_counts=attempt_counts,
            )

        return attempt_id, updated_state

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

    def submit_suggestion(self, user_id: str | None, category: str, message: str) -> None:
        clean_cat = category.strip()
        clean_msg = message.strip()
        if not clean_cat:
            raise ValueError("Category is required.")
        if not clean_msg or len(clean_msg) > 600:
            raise ValueError("Suggestion must be between 1 and 600 characters.")
        payload = {
            "id": str(uuid.uuid4()),
            "user_id": user_id,
            "category": clean_cat,
            "message": clean_msg,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        table = self.client.table("suggestions")
        try:
            table.insert(payload, returning="minimal").execute()
        except TypeError:
            table.insert(payload).execute()

    def save_diagnostic_completion(
        self,
        user_id: str,
        rw_results: list[tuple[Question, str, bool, int]],
        math_results: list[tuple[Question, str, bool, int]],
        now: datetime | None = None,
    ) -> ScoreEstimate:
        now_dt = ensure_utc(now)
        all_results = [*rw_results, *math_results]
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

        skill_rows = [_skill_state_row(st) for st in states_to_upsert]

        existing_reviews = {
            item.question_id: item
            for item in self.get_review_queue(user_id)
        }
        review_rows: list[dict[str, Any]] = []
        for q, _, is_correct, _ in all_results:
            if is_correct:
                continue
            updated_review = update_review_item(
                existing_reviews.get(q.id), user_id, q, is_correct=False, now=now_dt
            )
            if updated_review is None:
                continue
            existing_reviews[q.id] = updated_review
            review_rows.append(
                {
                    "id": updated_review.id,
                    "user_id": user_id,
                    "question_id": updated_review.question_id,
                    "sub_skill": updated_review.sub_skill,
                    "band": updated_review.band,
                    "due_at": ensure_utc(updated_review.due_at).isoformat(),
                    "interval_days": updated_review.interval_days,
                    "repetitions": updated_review.repetitions,
                    "status": updated_review.status,
                }
            )

        skills = dict(existing_skills)
        for st in states_to_upsert:
            skills[st.sub_skill] = st

        recent_b13 = self.get_recent_band13_outcomes(user_id)
        for sec, sec_results in (("rw", rw_results), ("math", math_results)):
            new_b13 = [bool(ok) for q, _, ok, _ in reversed(sec_results) if q.band <= 3]
            if new_b13:
                recent_b13[sec] = (new_b13 + recent_b13.get(sec, []))[:15]
        rw_count, math_count = self.get_attempt_counts(user_id)
        rw_count += len(rw_results)
        math_count += len(math_results)
        estimate = estimate_scores(skills, recent_b13, rw_count, math_count)
        snapshot_row = (
            {
                "id": str(uuid.uuid4()),
                "user_id": user_id,
                "source": "diagnostic",
                "rw_score": estimate.rw_score,
                "math_score": estimate.math_score,
                "total_score": estimate.total_score,
                "uncertainty": estimate.total_uncertainty,
                "created_at": now_dt.isoformat(),
            }
            if estimate.unlocked
            else None
        )

        rpc_done = False
        if hasattr(self.client, "rpc"):
            try:
                (
                    self.client.rpc(
                        "complete_baseline_diagnostic",
                        {
                            "p_attempts": attempt_rows,
                            "p_skill_states": skill_rows,
                            "p_review_items": review_rows,
                            "p_snapshot": snapshot_row,
                        },
                    ).execute()
                )
                rpc_done = True
            except Exception as exc:
                msg = str(exc)
                if "PGRST202" not in msg and "complete_baseline_diagnostic" not in msg:
                    raise
                _LOG.warning("complete_baseline_diagnostic RPC unavailable, falling back: %s", exc)

        if not rpc_done:
            if attempt_rows:
                self.client.table("attempts").insert(attempt_rows).execute()
            if skill_rows:
                (
                    self.client.table("user_skill_state")
                    .upsert(skill_rows, on_conflict="user_id,sub_skill")
                    .execute()
                )
            if review_rows:
                (
                    self.client.table("review_queue")
                    .upsert(review_rows, on_conflict="user_id,question_id")
                    .execute()
                )
            self.mark_diagnostic_completed(user_id)
            if snapshot_row is not None:
                self.client.table("score_snapshots").insert(snapshot_row).execute()

        return estimate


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
        taken_dt = ensure_utc(taken_at)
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
        attempts: list[dict[str, Any]] = []
        page_size = 1000
        offset = 0
        while True:
            attempts_resp = (
                self.client.table("attempts")
                .select("*")
                .eq("user_id", user_id)
                .order("created_at")
                .order("id")
                .range(offset, offset + page_size - 1)
                .execute()
            )
            rows = attempts_resp.data or []
            attempts.extend(dict(r) for r in rows)
            if len(rows) < page_size:
                break
            offset += page_size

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
            "attempts": attempts,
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
