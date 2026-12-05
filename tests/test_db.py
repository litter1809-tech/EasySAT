from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import uuid

import pytest

from easysat.db import AuthResult, EasySATDB, create_supabase_client
from easysat.models import Choice, MockAttempt, Question, ReviewItem, SkillState
from easysat.rating import update_skill_state
from easysat.selector import select_next_drill
from easysat.taxonomy import SUBSKILLS, subskills_for_section

SQL_PATH = Path("supabase/migrations/0001_initial_schema.sql")
EDGE_FN_PATH = Path("supabase/functions/delete-account/index.ts")
NOW = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)


def _uuid(n: int) -> str:
    return f"00000000-0000-4000-8000-{n:012d}"


def _choices() -> list[Choice]:
    return [
        Choice(key="A", text="1"),
        Choice(key="B", text="2", trap_type="sign_error", why_wrong="Sign flipped."),
        Choice(key="C", text="3", trap_type="arithmetic", why_wrong="Arithmetic slip."),
        Choice(key="D", text="4", trap_type="out_of_scope", why_wrong="Out of scope."),
    ]


def _make_question_row(
    qid: str,
    *,
    pool: str = "drill",
    sub_skill: str = "linear_eq_one_var",
    band: int = 3,
    fmt: str = "mcq",
    status: str = "active",
) -> dict:
    spec = SUBSKILLS[sub_skill]
    is_spr = fmt == "spr"
    return {
        "id": qid,
        "pool": pool,
        "section": spec.section,
        "domain": spec.domain,
        "sub_skill": sub_skill,
        "band": band,
        "format": fmt,
        "stimulus_md": "Context.",
        "svg_markup": None,
        "prompt_md": f"Prompt {qid}",
        "choices_json": None if is_spr else [c.model_dump() for c in _choices()],
        "correct_answer": "5" if is_spr else "A",
        "accepted_spr_answers": ["5", "5.0"] if is_spr else None,
        "explanation_core": "Core rule.",
        "explanation_steps": "Step 1.",
        "desmos_tip": None,
        "target_seconds": 60,
        "blueprint_tag": f"{spec.domain}/{sub_skill}/b{band}",
        "status": status,
        "created_at": NOW.isoformat(),
    }


def _make_question(
    qid: str,
    *,
    pool: str = "drill",
    sub_skill: str = "linear_eq_one_var",
    band: int = 3,
    fmt: str = "mcq",
    status: str = "active",
) -> Question:
    row = _make_question_row(
        qid, pool=pool, sub_skill=sub_skill, band=band, fmt=fmt, status=status
    )
    row["choices"] = row.pop("choices_json")
    return Question.model_validate(row)


class _FakeQuery:
    def __init__(self, db: _FakeSupabaseClient, table_name: str) -> None:
        self._db = db
        self._table = table_name
        self._op = "select"
        self._select_cols = "*"
        self._want_count = False
        self._payload: object = None
        self._on_conflict: str = ""
        self._filters: list[tuple[str, str, object]] = []
        self._orders: list[tuple[str, bool]] = []
        self._offset: int = 0
        self._limit: int | None = None

    def select(self, *columns: str, count: str | None = None, head: bool | None = None) -> _FakeQuery:
        self._op = "select"
        self._select_cols = ",".join(columns) if columns else "*"
        self._want_count = count == "exact"
        self._head = bool(head)
        return self

    def insert(self, json: object, **kwargs: object) -> _FakeQuery:
        self._op = "insert"
        self._payload = json
        return self

    def update(self, json: dict, **kwargs: object) -> _FakeQuery:
        self._op = "update"
        self._payload = json
        return self

    def upsert(self, json: object, *, on_conflict: str = "", **kwargs: object) -> _FakeQuery:
        self._op = "upsert"
        self._payload = json
        self._on_conflict = on_conflict
        return self

    def eq(self, col: str, val: object) -> _FakeQuery:
        self._filters.append(("eq", col, val))
        return self

    def gt(self, col: str, val: object) -> _FakeQuery:
        self._filters.append(("gt", col, val))
        return self

    def gte(self, col: str, val: object) -> _FakeQuery:
        self._filters.append(("gte", col, val))
        return self

    def lte(self, col: str, val: object) -> _FakeQuery:
        self._filters.append(("lte", col, val))
        return self

    def in_(self, col: str, vals: list) -> _FakeQuery:
        self._filters.append(("in", col, set(vals)))
        return self

    def order(self, col: str, *, desc: bool = False, **kwargs: object) -> _FakeQuery:
        self._orders.append((col, desc))
        return self

    def limit(self, n: int) -> _FakeQuery:
        self._limit = n
        return self

    def range(self, start: int, end: int) -> _FakeQuery:
        self._offset = start
        self._limit = end - start + 1
        return self

    def _enrich_row(self, row: dict) -> dict:
        out = dict(row)
        if self._table in {"attempts", "mock_exam_items"} and "questions" in self._select_cols:
            q_map = {q["id"]: dict(q) for q in self._db.tables["questions"]}
            out["questions"] = q_map.get(out.get("question_id"))
        return out

    def _get_field(self, row: dict, col: str) -> object:
        if "." in col:
            parent, child = col.split(".", 1)
            nested = row.get(parent)
            return nested.get(child) if isinstance(nested, dict) else None
        return row.get(col)

    def _matches(self, row: dict) -> bool:
        for op, col, val in self._filters:
            cur = self._get_field(row, col)
            if op == "eq" and cur != val:
                return False
            if op == "gt" and (cur is None or str(cur) <= str(val)):
                return False
            if op == "gte" and (cur is None or str(cur) < str(val)):
                return False
            if op == "lte":
                if cur is None:
                    return False
                if isinstance(val, (int, float)) and isinstance(cur, (int, float)):
                    if cur > val:
                        return False
                elif str(cur) > str(val):
                    return False
            if op == "in" and cur not in val:  # type: ignore[operator]
                return False
        return True

    def execute(self) -> SimpleNamespace:
        rows = self._db.tables.setdefault(self._table, [])
        if self._op == "select":
            enriched = [self._enrich_row(r) for r in rows]
            matched = [r for r in enriched if self._matches(r)]
            for col, desc in reversed(self._orders):
                matched.sort(key=lambda r: str(r.get(col) or ""), reverse=desc)
            total_count = len(matched)
            if self._limit is not None:
                matched = matched[self._offset : self._offset + self._limit]
            elif self._offset:
                matched = matched[self._offset :]
            return SimpleNamespace(
                data=[] if getattr(self, "_head", False) else [dict(r) for r in matched],
                count=total_count if self._want_count else None,
            )

        if self._op == "insert":
            items = self._payload if isinstance(self._payload, list) else [self._payload]
            inserted = []
            for item in items:
                copy_row = dict(item)  # type: ignore[arg-type]
                copy_row.setdefault("id", str(uuid.uuid4()))
                rows.append(copy_row)
                inserted.append(dict(copy_row))
            return SimpleNamespace(data=inserted, count=None)

        if self._op == "update":
            updated = []
            for r in rows:
                if self._matches(r):
                    r.update(dict(self._payload))  # type: ignore[arg-type]
                    updated.append(dict(r))
            return SimpleNamespace(data=updated, count=None)

        if self._op == "upsert":
            items = self._payload if isinstance(self._payload, list) else [self._payload]
            conflict_cols = [c.strip() for c in self._on_conflict.split(",") if c.strip()]
            out = []
            for item in items:
                copy_row = dict(item)  # type: ignore[arg-type]
                match_idx = None
                if conflict_cols:
                    for idx, existing in enumerate(rows):
                        if all(existing.get(c) == copy_row.get(c) for c in conflict_cols):
                            match_idx = idx
                            break
                if match_idx is not None:
                    rows[match_idx].update(copy_row)
                    out.append(dict(rows[match_idx]))
                else:
                    copy_row.setdefault("id", str(uuid.uuid4()))
                    rows.append(copy_row)
                    out.append(dict(copy_row))
            return SimpleNamespace(data=out, count=None)

        raise AssertionError(f"Unsupported op {self._op}")


