"""Pydantic v2 domain and persistence models for EasySAT."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from easysat.taxonomy import BAND_ELO, DOMAINS, SUBSKILLS

_MCQ_KEYS = {"A", "B", "C", "D"}


def ensure_utc(dt: datetime | None) -> datetime:
    """Return a timezone-aware UTC datetime, defaulting to now when None."""
    if dt is None:
        return datetime.now(timezone.utc)
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def parse_utc(value: Any) -> datetime:
    """Parse an ISO timestamp string or datetime into a timezone-aware UTC datetime."""
    if isinstance(value, datetime):
        return ensure_utc(value)
    if isinstance(value, str):
        normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
        return ensure_utc(datetime.fromisoformat(normalized))
    return datetime.now(timezone.utc)


class Choice(BaseModel):
    """Single multiple-choice option with optional distractor diagnostics."""

    key: Literal["A", "B", "C", "D"]
    text: str
    trap_type: str | None = None
    why_wrong: str | None = None


class Question(BaseModel):
    """Canonical Digital SAT drill or mock-exam question."""

    id: str
    pool: Literal["drill", "mock"]
    section: Literal["rw", "math"]
    domain: str
    sub_skill: str
    band: int = Field(ge=1, le=7)
    format: Literal["mcq", "spr"]
    stimulus_md: str = ""
    svg_markup: str | None = None
    prompt_md: str
    choices: list[Choice] | None = None
    correct_answer: str
    accepted_spr_answers: list[str] | None = None
    explanation_core: str
    explanation_steps: str
    desmos_tip: str | None = None
    target_seconds: int = Field(gt=0)
    blueprint_tag: str
    status: Literal["active", "flagged", "retired"] = "active"
    created_at: datetime | None = None

    @property
    def band_elo(self) -> int:
        """Return the canonical Elo rating mapped from this question's band."""
        return BAND_ELO[self.band]

    @model_validator(mode="after")
    def _validate_question_invariants(self) -> Question:
        domain_spec = DOMAINS.get(self.domain)
        if domain_spec is None:
            raise ValueError(f"Unknown domain: {self.domain!r}")
        if domain_spec.section != self.section:
            raise ValueError(
                f"Domain {self.domain!r} belongs to section {domain_spec.section!r}, "
                f"not {self.section!r}"
            )

        subskill_spec = SUBSKILLS.get(self.sub_skill)
        if subskill_spec is None:
            raise ValueError(f"Unknown sub_skill: {self.sub_skill!r}")
        if subskill_spec.domain != self.domain or subskill_spec.section != self.section:
            raise ValueError(
                f"Sub-skill {self.sub_skill!r} belongs to ({subskill_spec.section!r}, "
                f"{subskill_spec.domain!r}), not ({self.section!r}, {self.domain!r})"
            )

        if not self.explanation_core.strip():
            raise ValueError("explanation_core must be non-empty")
        if not self.explanation_steps.strip():
            raise ValueError("explanation_steps must be non-empty")

        if self.format == "mcq":
            if self.choices is None or len(self.choices) != 4:
                raise ValueError("MCQ questions must define exactly 4 choices")
            keys = {choice.key for choice in self.choices}
            if keys != _MCQ_KEYS:
                raise ValueError("MCQ choices must have distinct keys A, B, C, D")
            if self.correct_answer not in _MCQ_KEYS:
                raise ValueError("MCQ correct_answer must be one of A, B, C, D")
            for choice in self.choices:
                if choice.key != self.correct_answer:
                    if not (choice.trap_type and choice.trap_type.strip()):
                        raise ValueError(
                            f"Distractor {choice.key} must include a non-empty trap_type"
                        )
                    if not (choice.why_wrong and choice.why_wrong.strip()):
                        raise ValueError(
                            f"Distractor {choice.key} must include a non-empty why_wrong"
                        )
        else:
            if self.section != "math":
                raise ValueError("SPR questions are only valid in the math section")
            if self.choices is not None:
                raise ValueError("SPR questions must have choices=None")
            if not self.accepted_spr_answers or any(
                not ans.strip() for ans in self.accepted_spr_answers
            ):
                raise ValueError(
                    "SPR questions must provide a non-empty accepted_spr_answers list of non-empty strings"
                )

        return self


class MicroLesson(BaseModel):
    """30-second micro-lesson tied to a canonical sub-skill."""

    sub_skill: str
    title: str
    rule_summary_md: str
    worked_example_md: str
    common_trap_md: str

    @field_validator("sub_skill")
    @classmethod
    def _validate_sub_skill(cls, value: str) -> str:
        if value not in SUBSKILLS:
            raise ValueError(f"Unknown sub_skill: {value!r}")
        return value


class SkillState(BaseModel):
    """Per-user adaptive Elo rating and uncertainty state for one sub-skill."""

    user_id: str
    sub_skill: str
    rating: float = 1250.0
    rd: float = 250.0
    attempts_count: int = 0
    recent_misses_streak: int = 0
    avg_time_ratio: float = 1.0
    updated_at: datetime


class ReviewItem(BaseModel):
    """Leitner spaced-review queue entry for a missed question."""

    id: str
    user_id: str
    question_id: str
    sub_skill: str
    band: int
    interval_days: int = 1
    due_at: datetime
    repetitions: int = 0
    status: Literal["due", "graduated"] = "due"


class MockExam(BaseModel):
    """Published 2-module adaptive mock exam blueprint."""

    id: str
    slug: str
    title: str
    description: str = ""
    rw_module_minutes: int = 32
    math_module_minutes: int = 35
    sort_order: int = 0
    is_published: bool = True


class MockExamItem(BaseModel):
    """Ordered question slot inside a mock exam module."""

    mock_exam_id: str
    section: Literal["rw", "math"]
    module_key: Literal["m1", "m2_easy", "m2_hard"]
    position: int
    question_id: str


class MockAttempt(BaseModel):
    """Persisted timed mock-exam attempt state."""

    id: str
    user_id: str
    mock_exam_id: str
    is_retake: bool = False
    status: Literal["in_progress", "completed", "abandoned"] = "in_progress"
    current_stage: Literal["rw_m1", "rw_m2", "break", "math_m1", "math_m2", "done"] = "rw_m1"
    stage_started_at: datetime | None = None
    draft_answers_json: dict[str, dict] = Field(default_factory=dict)
    rw_route: Literal["easy", "hard"] | None = None
    math_route: Literal["easy", "hard"] | None = None
    rw_score: int | None = None
    math_score: int | None = None
    total_score: int | None = None
    started_at: datetime
    completed_at: datetime | None = None


class ScoreEstimate(BaseModel):
    """Estimated 400-1600 SAT score breakdown and unlock/cap diagnostics."""

    unlocked: bool
    rw_score: int | None = None
    math_score: int | None = None
    total_score: int | None = None
    rw_uncertainty: int | None = None
    math_uncertainty: int | None = None
    total_uncertainty: int | None = None
    rw_capped: bool = False
    math_capped: bool = False
    remaining_rw_to_unlock: int = 0
    remaining_math_to_unlock: int = 0


class BluebookLog(BaseModel):
    """User-logged official College Board Bluebook practice test result."""

    id: str | None = None
    user_id: str
    test_name: str
    rw_score: int = Field(ge=200, le=800)
    math_score: int = Field(ge=200, le=800)
    weak_domains: list[str] = Field(default_factory=list)
    notes: str = ""
    taken_at: datetime
