"""CLI entry point for the zero-API-cost EasySAT offline content pipeline."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Sequence

from tools.content_pipeline.prompts import (
    build_author_prompt,
    build_blind_verifier_prompt,
)
from tools.content_pipeline.publisher import (
    create_admin_client,
    publish_drill_pack,
    publish_micro_lessons,
    publish_mock_pack,
    publish_seed_directory,
)
from tools.content_pipeline.validator import (
    normalize_question_text,
    validate_draft_batch,
)


def _extract_question_list(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict) and isinstance(payload.get("questions"), list):
        return payload["questions"]
    raise ValueError("Expected a JSON array of questions or an object with a 'questions' list.")


def _load_blind_answers(path: Path | None) -> dict[str, dict[str, Any]] | None:
    if path is None:
        return None
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, list):
        return {str(entry["id"]): entry for entry in raw if isinstance(entry, dict) and "id" in entry}
    raise ValueError("Expected blind_answers JSON object keyed by question id or list of objects.")


def _load_existing_prompts(path: Path | None) -> set[str] | None:
    if path is None:
        return None
    raw = json.loads(path.read_text(encoding="utf-8"))
    items = _extract_question_list(raw)
    return {
        normalize_question_text(str(item.get("stimulus_md", "")), str(item.get("prompt_md", "")))
        for item in items
        if isinstance(item, dict)
    }


def _write_or_print(text: str, out: Path | None) -> None:
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"Wrote output to {out}")
    else:
        print(text)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tools.content_pipeline",
        description="Zero-API-cost offline SAT content authoring, blind-verification, and Supabase publishing CLI.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_author = sub.add_parser("prompt-author", help="Generate a Gemini Pro authoring prompt.")
    p_author.add_argument("--pool", choices=["drill", "mock"], default="drill")
    p_author.add_argument("--section", choices=["rw", "math"], required=True)
    p_author.add_argument("--domain", required=True)
    p_author.add_argument("--sub-skill", required=True)
    p_author.add_argument("--band", type=int, required=True)
    p_author.add_argument("--format", dest="fmt", choices=["mcq", "spr"], default="mcq")
    p_author.add_argument("--count", type=int, default=5)
    p_author.add_argument("--out", type=Path, default=None)

    p_verify = sub.add_parser(
        "prompt-verify",
        help="Strip answers/explanations and emit a blind-verifier prompt.",
    )
    p_verify.add_argument("draft", type=Path, help="Path to draft questions JSON.")
    p_verify.add_argument("--out", type=Path, default=None)

    p_validate = sub.add_parser(
        "validate",
        help="Validate draft JSON against Pydantic schema, SPR rules, dedup, and optional blind answers.",
    )
    p_validate.add_argument("draft", type=Path, help="Path to draft questions JSON.")
    p_validate.add_argument("--blind-answers", type=Path, default=None)
    p_validate.add_argument("--existing", type=Path, default=None)
    p_validate.add_argument("--out", type=Path, default=None)

    p_publish = sub.add_parser("publish", help="Publish a validated pack JSON to Supabase.")
    p_publish.add_argument("pack", type=Path, help="Path to pack JSON.")
    p_publish.add_argument(
        "--kind",
        choices=["auto", "drills", "mock", "micro-lessons"],
        default="auto",
    )

    p_seed = sub.add_parser("seed", help="Publish all seed files from a directory to Supabase.")
    p_seed.add_argument("--dir", dest="seed_dir", type=Path, default=Path("content/seed"))

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "prompt-author":
        prompt = build_author_prompt(
            pool=args.pool,
            section=args.section,
            domain=args.domain,
            sub_skill=args.sub_skill,
            band=args.band,
            fmt=args.fmt,
            count=args.count,
        )
        _write_or_print(prompt, args.out)
        return 0

    if args.command == "prompt-verify":
        raw = json.loads(args.draft.read_text(encoding="utf-8"))
        items = _extract_question_list(raw)
        prompt = build_blind_verifier_prompt(items)
        _write_or_print(prompt, args.out)
        return 0

    if args.command == "validate":
        raw = json.loads(args.draft.read_text(encoding="utf-8"))
        items = _extract_question_list(raw)
        report = validate_draft_batch(
            items,
            existing_prompts=_load_existing_prompts(args.existing),
            blind_answers=_load_blind_answers(args.blind_answers),
        )
        print(f"Passed: {len(report.passed)} | Rejected: {len(report.rejected)}")
        for item_id, reasons in report.rejected:
            print(f"  REJECTED {item_id}: {'; '.join(reasons)}")
        if args.out is not None:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            serialized = [q.model_dump(mode="json") for q in report.passed]
            args.out.write_text(
                json.dumps(serialized, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        return 0 if not report.rejected else 1

    if args.command == "publish":
        client = create_admin_client()
        kind = args.kind
        if kind == "auto":
            payload = json.loads(args.pack.read_text(encoding="utf-8"))
            if isinstance(payload, dict) and "mock_exam" in payload:
                kind = "mock"
            elif (
                isinstance(payload, list)
                and payload
                and isinstance(payload[0], dict)
                and "rule_summary_md" in payload[0]
            ):
                kind = "micro-lessons"
            else:
                kind = "drills"

        if kind == "mock":
            result = publish_mock_pack(client, args.pack)
        elif kind == "micro-lessons":
            result = {"micro_lessons": publish_micro_lessons(client, args.pack)}
        else:
            result = {"questions": publish_drill_pack(client, args.pack)}
        print(json.dumps(result))
        return 0

    if args.command == "seed":
        client = create_admin_client()
        result = publish_seed_directory(client, args.seed_dir)
        print(json.dumps(result))
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