class _FakeSupabaseClient:
    def __init__(self) -> None:
        self.tables: dict[str, list[dict]] = {
            "profiles": [],
            "questions": [],
            "micro_lessons": [],
            "mock_exams": [],
            "mock_exam_items": [],
            "attempts": [],
            "user_skill_state": [],
            "review_queue": [],
            "mock_attempts": [],
            "score_snapshots": [],
            "bluebook_logs": [],
            "question_flags": [],
        }
        self.auth = MagicMock()
        self.functions = MagicMock()

    def table(self, table_name: str) -> _FakeQuery:
        return _FakeQuery(self, table_name)


# ---------------------------------------------------------------------------
# SQL migration & Edge Function structural security invariants
# ---------------------------------------------------------------------------


def test_migration_contains_all_tables_rls_cascades_and_triggers():
    assert SQL_PATH.exists(), f"Missing migration file: {SQL_PATH}"
    sql = SQL_PATH.read_text(encoding="utf-8")
    lower = sql.lower()

    tables = [
        "profiles",
        "questions",
        "micro_lessons",
        "mock_exams",
        "mock_exam_items",
        "attempts",
        "user_skill_state",
        "review_queue",
        "mock_attempts",
        "score_snapshots",
        "bluebook_logs",
        "question_flags",
    ]
    for table in tables:
        assert f"create table if not exists public.{table}" in lower
        assert f"alter table public.{table} enable row level security" in lower

    # mock_attempts must be created before attempts so attempts.mock_attempt_id FK resolves
    assert lower.index("create table if not exists public.mock_attempts") < lower.index(
        "create table if not exists public.attempts"
    )

    # All 8 user tables must reference auth.users(id) ON DELETE CASCADE and enforce auth.uid() = user_id
    user_tables = [
        "profiles",
        "attempts",
        "user_skill_state",
        "review_queue",
        "mock_attempts",
        "score_snapshots",
        "bluebook_logs",
        "question_flags",
    ]
    for ut in user_tables:
        block_match = re.search(
            rf"create table if not exists public\.{ut}\s*\((.*?)\);",
            lower,
            re.DOTALL,
        )
        assert block_match is not None, f"Missing CREATE TABLE block for {ut}"
        assert "references auth.users(id) on delete cascade" in block_match.group(1)
        assert f"on public.{ut}" in lower
    assert "auth.uid() = user_id" in lower

    # questions schema uses choices_json and preserves historical attempt/mock review read access
    assert "choices_json" in lower
    assert "status = 'active'" in lower
    assert "from public.attempts" in lower
    assert "from public.mock_exam_items" in lower
    assert "join public.mock_attempts" in lower

    # SECURITY DEFINER triggers + search_path hardening
    assert "handle_new_user" in sql
    assert "after insert on auth.users" in lower
    assert "auto_flag_question" in sql
    assert "after insert on public.question_flags" in lower
    assert "count(distinct user_id)" in lower
    assert ">= 3" in lower
    assert "status = 'flagged'" in lower
    assert "security definer" in lower
    assert "set search_path = public" in lower


def test_delete_account_edge_function_verifies_jwt_and_deletes_caller():
    assert EDGE_FN_PATH.exists(), f"Missing Edge Function: {EDGE_FN_PATH}"
    ts = EDGE_FN_PATH.read_text(encoding="utf-8")
    assert "Authorization" in ts
    assert "getUser" in ts
    assert "401" in ts
    assert "SUPABASE_SERVICE_ROLE_KEY" in ts
    assert "auth.admin.deleteUser(user.id)" in ts
    assert '"deleted": true' in ts or "deleted: true" in ts


# ---------------------------------------------------------------------------
# Client factory & Auth invariants
# ---------------------------------------------------------------------------


def test_create_supabase_client_configures_anon_and_session():
    with patch("easysat.db.create_client") as mock_create:
        mock_client = MagicMock()
        mock_create.return_value = mock_client

        client = create_supabase_client(
            "https://proj.supabase.co",
            "anon-key-123",
            access_token="acc-tok",
            refresh_token="ref-tok",
        )
        assert client is mock_client
        _, kwargs = mock_create.call_args
        opts = kwargs["options"]
        assert opts.auto_refresh_token is False
        assert opts.persist_session is False
        mock_client.auth.set_session.assert_called_once_with("acc-tok", "ref-tok")


