from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
from typing import Any

from tools.content_pipeline.publisher import create_admin_client

_VOCAB_PROMPT_RE = re.compile(
    r"(?:most\s+logical\s+and\s+precise|best\s+completes\s+the\s+text|fits\s+the\s+blank|word\s+or\s+phrase\s+best\s+completes)",
    re.IGNORECASE,
)
_BLANK_RE = re.compile(r"_{3,}")
_BROKEN_TEXT_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]|&(?:amp|lt|gt|nbsp);|\{\{.*?\}\}|TODO|TBD")
_EXPECTED_KEYS = {"A", "B", "C", "D"}


def fetch_rw_questions() -> list[dict[str, Any]]:
    client = create_admin_client()
    rows: list[dict[str, Any]] = []
    page_size = 1000
    offset = 0
    while True:
        resp = (
            client.table("questions")
            .select("id, pool, section, domain, sub_skill, band, format, stimulus_md, prompt_md, choices_json, correct_answer, status")
            .eq("section", "rw")
            .eq("status", "active")
            .order("id")
            .range(offset, offset + page_size - 1)
            .execute()
        )
        batch = resp.data or []
        rows.extend(batch)
        if len(batch) < page_size:
            break
        offset += page_size
    return rows


def is_vocab_item(row: dict[str, Any]) -> bool:
    if row.get("sub_skill") == "words_in_context":
        return True
    prompt = str(row.get("prompt_md") or "")
    return bool(_VOCAB_PROMPT_RE.search(prompt))


def check_structure(row: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    stimulus = str(row.get("stimulus_md") or "")
    prompt = str(row.get("prompt_md") or "")
    if not stimulus.strip():
        issues.append("missing_stimulus")
    if not prompt.strip():
        issues.append("missing_prompt")
    if not _BLANK_RE.search(stimulus) and not _BLANK_RE.search(prompt):
        issues.append("missing_blank_placeholder")

    choices = row.get("choices_json")
    if not isinstance(choices, list) or len(choices) != 4:
        issues.append(f"invalid_choices_count:{len(choices) if isinstance(choices, list) else type(choices).__name__}")
    else:
        keys = [c.get("key") for c in choices if isinstance(c, dict)]
        if set(keys) != _EXPECTED_KEYS or len(keys) != 4:
            issues.append(f"bad_choice_keys:{keys}")
        for c in choices:
            if not isinstance(c, dict) or not str(c.get("text") or "").strip():
                issues.append(f"empty_choice_text:{c.get('key') if isinstance(c, dict) else '?'}")
            elif _BROKEN_TEXT_RE.search(str(c.get("text") or "")):
                issues.append(f"broken_choice_text:{c.get('key')}")

    ans = row.get("correct_answer")
    if ans not in _EXPECTED_KEYS:
        issues.append(f"bad_answer_key:{ans!r}")

    if _BROKEN_TEXT_RE.search(stimulus):
        issues.append("broken_stimulus_text")
    if _BROKEN_TEXT_RE.search(prompt):
        issues.append("broken_prompt_text")
    return issues


def compact_item(row: dict[str, Any]) -> dict[str, Any]:
    choices = row.get("choices_json") or []
    return {
        "id": row["id"],
        "band": row.get("band"),
        "sub_skill": row.get("sub_skill"),
        "stimulus_md": row.get("stimulus_md") or "",
        "prompt_md": row.get("prompt_md") or "",
        "choices": [
            {"key": c.get("key"), "text": c.get("text")}
            for c in choices
            if isinstance(c, dict)
        ],
        "correct_answer": row.get("correct_answer"),
    }


def review_batch_with_gemini(batch: list[dict[str, Any]], model: str) -> list[dict[str, Any]]:
    from google import genai
    from google.genai import types

    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        raise RuntimeError("Missing GEMINI_API_KEY / GOOGLE_API_KEY in environment.")
    client = genai.Client(api_key=api_key)
    prompt = (
        "Review each Digital SAT Words-in-Context item below. Check whether the saved "
        "correct_answer genuinely fits the passage tone, context, logic, and contrast, "
        "and whether another choice is clearly better or equally valid (ambiguous). "
        "Return ONLY a JSON array of flagged items (empty [] if all are solid), each with:\n"
        '{"id": "<id>", "saved_answer": "<A-D>", "suggested_answer": "<A-D or ambiguous>", "reason": "<1 concise sentence>"}\n\n'
        f"ITEMS:\n{json.dumps(batch, ensure_ascii=False)}"
    )
    resp = client.models.generate_content(
        model=model,
        contents=prompt,
        config=types.GenerateContentConfig(
            thinking_config=types.ThinkingConfig(thinking_level="MEDIUM"),
            response_mime_type="application/json",
        ),
    )
    parsed = json.loads(resp.text or "[]")
    return parsed if isinstance(parsed, list) else []


def main() -> int:
    parser = argparse.ArgumentParser(description="Pull and audit R&W words-in-context questions from Supabase.")
    parser.add_argument("--batch-size", type=int, default=20)
    parser.add_argument("--batch-dir", type=Path, default=None)
    parser.add_argument("--out", type=Path, default=Path("flagged_rw_vocab.json"))
    parser.add_argument("--model", default="gemini-2.5-pro")
    parser.add_argument("--skip-llm", action="store_true")
    args = parser.parse_args()

    rw_rows = fetch_rw_questions()
    filtered = [r for r in rw_rows if is_vocab_item(r)]
    structural_flags: list[dict[str, Any]] = []
    compact_items: list[dict[str, Any]] = []

    for row in filtered:
        issues = check_structure(row)
        if issues:
            structural_flags.append(
                {
                    "id": row["id"],
                    "source": "structural",
                    "saved_answer": row.get("correct_answer"),
                    "reason": "; ".join(issues),
                }
            )
        compact_items.append(compact_item(row))

    print(
        f"Pulled {len(rw_rows)} active R&W rows | Filtered {len(filtered)} vocab/fill-in-blank items | "
        f"Structural flags: {len(structural_flags)}"
    )

    if args.batch_dir is not None:
        args.batch_dir.mkdir(parents=True, exist_ok=True)
        for idx in range(0, len(compact_items), args.batch_size):
            chunk = compact_items[idx : idx + args.batch_size]
            batch_path = args.batch_dir / f"vocab_batch_{idx // args.batch_size + 1}.json"
            batch_path.write_text(json.dumps(chunk, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Wrote {(len(compact_items) + args.batch_size - 1) // args.batch_size} batch files to {args.batch_dir}")

    llm_flags: list[dict[str, Any]] = []
    if not args.skip_llm:
        for idx in range(0, len(compact_items), args.batch_size):
            chunk = compact_items[idx : idx + args.batch_size]
            for flag in review_batch_with_gemini(chunk, args.model):
                flag["source"] = "semantic_review"
                llm_flags.append(flag)

    report = {
        "total_rw_pulled": len(rw_rows),
        "total_filtered_vocab": len(filtered),
        "structural_flag_count": len(structural_flags),
        "semantic_flag_count": len(llm_flags),
        "flagged_items": [*structural_flags, *llm_flags],
    }
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Saved report to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
