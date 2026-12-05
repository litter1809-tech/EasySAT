"""Idempotent Supabase content publisher using local service_role credentials."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from supabase import Client, create_client

from easysat.models import MicroLesson, MockExam, MockExamItem, Question


def create_admin_client() -> Client:
    """Create a Supabase service_role client from local .env / environment variables."""
    load_dotenv()
    url = os.environ.get("SUPABASE_URL", "").strip()
    service_role_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not url or not service_role_key:
        raise RuntimeError(
            "SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be set in local .env or environment."
        )
    return create_client(url, service_role_key)


def _read_json(path: Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _question_to_row(question: Question) -> dict[str, Any]:
    row = question.model_dump(mode="json")
    row["choices_json"] = row.pop("choices")
    if row.get("created_at") is None:
        row.pop("created_at", None)
    return row


def publish_micro_lessons(admin_client: Any, path: Path) -> int:
    """Validate and upsert a JSON array of MicroLesson objects into public.micro_lessons."""
    raw = _read_json(path)
    if not isinstance(raw, list):
        raise ValueError(f"Expected a JSON array of micro_lessons in {path}")
    rows = [MicroLesson.model_validate(item).model_dump(mode="json") for item in raw]
    if rows:
        admin_client.table("micro_lessons").upsert(rows, on_conflict="sub_skill").execute()
    return len(rows)


def publish_drill_pack(admin_client: Any, path: Path) -> int:
    """Validate and upsert a JSON array of Question objects into public.questions."""
    raw = _read_json(path)
    items = raw["questions"] if isinstance(raw, dict) and "questions" in raw else raw
    if not isinstance(items, list):
        raise ValueError(f"Expected a JSON array of questions in {path}")
    rows = [_question_to_row(Question.model_validate(item)) for item in items]
    if rows:
        admin_client.table("questions").upsert(rows, on_conflict="id").execute()
    return len(rows)


def publish_mock_pack(admin_client: Any, path: Path) -> dict[str, int]:
    """Validate and upsert a mock exam pack (mock_exam, questions, items) idempotently."""
    raw = _read_json(path)
    if not isinstance(raw, dict) or "mock_exam" not in raw:
        raise ValueError(f"Expected a mock pack JSON object in {path}")

    exam = MockExam.model_validate(raw["mock_exam"])
    questions = [Question.model_validate(q) for q in raw.get("questions", [])]
    items = [MockExamItem.model_validate(it) for it in raw.get("items", [])]

    admin_client.table("mock_exams").upsert(
        [exam.model_dump(mode="json")], on_conflict="id"
    ).execute()

    question_rows = [_question_to_row(q) for q in questions]
    if question_rows:
        admin_client.table("questions").upsert(question_rows, on_conflict="id").execute()

    item_rows = [it.model_dump(mode="json") for it in items]
    if item_rows:
        admin_client.table("mock_exam_items").upsert(
            item_rows, on_conflict="mock_exam_id,section,module_key,position"
        ).execute()

    return {
        "mock_exams": 1,
        "questions": len(question_rows),
        "mock_exam_items": len(item_rows),
    }


def publish_seed_directory(admin_client: Any, seed_dir: Path) -> dict[str, int]:
    """Publish all micro-lesson, drill, and mock seed JSON files from seed_dir."""
    root = Path(seed_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"Seed directory not found: {root}")

    totals = {
        "micro_lessons": 0,
        "questions": 0,
        "mock_exams": 0,
        "mock_exam_items": 0,
    }

    lesson_files: list[Path] = []
    drill_files: list[Path] = []
    mock_files: list[Path] = []

    for json_path in sorted(root.glob("*.json")):
        payload = _read_json(json_path)
        if isinstance(payload, dict) and "mock_exam" in payload:
            mock_files.append(json_path)
        elif isinstance(payload, list):
            if payload and isinstance(payload[0], dict) and "rule_summary_md" in payload[0]:
                lesson_files.append(json_path)
            else:
                drill_files.append(json_path)

    for path in lesson_files:
        totals["micro_lessons"] += publish_micro_lessons(admin_client, path)

    for path in drill_files:
        totals["questions"] += publish_drill_pack(admin_client, path)

    for path in mock_files:
        counts = publish_mock_pack(admin_client, path)
        totals["mock_exams"] += counts["mock_exams"]
        totals["questions"] += counts["questions"]
        totals["mock_exam_items"] += counts["mock_exam_items"]

    return totals