def test_sign_up_enforces_8_char_password_and_sends_tos_metadata():
    client = _FakeSupabaseClient()
    db = EasySATDB(client)

    short = db.sign_up("a@b.com", "short7", target_score=1500, tos_version="1.0")
    assert short.ok is False
    assert short.error is not None
    client.auth.sign_up.assert_not_called()

    client.auth.sign_up.return_value = SimpleNamespace(
        user=SimpleNamespace(id=_uuid(1), email="a@b.com"),
        session=None,
    )
    res = db.sign_up(" a@b.com ", "strongpass1", target_score=1520, tos_version="1.0")
    assert res == AuthResult(
        ok=True,
        user_id=_uuid(1),
        email="a@b.com",
        access_token=None,
        refresh_token=None,
        needs_email_confirmation=True,
        error=None,
    )
    payload = client.auth.sign_up.call_args[0][0]
    assert payload["email"] == "a@b.com"
    assert payload["options"]["data"]["target_score"] == 1520
    assert payload["options"]["data"]["tos_version"] == "1.0"
    assert "tos_accepted_at" in payload["options"]["data"]
    assert "strongpass1" not in repr(res)


def test_sign_in_masks_all_auth_errors_and_succeeds_without_password_leak():
    client = _FakeSupabaseClient()
    db = EasySATDB(client)

    client.auth.sign_in_with_password.side_effect = RuntimeError("User not found in DB")
    failed = db.sign_in("nobody@example.com", "secret123")
    assert failed.ok is False
    assert failed.error == "Invalid email or password"

    client.auth.sign_in_with_password.side_effect = None
    client.auth.sign_in_with_password.return_value = SimpleNamespace(
        user=SimpleNamespace(id=_uuid(1), email="u@example.com"),
        session=SimpleNamespace(access_token="jwt-1", refresh_token="ref-1"),
    )
    ok = db.sign_in("u@example.com", "secret123")
    assert ok.ok is True
    assert ok.user_id == _uuid(1)
    assert ok.access_token == "jwt-1"
    assert ok.refresh_token == "ref-1"
    assert ok.needs_email_confirmation is False
    assert "secret123" not in repr(ok)


def test_reset_update_password_and_sign_out():
    client = _FakeSupabaseClient()
    db = EasySATDB(client)

    db.reset_password("u@example.com", redirect_to="https://app.example.com")
    client.auth.reset_password_for_email.assert_called_once_with(
        "u@example.com", {"redirect_to": "https://app.example.com"}
    )

    with pytest.raises(ValueError):
        db.update_password("short")
    client.auth.update_user.assert_not_called()

    db.update_password("newstrongpass")
    client.auth.update_user.assert_called_once_with({"password": "newstrongpass"})

    db.sign_out()
    client.auth.sign_out.assert_called_once_with()


# ---------------------------------------------------------------------------
# Drills, Pool Isolation, Diagnostic, Micro-Lessons, and Snapshots
# ---------------------------------------------------------------------------


def test_list_drill_questions_isolates_pool_and_maps_choices_json():
    client = _FakeSupabaseClient()
    q_rw = _make_question_row(_uuid(10), pool="drill", sub_skill="words_in_context", band=3)
    q_math_spr = _make_question_row(
        _uuid(11), pool="drill", sub_skill="linear_eq_one_var", band=4, fmt="spr"
    )
    q_flagged = _make_question_row(_uuid(12), pool="drill", status="flagged")
    q_mock = _make_question_row(_uuid(13), pool="mock", status="active")
    client.tables["questions"].extend([q_rw, q_math_spr, q_flagged, q_mock])

    db = EasySATDB(client)
    all_drills = db.list_drill_questions()
    assert {q.id for q in all_drills} == {_uuid(10), _uuid(11)}
    rw_only = db.list_drill_questions(section="rw")
    assert [q.id for q in rw_only] == [_uuid(10)]
    assert rw_only[0].choices is not None and len(rw_only[0].choices) == 4
    math_only = db.list_drill_questions(section="math")
    assert [q.id for q in math_only] == [_uuid(11)]
    assert math_only[0].choices is None
    assert math_only[0].accepted_spr_answers == ["5", "5.0"]


def test_list_drill_questions_paginates_past_1000_rows():
    client = _FakeSupabaseClient()
    for i in range(1050):
        client.tables["questions"].append(
            _make_question_row(_uuid(1000 + i), pool="drill", sub_skill="linear_eq_one_var", band=4)
        )
    db = EasySATDB(client)
    drills = db.list_drill_questions()
    assert len(drills) == 1050


def test_record_drill_attempt_updates_skill_review_and_snapshot_milestone():
    client = _FakeSupabaseClient()
    uid = _uuid(1)
    q_drill = _make_question(_uuid(20), pool="drill", sub_skill="linear_eq_one_var", band=4)
    q_rw = _make_question(_uuid(21), pool="drill", sub_skill="words_in_context", band=3)
    q_mock = _make_question(_uuid(22), pool="mock", sub_skill="linear_eq_one_var", band=4)
    client.tables["questions"].extend(
        [
            _make_question_row(_uuid(20), pool="drill", sub_skill="linear_eq_one_var", band=4),
            _make_question_row(_uuid(21), pool="drill", sub_skill="words_in_context", band=3),
            _make_question_row(_uuid(22), pool="mock", sub_skill="linear_eq_one_var", band=4),
        ]
    )

    db = EasySATDB(client)

    with pytest.raises(ValueError):
        db.record_drill_attempt(uid, q_mock, "A", True, 45, now=NOW)

    # Seed 5 RW and 4 Math prior drill attempts: 10th drill is still locked (< 12 attempts total),
    # so no snapshot is written yet.
    for i in range(5):
        client.tables["attempts"].append(
            {
                "id": _uuid(100 + i),
                "user_id": uid,
                "question_id": _uuid(21),
                "mode": "drill",
                "mock_attempt_id": None,
                "selected_answer": "A",
                "is_correct": True,
                "elapsed_seconds": 40,
                "error_reason": None,
                "created_at": (NOW - timedelta(minutes=30 - i)).isoformat(),
            }
        )
    for i in range(4):
        client.tables["attempts"].append(
            {
                "id": _uuid(200 + i),
                "user_id": uid,
                "question_id": _uuid(20),
                "mode": "drill",
                "mock_attempt_id": None,
                "selected_answer": "A",
                "is_correct": True,
                "elapsed_seconds": 40,
                "error_reason": None,
                "created_at": (NOW - timedelta(minutes=20 - i)).isoformat(),
            }
        )

    # 10th drill (Math miss, AFK 9000s -> clamped to 600s) -> creates review item; still locked so 0 snapshots
    attempt_id, updated = db.record_drill_attempt(uid, q_drill, "B", False, 9000, now=NOW - timedelta(minutes=10))
    assert attempt_id
    assert updated.attempts_count == 1
    assert updated.recent_misses_streak == 1
    assert client.tables["attempts"][-1]["elapsed_seconds"] == 600
    assert len(client.tables["review_queue"]) == 1
    assert client.tables["review_queue"][0]["status"] == "due"
    assert len(client.tables["score_snapshots"]) == 0

    # Complete 10 more drills (now 20 drills total, >= 6 RW & >= 6 Math) -> 20th drill emits snapshot
    for i in range(5):
        db.record_drill_attempt(uid, q_rw, "A", True, 45, now=NOW - timedelta(minutes=9 - i))
    for i in range(5):
        db.record_drill_attempt(uid, q_drill, "A", True, 45, now=NOW - timedelta(minutes=4 - i))
    assert len(client.tables["score_snapshots"]) == 1
    assert client.tables["score_snapshots"][0]["source"] == "drill_milestone"

    # Update error reason and flag question
    db.update_attempt_error_reason(attempt_id, uid, "trap_choice")
    assert any(
        a["id"] == attempt_id and a["error_reason"] == "trap_choice"
        for a in client.tables["attempts"]
    )

    db.flag_question(uid, q_drill.id, "Ambiguous wording")
    assert len(client.tables["question_flags"]) == 1

    # Helper reads
    assert db.get_attempt_counts(uid) == (10, 10)
    recent_ts = db.get_recent_attempt_timestamps(uid, days=14)
    assert set(recent_ts.keys()) == {_uuid(20), _uuid(21)}
    assert recent_ts[_uuid(20)] == NOW
    b13 = db.get_recent_band13_outcomes(uid, limit=15)
    assert b13["rw"] == [True] * 10
    assert b13["math"] == []


