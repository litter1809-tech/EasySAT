"""Idempotent Supabase content publisher using local service_role credentials."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from supabase import Client, create_client

from easysat.models import MicroLesson, Question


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


def _publish_drill_items(admin_client: Any, items: Any, source: Path) -> int:
    if not isinstance(items, list):
        raise ValueError(f"Expected a JSON array of questions in {source}")
    rows: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for item in items:
        row = _question_to_row(Question.model_validate(item))
        qid = row["id"]
        if qid in seen_ids:
            raise ValueError(f"Duplicate question id {qid!r} in {source}")
        seen_ids.add(qid)
        rows.append(row)
    for start in range(0, len(rows), 200):
        admin_client.table("questions").upsert(rows[start : start + 200], on_conflict="id").execute()
    return len(rows)


def publish_drill_pack(admin_client: Any, path: Path) -> int:
    """Validate and upsert a JSON array of Question objects into public.questions."""
    raw = _read_json(path)
    items = raw["questions"] if isinstance(raw, dict) and "questions" in raw else raw
    return _publish_drill_items(admin_client, items, path)


def publish_seed_directory(admin_client: Any, seed_dir: Path) -> dict[str, int]:
    """Publish all micro-lesson and drill seed JSON files from seed_dir."""
    root = Path(seed_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"Seed directory not found: {root}")

    totals = {
        "micro_lessons": 0,
        "questions": 0,
    }

    lesson_files: list[Path] = []
    drill_payloads: list[tuple[Path, list[Any]]] = []

    for json_path in sorted(root.glob("*.json")):
        payload = _read_json(json_path)
        if isinstance(payload, list):
            if payload and isinstance(payload[0], dict) and "rule_summary_md" in payload[0]:
                lesson_files.append(json_path)
            else:
                drill_payloads.append((json_path, payload))
        elif isinstance(payload, dict) and isinstance(payload.get("questions"), list):
            drill_payloads.append((json_path, payload["questions"]))

    for path in lesson_files:
        totals["micro_lessons"] += publish_micro_lessons(admin_client, path)

    for path, items in drill_payloads:
        totals["questions"] += _publish_drill_items(admin_client, items, path)

    return totals
