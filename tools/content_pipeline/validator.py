"""Offline schema, SPR, length, duplicate, and blind-verifier validation."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any
import uuid

from pydantic import ValidationError

from easysat.models import Question
from easysat.spr import is_spr_correct, parse_spr
from easysat.taxonomy import TRAP_TYPES

MAX_EXPLANATION_CORE_CHARS = 280


@dataclass
class ValidationReport:
    """Result of validating a draft question batch."""

    passed: list[Question]
    rejected: list[tuple[str, list[str]]]


def normalize_question_text(stimulus_md: str, prompt_md: str) -> str:
    """Normalize stimulus + prompt text for case- and whitespace-insensitive duplicate checks."""
    combined = f"{stimulus_md or ''} {prompt_md or ''}"
    return re.sub(r"\s+", " ", combined).strip().lower()


def _format_pydantic_errors(exc: ValidationError) -> list[str]:
    reasons: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(part) for part in err.get("loc", ()))
        msg = err.get("msg", "validation error")
        reasons.append(f"{loc}: {msg}" if loc else msg)
    return reasons or [str(exc)]


def validate_draft_batch(
    draft_items: list[dict[str, Any]],
    existing_prompts: set[str] | None = None,
    blind_answers: dict[str, dict[str, Any]] | None = None,
) -> ValidationReport:
    """Validate draft question dicts against schema, SPR, brevity, dedup, and blind checks."""
    passed: list[Question] = []
    rejected: list[tuple[str, list[str]]] = []

    seen_prompts: set[str] = set(existing_prompts) if existing_prompts else set()
    seen_ids: set[str] = set()

    for idx, raw_item in enumerate(draft_items):
        item_id = (
            str(raw_item.get("id") or f"index:{idx}")
            if isinstance(raw_item, dict)
            else f"index:{idx}"
        )

        try:
            question = Question.model_validate(raw_item)
        except ValidationError as exc:
            rejected.append((item_id, _format_pydantic_errors(exc)))
            continue

        reasons: list[str] = []

        try:
            parsed_uuid = uuid.UUID(question.id)
            if parsed_uuid.version != 4:
                reasons.append(f"Question id {question.id!r} must be a UUIDv4")
        except ValueError:
            reasons.append(f"Question id {question.id!r} is not a valid UUID")

        if question.format == "mcq":
            for choice in question.choices:
                if choice.trap_type and choice.trap_type not in TRAP_TYPES:
                    reasons.append(
                        f"Choice {choice.key} has unknown trap_type {choice.trap_type!r}"
                    )

        if len(question.explanation_core.strip()) > MAX_EXPLANATION_CORE_CHARS:
            reasons.append(
                f"explanation_core exceeds {MAX_EXPLANATION_CORE_CHARS} characters "
                f"({len(question.explanation_core.strip())} chars)"
            )

        if question.format == "spr":
            for ans in question.accepted_spr_answers or []:
                spr_res = parse_spr(ans)
                if not spr_res.valid:
                    reasons.append(f"Invalid accepted SPR answer {ans!r}: {spr_res.error}")

            corr_res = parse_spr(question.correct_answer)
            if not corr_res.valid:
                reasons.append(
                    f"Invalid SPR correct_answer {question.correct_answer!r}: {corr_res.error}"
                )
            elif question.accepted_spr_answers and not is_spr_correct(
                question.correct_answer, question.accepted_spr_answers
            ):
                reasons.append(
                    f"SPR correct_answer {question.correct_answer!r} does not match accepted_spr_answers"
                )

        if question.id in seen_ids:
            reasons.append(f"Duplicate question id {question.id!r} within batch")
        seen_ids.add(question.id)

        norm_text = normalize_question_text(question.stimulus_md, question.prompt_md)
        if norm_text in seen_prompts:
            reasons.append("Duplicate question text (matches existing or earlier batch item)")
        seen_prompts.add(norm_text)

        if blind_answers is not None:
            blind_entry = blind_answers.get(question.id)
            if blind_entry is None:
                reasons.append("Missing entry in blind_answers")
            elif not isinstance(blind_entry, dict):
                reasons.append("Malformed entry in blind_answers (expected dict)")
            elif bool(blind_entry.get("ambiguous")) is True:
                reasons.append("Flagged as ambiguous by blind verifier")
            else:
                blind_ans = str(blind_entry.get("answer", "")).strip()
                if not blind_ans:
                    reasons.append("Empty answer from blind verifier")
                elif question.format == "mcq":
                    if blind_ans.upper() != question.correct_answer.strip().upper():
                        reasons.append(
                            f"Blind verifier answered {blind_ans!r}, "
                            f"expected {question.correct_answer!r}"
                        )
                else:
                    accepted = question.accepted_spr_answers or [question.correct_answer]
                    if not is_spr_correct(blind_ans, accepted):
                        reasons.append(
                            f"Blind verifier SPR answer {blind_ans!r} "
                            f"not equivalent to {accepted!r}"
                        )

        if reasons:
            rejected.append((question.id, reasons))
        else:
            passed.append(question)

    return ValidationReport(passed=passed, rejected=rejected)