def test_save_diagnostic_completion_seeds_all_subskills_and_creates_snapshot():
    client = _FakeSupabaseClient()
    uid = _uuid(1)
    client.tables["profiles"].append(
        {"user_id": uid, "target_score": 1500, "diagnostic_completed": False, "tos_version": "1.0"}
    )

    rw_subs = subskills_for_section("rw")[:6]
    math_subs = subskills_for_section("math")[:6]
    rw_qs = []
    math_qs = []
    for idx, sub in enumerate(rw_subs):
        qid = _uuid(300 + idx)
        client.tables["questions"].append(_make_question_row(qid, sub_skill=sub, band=4))
        rw_qs.append(_make_question(qid, sub_skill=sub, band=4))
    for idx, sub in enumerate(math_subs):
        qid = _uuid(400 + idx)
        client.tables["questions"].append(_make_question_row(qid, sub_skill=sub, band=4))
        math_qs.append(_make_question(qid, sub_skill=sub, band=4))

    db = EasySATDB(client)
    estimate = db.save_diagnostic_completion(
        uid,
        rw_results=[(q, "A", True, 45) for q in rw_qs],
        math_results=[(q, "A", True, 45) for q in math_qs],
        now=NOW,
    )
    assert estimate.unlocked is True
    assert estimate.total_score is not None
    assert client.tables["profiles"][0]["diagnostic_completed"] is True
    assert len(db.get_skill_states(uid)) == 30
    assert len(db.list_score_snapshots(uid)) == 1
    assert db.list_score_snapshots(uid)[0]["source"] == "diagnostic"


# ---------------------------------------------------------------------------
# Timed Mocks, Retake Isolation, Bluebook Logs, Export, and Account Deletion
# ---------------------------------------------------------------------------


def test_mock_lifecycle_and_retake_isolation():
    client = _FakeSupabaseClient()
    uid = _uuid(1)
    exam_id = _uuid(500)
    client.tables["mock_exams"].append(
        {
            "id": exam_id,
            "slug": "smoke-1",
            "title": "Smoke Mock #1",
            "description": "Smoke test",
            "rw_module_minutes": 10,
            "math_module_minutes": 10,
            "sort_order": 1,
            "is_published": True,
        }
    )

    # 6 RW M1, 6 RW M2 hard, 6 Math M1, 6 Math M2 hard
    def add_mod(section: str, mod_key: str, base: int, sub: str, band: int) -> list[Question]:
        qs = []
        for pos in range(1, 7):
            qid = _uuid(base + pos)
            client.tables["questions"].append(
                _make_question_row(qid, pool="mock", sub_skill=sub, band=band)
            )
            client.tables["mock_exam_items"].append(
                {
                    "mock_exam_id": exam_id,
                    "section": section,
                    "module_key": mod_key,
                    "position": pos,
                    "question_id": qid,
                }
            )
            qs.append(_make_question(qid, pool="mock", sub_skill=sub, band=band))
        return qs

    rw_m1 = add_mod("rw", "m1", 600, "words_in_context", 3)
    rw_m2 = add_mod("rw", "m2_hard", 620, "transitions", 5)
    math_m1 = add_mod("math", "m1", 640, "linear_eq_one_var", 3)
    math_m2 = add_mod("math", "m2_hard", 660, "circles", 5)

    db = EasySATDB(client)
    assert len(db.list_mock_exams()) == 1
    loaded_rw_m1 = db.get_mock_module_questions(exam_id, "rw", "m1")
    assert [q.id for q in loaded_rw_m1] == [q.id for q in rw_m1]

    # First attempt: start, resume, save draft, advance, complete
    first = db.start_or_resume_mock(uid, exam_id, allow_retake=False, now=NOW)
    assert first.is_retake is False
    resumed = db.start_or_resume_mock(uid, exam_id, allow_retake=False, now=NOW)
    assert resumed.id == first.id

    db.save_mock_draft(first.id, {rw_m1[0].id: {"answer": "A", "flagged": False}})
    advanced = db.advance_mock_stage(first.id, "rw_m2", now=NOW, rw_route="hard")
    assert advanced.current_stage == "rw_m2"
    assert advanced.rw_route == "hard"

    first_res = db.complete_mock(
        first,
        rw_m1=[(q, "A", True, 40) for q in rw_m1],
        rw_m2=[(q, "A", True, 45) for q in rw_m2],
        math_m1=[(q, "A", True, 50) for q in math_m1],
        math_m2=[(q, "A", True, 55) for q in math_m2],
        now=NOW + timedelta(minutes=20),
    )
    assert first_res.apply_rating_updates is True
    assert first_res.total_score == 1600
    assert len(db.get_skill_states(uid)) == 4
    assert len(db.list_score_snapshots(uid)) == 1
    assert db.get_review_queue(uid) == []  # mock items NEVER enter review_queue

    skills_before_retake = {
        k: v.model_dump() for k, v in db.get_skill_states(uid).items()
    }
    snapshots_before_retake = list(db.list_score_snapshots(uid))
    counts_before_retake = db.get_attempt_counts(uid)

    # Completed mock requires allow_retake=True
    with pytest.raises(ValueError):
        db.start_or_resume_mock(uid, exam_id, allow_retake=False, now=NOW)

    retake = db.start_or_resume_mock(uid, exam_id, allow_retake=True, now=NOW + timedelta(days=1))
    assert retake.is_retake is True

    retake_res = db.complete_mock(
        retake,
        rw_m1=[(q, "B", False, 40) for q in rw_m1],
        rw_m2=[(q, "B", False, 45) for q in rw_m2],
        math_m1=[(q, "B", False, 50) for q in math_m1],
        math_m2=[(q, "B", False, 55) for q in math_m2],
        now=NOW + timedelta(days=1, minutes=20),
    )
    assert retake_res.apply_rating_updates is False
    # Retake NEVER updates user_skill_state, score_snapshots, or Band 1-3 / attempt counts
    assert {k: v.model_dump() for k, v in db.get_skill_states(uid).items()} == skills_before_retake
    assert db.list_score_snapshots(uid) == snapshots_before_retake
    assert db.get_attempt_counts(uid) == counts_before_retake
    assert db.get_recent_band13_outcomes(uid) == {"rw": [True] * 6, "math": [True] * 6}


def test_bluebook_logs_export_excludes_secrets_and_delete_account():
    client = _FakeSupabaseClient()
    uid = _uuid(1)
    client.tables["profiles"].append(
        {
            "user_id": uid,
            "target_score": 1520,
            "diagnostic_completed": True,
            "tos_version": "1.0",
            "password": "should-never-be-exported",
            "access_token": "leak-tok",
        }
    )
    client.tables["micro_lessons"].append(
        {
            "sub_skill": "linear_eq_one_var",
            "title": "Linear Equations",
            "rule_summary_md": "Isolate x.",
            "worked_example_md": "2x=6 -> x=3.",
            "common_trap_md": "Solving for x instead of 2x.",
        }
    )
    db = EasySATDB(client)

    assert db.get_profile(uid)["target_score"] == 1520
    db.update_target_score(uid, 1550)
    assert db.get_profile(uid)["target_score"] == 1550
    with pytest.raises(ValueError):
        db.update_target_score(uid, 200)

    lesson = db.get_micro_lesson("linear_eq_one_var")
    assert lesson is not None and lesson.title == "Linear Equations"
    assert db.get_micro_lesson("circles") is None

    log = db.add_bluebook_log(
        user_id=uid,
        test_name="Bluebook Practice Test 4",
        rw_score=710,
        math_score=740,
        weak_domains=["algebra"],
        notes="Watch time on M2.",
        taken_at=NOW,
    )
    assert log.rw_score == 710
    assert len(db.list_bluebook_logs(uid)) == 1

    exported = db.export_user_data(uid)
    assert exported["profile"]["target_score"] == 1550
    assert "password" not in exported["profile"]
    assert "access_token" not in exported["profile"]
    assert len(exported["bluebook_logs"]) == 1

    client.functions.invoke.return_value = {"deleted": True}
    db.delete_user_account("user-jwt-abc")
    client.functions.invoke.assert_called_once()
    fn_name, invoke_opts = (
        client.functions.invoke.call_args[0][0],
        client.functions.invoke.call_args[1]["invoke_options"],
    )
    assert fn_name == "delete-account"
    assert invoke_opts["headers"]["Authorization"] == "Bearer user-jwt-abc"


# ---------------------------------------------------------------------------
# Fix Round 1 regressions: access_token-only auth, retake pagination, idempotency
# ---------------------------------------------------------------------------


def test_create_supabase_client_access_token_only_preserves_headers_and_authenticates_postgrest():
    anon_client = create_supabase_client("https://example.supabase.co", "anon-key")
    assert "X-Client-Info" in anon_client.options.headers
    assert anon_client.options.headers["Authorization"] == "Bearer anon-key"

    jwt_client = create_supabase_client(
        "https://example.supabase.co", "anon-key", access_token="user-jwt-123"
    )
    assert "X-Client-Info" in jwt_client.options.headers
    assert jwt_client.postgrest.headers["Authorization"] == "Bearer user-jwt-123"
    assert jwt_client.functions.headers["Authorization"] == "Bearer user-jwt-123"
    assert jwt_client.storage.session.headers["Authorization"] == "Bearer user-jwt-123"


def test_get_recent_band13_outcomes_paginates_past_60_retake_rows():
    client = _FakeSupabaseClient()
    uid = _uuid(1)
    exam_id = _uuid(700)
    retake_id = _uuid(701)
    q_drill_id = _uuid(702)
    q_mock_id = _uuid(703)

    client.tables["questions"].extend(
        [
            _make_question_row(q_drill_id, pool="drill", sub_skill="linear_eq_one_var", band=2),
            _make_question_row(q_mock_id, pool="mock", sub_skill="linear_eq_one_var", band=2),
        ]
    )
    client.tables["mock_attempts"].append(
        {
            "id": retake_id,
            "user_id": uid,
            "mock_exam_id": exam_id,
            "is_retake": True,
            "status": "completed",
            "current_stage": "done",
            "started_at": NOW.isoformat(),
        }
    )

    # 6 older drill attempts (oldest -> newest among drills)
    drill_outcomes = [True, False, True, False, True, True]
    for i, ok in enumerate(drill_outcomes):
        client.tables["attempts"].append(
            {
                "id": _uuid(710 + i),
                "user_id": uid,
                "question_id": q_drill_id,
                "mode": "drill",
                "mock_attempt_id": None,
                "selected_answer": "A" if ok else "B",
                "is_correct": ok,
                "elapsed_seconds": 40,
                "created_at": (NOW - timedelta(hours=10) + timedelta(minutes=i)).isoformat(),
            }
        )

    # 65 newer Band 1-3 retake attempts that saturate a naive limit(60) query
    for i in range(65):
        client.tables["attempts"].append(
            {
                "id": _uuid(800 + i),
                "user_id": uid,
                "question_id": q_mock_id,
                "mode": "mock",
                "mock_attempt_id": retake_id,
                "selected_answer": "B",
                "is_correct": False,
                "elapsed_seconds": 30,
                "created_at": (NOW - timedelta(minutes=70 - i)).isoformat(),
            }
        )

    db = EasySATDB(client)
    res = db.get_recent_band13_outcomes(uid, limit=15)
    assert res["math"] == list(reversed(drill_outcomes))
    assert res["rw"] == []


def test_complete_mock_is_idempotent_against_double_submit_and_completed_attempt():
    client = _FakeSupabaseClient()
    uid = _uuid(1)
    exam_id = _uuid(900)
    rw_q = _make_question(_uuid(901), pool="mock", sub_skill="words_in_context", band=3)
    math_q = _make_question(_uuid(902), pool="mock", sub_skill="linear_eq_one_var", band=3)
    client.tables["questions"].extend(
        [
            _make_question_row(_uuid(901), pool="mock", sub_skill="words_in_context", band=3),
            _make_question_row(_uuid(902), pool="mock", sub_skill="linear_eq_one_var", band=3),
        ]
    )

    db = EasySATDB(client)
    attempt = db.start_or_resume_mock(uid, exam_id, allow_retake=False, now=NOW)

    first_res = db.complete_mock(
        attempt,
        rw_m1=[(rw_q, "A", True, 40)],
        rw_m2=[(rw_q, "A", True, 40)],
        math_m1=[(math_q, "A", True, 40)],
        math_m2=[(math_q, "A", True, 40)],
        now=NOW + timedelta(minutes=10),
    )
    assert first_res.apply_rating_updates is True
    attempts_after_first = len(client.tables["attempts"])
    snapshots_after_first = len(client.tables["score_snapshots"])
    skills_after_first = {
        k: v.model_dump() for k, v in db.get_skill_states(uid).items()
    }

    # Double-submit with stale in-memory MockAttempt (status still "in_progress")
    second_res = db.complete_mock(
        attempt,
        rw_m1=[(rw_q, "A", True, 40)],
        rw_m2=[(rw_q, "A", True, 40)],
        math_m1=[(math_q, "A", True, 40)],
        math_m2=[(math_q, "A", True, 40)],
        now=NOW + timedelta(minutes=11),
    )
    assert second_res.apply_rating_updates is False
    assert second_res.total_score == first_res.total_score
    assert len(client.tables["attempts"]) == attempts_after_first
    assert len(client.tables["score_snapshots"]) == snapshots_after_first
    assert {k: v.model_dump() for k, v in db.get_skill_states(uid).items()} == skills_after_first

    # Already-completed MockAttempt object also performs zero duplicate writes
    completed_attempt = attempt.model_copy(update={"status": "completed", "current_stage": "done"})
    third_res = db.complete_mock(
        completed_attempt,
        rw_m1=[(rw_q, "A", True, 40)],
        rw_m2=[(rw_q, "A", True, 40)],
        math_m1=[(math_q, "A", True, 40)],
        math_m2=[(math_q, "A", True, 40)],
        now=NOW + timedelta(minutes=12),
    )
    assert third_res.apply_rating_updates is False
    assert len(client.tables["attempts"]) == attempts_after_first
    assert len(client.tables["score_snapshots"]) == snapshots_after_first

    abandoned = attempt.model_copy(update={"status": "abandoned"})
    with pytest.raises(ValueError):
        db.complete_mock(
            abandoned,
            rw_m1=[(rw_q, "A", True, 40)],
            rw_m2=[(rw_q, "A", True, 40)],
            math_m1=[(math_q, "A", True, 40)],
            math_m2=[(math_q, "A", True, 40)],
            now=NOW + timedelta(minutes=13),
        )


def test_count_drill_attempts_filters_mode_and_since():
    client = _FakeSupabaseClient()
    uid = _uuid(1)
    other_uid = _uuid(2)
    t_before = NOW - timedelta(hours=2)
    t_cutoff = NOW - timedelta(hours=1)
    t_after = NOW

    client.tables["attempts"].extend(
        [
            {"id": _uuid(1), "user_id": uid, "question_id": _uuid(10), "mode": "drill", "created_at": t_before.isoformat()},
            {"id": _uuid(2), "user_id": uid, "question_id": _uuid(11), "mode": "drill", "created_at": t_cutoff.isoformat()},
            {"id": _uuid(3), "user_id": uid, "question_id": _uuid(12), "mode": "drill", "created_at": t_after.isoformat()},
            {"id": _uuid(4), "user_id": uid, "question_id": _uuid(13), "mode": "diagnostic", "created_at": t_after.isoformat()},
            {"id": _uuid(5), "user_id": uid, "question_id": _uuid(14), "mode": "mock", "created_at": t_after.isoformat()},
            {"id": _uuid(6), "user_id": other_uid, "question_id": _uuid(15), "mode": "drill", "created_at": t_after.isoformat()},
        ]
    )

    db = EasySATDB(client)
    assert db.count_drill_attempts(uid) == 3
    assert db.count_drill_attempts(uid, since=t_cutoff) == 1
    assert db.count_drill_attempts(other_uid) == 1


# ---------------------------------------------------------------------------
# Final Review Fix Wave regressions (Findings 1, 2, 3, 6)
# ---------------------------------------------------------------------------


def test_isomorphic_spaced_review_advances_graduates_and_resets_original_review_item():
    client = _FakeSupabaseClient()
    uid = _uuid(1)
    q_orig = _make_question(_uuid(1001), pool="drill", sub_skill="linear_eq_one_var", band=3)
    q_iso1 = _make_question(_uuid(1002), pool="drill", sub_skill="linear_eq_one_var", band=3)
    q_iso2 = _make_question(_uuid(1003), pool="drill", sub_skill="linear_eq_one_var", band=4)
    q_iso3 = _make_question(_uuid(1004), pool="drill", sub_skill="linear_eq_one_var", band=3)
    q_iso4 = _make_question(_uuid(1005), pool="drill", sub_skill="linear_eq_one_var", band=3)
    all_qs = [q_orig, q_iso1, q_iso2, q_iso3, q_iso4]
    client.tables["questions"].extend(
        _make_question_row(q.id, pool="drill", sub_skill=q.sub_skill, band=q.band)
        for q in all_qs
    )

    db = EasySATDB(client)

    # Miss q_orig at t0 -> creates ReviewItem(rep=0, interval=1, due_at=t0+1d)
    db.record_drill_attempt(uid, q_orig, "B", is_correct=False, elapsed_seconds=45, now=NOW)
    queue = db.get_review_queue(uid)
    assert len(queue) == 1
    rev_id = queue[0].id
    assert queue[0].question_id == q_orig.id
    assert queue[0].repetitions == 0
    assert queue[0].status == "due"

    # At t1 = NOW + 2d, selector serves isomorphic q_iso1 with review_item_id=rev_id
    t1 = NOW + timedelta(days=2)
    sel1 = select_next_drill(
        questions=all_qs,
        skills=db.get_skill_states(uid),
        review_queue=db.get_review_queue(uid),
        recent_attempts={q_orig.id: NOW},
        target_score=1500,
        session_index=0,
        now=t1,
    )
    assert sel1.reason == "spaced_review"
    assert sel1.question is not None and sel1.question.id == q_iso1.id
    assert sel1.review_item_id == rev_id

    # Passing q_iso1 advances original ReviewItem (id=rev_id, question_id=q_orig.id) to rep=1, interval=4
    db.record_drill_attempt(
        uid,
        sel1.question,
        "A",
        is_correct=True,
        elapsed_seconds=30,
        now=t1,
        review_item_id=sel1.review_item_id,
    )
    queue = db.get_review_queue(uid)
    assert len(queue) == 1
    assert queue[0].id == rev_id
    assert queue[0].question_id == q_orig.id
    assert queue[0].repetitions == 1
    assert queue[0].interval_days == 4
    assert queue[0].due_at == t1 + timedelta(days=4)
    assert queue[0].status == "due"

    # Missing an isomorphic question (q_iso4) at t_miss resets original ReviewItem without duplicating due rows
    t_miss = t1 + timedelta(days=4)
    db.record_drill_attempt(
        uid,
        q_iso4,
        "B",
        is_correct=False,
        elapsed_seconds=50,
        now=t_miss,
        review_item_id=rev_id,
    )
    queue = db.get_review_queue(uid)
    assert len(queue) == 1
    assert queue[0].id == rev_id
    assert queue[0].question_id == q_orig.id
    assert queue[0].repetitions == 0
    assert queue[0].interval_days == 1
    assert queue[0].due_at == t_miss + timedelta(days=1)
    assert queue[0].status == "due"

    # Pass 3 consecutive isomorphic reviews (rep 0 -> 1 -> 2 -> graduated)
    t_p1 = t_miss + timedelta(days=1)
    db.record_drill_attempt(uid, q_iso1, "A", True, 30, now=t_p1, review_item_id=rev_id)
    assert db.get_review_queue(uid)[0].repetitions == 1
    assert db.get_review_queue(uid)[0].interval_days == 4

    t_p2 = t_p1 + timedelta(days=4)
    db.record_drill_attempt(uid, q_iso2, "A", True, 30, now=t_p2, review_item_id=rev_id)
    assert db.get_review_queue(uid)[0].repetitions == 2
    assert db.get_review_queue(uid)[0].interval_days == 10

    t_p3 = t_p2 + timedelta(days=10)
    db.record_drill_attempt(uid, q_iso3, "A", True, 30, now=t_p3, review_item_id=rev_id)
    grad = db.get_review_queue(uid)
    assert len(grad) == 1
    assert grad[0].id == rev_id
    assert grad[0].question_id == q_orig.id
    assert grad[0].repetitions == 3
    assert grad[0].status == "graduated"


def test_save_diagnostic_completion_preserves_and_incrementally_updates_prior_skill_states():
    client = _FakeSupabaseClient()
    uid = _uuid(1)
    client.tables["profiles"].append(
        {"user_id": uid, "target_score": 1500, "diagnostic_completed": False, "tos_version": "1.0"}
    )

    prior_time = NOW - timedelta(days=2)
    prior_wic = SkillState(
        user_id=uid,
        sub_skill="words_in_context",
        rating=1480.0,
        rd=90.0,
        attempts_count=8,
        recent_misses_streak=0,
        avg_time_ratio=0.75,
        updated_at=prior_time,
    )
    prior_untouched_math = SkillState(
        user_id=uid,
        sub_skill="circles",
        rating=1525.0,
        rd=85.0,
        attempts_count=6,
        recent_misses_streak=1,
        avg_time_ratio=1.15,
        updated_at=prior_time,
    )
    prior_zero_attempts = SkillState(
        user_id=uid,
        sub_skill="transitions",
        rating=1250.0,
        rd=200.0,
        attempts_count=0,
        recent_misses_streak=0,
        avg_time_ratio=1.0,
        updated_at=prior_time,
    )
    client.tables["user_skill_state"].extend(
        [
            {
                "user_id": prior_wic.user_id,
                "sub_skill": prior_wic.sub_skill,
                "rating": prior_wic.rating,
                "rd": prior_wic.rd,
                "attempts_count": prior_wic.attempts_count,
                "recent_misses_streak": prior_wic.recent_misses_streak,
                "avg_time_ratio": prior_wic.avg_time_ratio,
                "updated_at": prior_time.isoformat(),
            },
            {
                "user_id": prior_untouched_math.user_id,
                "sub_skill": prior_untouched_math.sub_skill,
                "rating": prior_untouched_math.rating,
                "rd": prior_untouched_math.rd,
                "attempts_count": prior_untouched_math.attempts_count,
                "recent_misses_streak": prior_untouched_math.recent_misses_streak,
                "avg_time_ratio": prior_untouched_math.avg_time_ratio,
                "updated_at": prior_time.isoformat(),
            },
            {
                "user_id": prior_zero_attempts.user_id,
                "sub_skill": prior_zero_attempts.sub_skill,
                "rating": prior_zero_attempts.rating,
                "rd": prior_zero_attempts.rd,
                "attempts_count": prior_zero_attempts.attempts_count,
                "recent_misses_streak": prior_zero_attempts.recent_misses_streak,
                "avg_time_ratio": prior_zero_attempts.avg_time_ratio,
                "updated_at": prior_time.isoformat(),
            },
        ]
    )

    rw_subs = ["words_in_context", "central_ideas", "inferences", "boundaries", "transitions", "rhetorical_synthesis"]
    math_subs = ["linear_eq_one_var", "linear_functions", "systems_linear_eq", "percentages", "ratios_rates_proportions", "area_volume"]
    rw_qs = [_make_question(_uuid(1100 + i), sub_skill=sub, band=4) for i, sub in enumerate(rw_subs)]
    math_qs = [_make_question(_uuid(1200 + i), sub_skill=sub, band=4) for i, sub in enumerate(math_subs)]
    for q in [*rw_qs, *math_qs]:
        client.tables["questions"].append(_make_question_row(q.id, sub_skill=q.sub_skill, band=q.band))

    db = EasySATDB(client)
    db.save_diagnostic_completion(
        uid,
        rw_results=[(q, "A", True, 45) for q in rw_qs],
        math_results=[(q, "A", True, 45) for q in math_qs],
        now=NOW,
    )

    states = db.get_skill_states(uid)
    assert len(states) == 30

    # Tested sub-skill with prior attempts_count > 0 was incrementally updated, NOT clobbered
    expected_wic = update_skill_state(
        prior_wic, band=4, is_correct=True, elapsed_seconds=45, target_seconds=60, now=NOW
    )
    assert states["words_in_context"].attempts_count == 9
    assert states["words_in_context"].rating == pytest.approx(expected_wic.rating)
    assert states["words_in_context"].rd == pytest.approx(expected_wic.rd)
    assert states["words_in_context"].avg_time_ratio == pytest.approx(expected_wic.avg_time_ratio)

    # Untested sub-skill with prior attempts_count > 0 remained completely untouched
    assert states["circles"].rating == pytest.approx(1525.0)
    assert states["circles"].rd == pytest.approx(85.0)
    assert states["circles"].attempts_count == 6
    assert states["circles"].recent_misses_streak == 1
    assert states["circles"].avg_time_ratio == pytest.approx(1.15)

    # Zero-attempt sub-skill was freshly seeded from diagnostic
    assert states["transitions"].attempts_count == 1
    assert states["transitions"].rd == pytest.approx(175.0)


def test_get_performance_diagnostics_computes_accuracy_and_rw_traps_excluding_retakes():
    client = _FakeSupabaseClient()
    uid = _uuid(1)
    exam_id = _uuid(1300)
    retake_id = _uuid(1301)
    normal_mock_id = _uuid(1302)

    q_wic = _make_question_row(_uuid(1310), pool="drill", sub_skill="words_in_context", band=3)
    q_wic["choices_json"] = [
        {"key": "A", "text": "Correct"},
        {"key": "B", "text": "Wrong 1", "trap_type": "reverse_logic", "why_wrong": "Flipped."},
        {"key": "C", "text": "Wrong 2", "trap_type": "out_of_scope", "why_wrong": "Extra."},
        {"key": "D", "text": "Wrong 3", "trap_type": "too_extreme", "why_wrong": "Too strong."},
    ]
    q_math = _make_question_row(_uuid(1311), pool="drill", sub_skill="linear_eq_one_var", band=3)
    q_mock_rw = _make_question_row(_uuid(1312), pool="mock", sub_skill="transitions", band=4)
    q_mock_rw["choices_json"] = [
        {"key": "A", "text": "Correct"},
        {"key": "B", "text": "Wrong 1", "trap_type": "reverse_logic", "why_wrong": "Contrast flip."},
        {"key": "C", "text": "Wrong 2", "trap_type": "half_true", "why_wrong": "Partial."},
        {"key": "D", "text": "Wrong 3", "trap_type": "too_extreme", "why_wrong": "Extreme."},
    ]
    client.tables["questions"].extend([q_wic, q_math, q_mock_rw])
    client.tables["mock_attempts"].extend(
        [
            {
                "id": normal_mock_id,
                "user_id": uid,
                "mock_exam_id": exam_id,
                "is_retake": False,
                "status": "completed",
                "current_stage": "done",
                "started_at": NOW.isoformat(),
            },
            {
                "id": retake_id,
                "user_id": uid,
                "mock_exam_id": exam_id,
                "is_retake": True,
                "status": "completed",
                "current_stage": "done",
                "started_at": NOW.isoformat(),
            },
        ]
    )
    client.tables["attempts"].extend(
        [
            # R&W drill: 1 correct, 1 reverse_logic miss, 1 out_of_scope miss
            {"id": _uuid(1320), "user_id": uid, "question_id": q_wic["id"], "mode": "drill", "mock_attempt_id": None, "selected_answer": "A", "is_correct": True, "elapsed_seconds": 30, "created_at": NOW.isoformat()},
            {"id": _uuid(1321), "user_id": uid, "question_id": q_wic["id"], "mode": "drill", "mock_attempt_id": None, "selected_answer": "B", "is_correct": False, "elapsed_seconds": 35, "created_at": NOW.isoformat()},
            {"id": _uuid(1322), "user_id": uid, "question_id": q_wic["id"], "mode": "drill", "mock_attempt_id": None, "selected_answer": "C", "is_correct": False, "elapsed_seconds": 40, "created_at": NOW.isoformat()},
            # Math drill miss (must NOT appear in rw_trap_counts)
            {"id": _uuid(1323), "user_id": uid, "question_id": q_math["id"], "mode": "drill", "mock_attempt_id": None, "selected_answer": "B", "is_correct": False, "elapsed_seconds": 40, "created_at": NOW.isoformat()},
            # Non-retake R&W mock miss: reverse_logic
            {"id": _uuid(1324), "user_id": uid, "question_id": q_mock_rw["id"], "mode": "mock", "mock_attempt_id": normal_mock_id, "selected_answer": "B", "is_correct": False, "elapsed_seconds": 45, "created_at": NOW.isoformat()},
            # Retake R&W mock miss: too_extreme (MUST be excluded from accuracy and rw_trap_counts)
            {"id": _uuid(1325), "user_id": uid, "question_id": q_mock_rw["id"], "mode": "mock", "mock_attempt_id": retake_id, "selected_answer": "D", "is_correct": False, "elapsed_seconds": 25, "created_at": NOW.isoformat()},
        ]
    )

    db = EasySATDB(client)
    diag = db.get_performance_diagnostics(uid)
    assert diag["subskill_accuracy"] == {
        "words_in_context": (1, 3),
        "linear_eq_one_var": (0, 1),
        "transitions": (0, 1),
    }
    assert diag["domain_accuracy"] == {
        "craft_and_structure": (1, 3),
        "algebra": (0, 1),
        "expression_of_ideas": (0, 1),
    }
    assert list(diag["rw_trap_counts"].items()) == [
        ("reverse_logic", 2),
        ("out_of_scope", 1),
    ]


def test_delete_user_account_strictly_parses_bytes_str_and_dict_responses():
    client = _FakeSupabaseClient()
    db = EasySATDB(client)

    client.functions.invoke.return_value = b'{"deleted": true}'
    db.delete_user_account("jwt-1")

    client.functions.invoke.return_value = '{"deleted": true}'
    db.delete_user_account("jwt-1")

    for bad_payload in (
        b'{"deleted": false}',
        '{"deleted": false}',
        b"not-json",
        "not-json",
        {"deleted": False},
        {},
        None,
    ):
        client.functions.invoke.return_value = bad_payload
        with pytest.raises(RuntimeError):
            db.delete_user_account("jwt-1")

