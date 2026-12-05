# EasySAT MVP Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build EasySAT, a public Streamlit + Supabase Digital SAT adaptive prep web app (1000 to 1500+) with required email/password auth, a 16-question adaptive baseline diagnostic, mistake-targeted drills with 30-second micro-lessons, 400–1600 score estimation, isolated 2-module timed mock exams with anti-memorization guardrails, an Official Bluebook Companion Tracker, and a zero-API-cost Gemini Pro offline content CLI.

**Architecture:** Pure-Python domain modules (`taxonomy`, `models`, `spr`, `rating`, `selector`, `mock_engine`, `legal`) hold all SAT logic independently of UI and database calls so every rule is fast and unit-tested. A single Supabase boundary (`easysat/db.py` + Postgres RLS + two triggers + one Deno `delete-account` Edge Function) handles persistence and email/password auth for ephemeral Streamlit Community Cloud hosting. Streamlit views (`easysat/ui/*`) and a local-only content CLI (`tools/content_pipeline/`) sit thinly on top of these modules.

**Tech Stack:** Python 3.11+, Streamlit (`>=1.40` for `st.navigation`, `st.fragment`, `AppTest`), `supabase` (`supabase-py` v2), Pydantic v2, `python-dotenv`, `pytest`, Supabase Postgres + Auth + Edge Functions (Deno/TypeScript).

**Spec:** `docs/superpowers/specs/2026-12-05-easysat-design.md`

## Global Constraints

- Hosting is Streamlit Community Cloud (ephemeral disk): zero local SQLite or local file persistence for user data; all user state lives in Supabase Postgres via `st.secrets`.
- Auth uses Supabase Auth (Email + Password) exclusively; EasySAT Python code must never store, cache, or log plaintext passwords, and Streamlit uses only the `anon` key + per-session user JWT (never `service_role`).
- Zero runtime LLM API calls or paid LLM SDK dependencies in the Streamlit app or v1 offline CLI.
- Copyright boundary: zero verbatim College Board Bluebook passages or questions anywhere in the repo or seed files; include the mandatory College Board trademark disclaimer in Terms of Service.
- Streamlit rerun safety: compute drill elapsed seconds and mock remaining time exclusively from UTC timestamps (`shown_at`, `stage_started_at`), never Python `time.sleep` loops.
- Pool isolation invariant: `pool = 'drill'` items and `pool = 'mock'` items must never cross over.
- Data minimization & compliance: collect only email and study activity; enforce 13+ age gate + ToS/Privacy Policy checkbox on signup; use generic login error copy (`"Invalid email or password"`).

## Review Focus

1. **Malformed or out-of-spec SPR inputs** (`"1/0"`, `"1 1/2"`, `"+5"`, `"0.333333"` > 5 chars, `"-123456"` > 6 chars, `"abc"`) must return a clean inline format error instead of crashing or silently counting as a wrong math concept. *(Pinned in Task 2: `test_spr.py`)*
2. **AFK drill tabs and expired mock clocks** (3-hour drill tab or submitting a mock module after UTC expiry) must cap drill time at `600s` and lock expired mock modules on saved answers without allowing post-expiry edits. *(Pinned in Tasks 2 & 4: `test_rating.py`, `test_mock_engine.py`)*
3. **Zero-attempt sub-skills and Band 1–3 cap recovery** must prevent untouched sub-skills from dragging a high scorer toward `1250`, and must inject Band 2–3 recovery items when a user is capped below `650` so they can clear the cap. *(Pinned in Tasks 2 & 3: `test_rating.py`, `test_selector.py`)*
4. **Email-confirmed signup, mock retake isolation, and drill-pool exhaustion** must auto-create `profiles` via Postgres trigger before first login, block `is_retake=True` mocks from changing Elo/trends/readiness, and never spill `pool='mock'` into drills even when the drill pool is empty. *(Pinned in Tasks 3, 4 & 5: `test_selector.py`, `test_mock_engine.py`, `test_db.py`)*
5. **Blind-verifier answer leaks and unsafe user-text rendering** must never include `correct_answer`, `why_wrong`, or `explanation_*` in `prompt-verify` output, and must escape user-entered notes/flags while keeping stimulus HTML/SVG strictly sanitized. *(Pinned in Tasks 6 & 8: `test_content_pipeline.py`, `test_app_flows.py`)*

---

## File Map

- Config & root: `pyproject.toml`, `requirements.txt`, `.gitignore`, `.env.example`, `.streamlit/config.toml`, `.streamlit/secrets.toml.example`, `app.py`, `README.md`
- Domain core (`easysat/`): `taxonomy.py`, `models.py`, `spr.py`, `rating.py`, `selector.py`, `mock_engine.py`, `db.py`, `legal.py`
- Streamlit views (`easysat/ui/`): `styles.py`, `auth_view.py`, `diagnostic_view.py`, `dashboard_view.py`, `drill_view.py`, `mock_view.py`, `settings_view.py`
- Supabase infra (`supabase/`): `migrations/0001_initial_schema.sql`, `functions/delete-account/index.ts`
- Offline CLI (`tools/content_pipeline/`): `__main__.py`, `prompts.py`, `validator.py`, `publisher.py`
- Seed bank (`content/seed/`): `micro_lessons.json`, `starter_drills.json`, `smoke_mock.json`
- Tests (`tests/`): `test_taxonomy_models.py`, `test_spr.py`, `test_rating.py`, `test_selector.py`, `test_mock_engine.py`, `test_db.py`, `test_content_pipeline.py`, `test_seed_integrity.py`, `test_app_flows.py`

---

### Task 1: Project Scaffolding, Canonical Taxonomy, and Data Models

**Files:**
- Create: `pyproject.toml`, `requirements.txt`, `.gitignore`, `.env.example`, `.streamlit/config.toml`, `.streamlit/secrets.toml.example`
- Create: `easysat/__init__.py`, `easysat/taxonomy.py`, `easysat/models.py`
- Test: `tests/test_taxonomy_models.py`

**Interfaces:**
- Consumes: none
- Produces:
  - `easysat.taxonomy`: `SECTIONS`, `DOMAINS` (`dict[str, DomainSpec]`), `SUBSKILLS` (`dict[str, SubskillSpec]` — 11 R&W + 19 Math = 30 entries), `BAND_ELO: dict[int, int]` (`1:900 .. 7:1800`), `ERROR_REASONS: tuple[str, ...]`, `TRAP_TYPES: tuple[str, ...]`, `subskills_for_section(section: str) -> list[str]`, `domain_for_subskill(sub_skill: str) -> str`, `subskill_blueprint_weight(sub_skill: str) -> float`
  - `easysat.models`: Pydantic v2 models `Choice`, `Question`, `MicroLesson`, `SkillState`, `ReviewItem`, `AttemptRecord`, `MockExam`, `MockExamItem`, `MockAttempt`, `ScoreEstimate`, `BluebookLog`

- [ ] **Step 1: Scaffold project metadata and config templates**

Create:
- `pyproject.toml` requiring Python `>=3.11`, runtime dependencies `streamlit>=1.40,<2`, `supabase>=2.10,<3`, `pydantic>=2.9,<3`, `python-dotenv>=1.0,<2`, and optional `[dev]` extra `pytest>=8.3`.
- `requirements.txt` matching the runtime pins for Streamlit Community Cloud.
- `.gitignore` ignoring `.env`, `.streamlit/secrets.toml`, `__pycache__/`, `.pytest_cache/`, `.venv/`, `content/drafts/`, `content/verified/`.
- `.streamlit/config.toml` setting clean light theme colors (high-contrast navy/slate exam palette) and `gatherUsageStats = false`.
- `.env.example` (`SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`) and `.streamlit/secrets.toml.example` (`SUPABASE_URL`, `SUPABASE_ANON_KEY`, `APP_URL`).

- [ ] **Step 2: Write failing taxonomy and model tests in `tests/test_taxonomy_models.py`**

```python
import pytest
from pydantic import ValidationError
from easysat.taxonomy import (
    BAND_ELO, DOMAINS, SUBSKILLS,
    subskill_blueprint_weight, subskills_for_section,
)
from easysat.models import Choice, Question

def test_canonical_taxonomy_counts_and_weights():
    assert len(DOMAINS) == 8
    assert len(SUBSKILLS) == 30
    assert len(subskills_for_section("rw")) == 11
    assert len(subskills_for_section("math")) == 19
    assert sum(subskill_blueprint_weight(s) for s in subskills_for_section("rw")) == pytest.approx(1.0)
    assert sum(subskill_blueprint_weight(s) for s in subskills_for_section("math")) == pytest.approx(1.0)
    assert BAND_ELO == {1: 900, 2: 1050, 3: 1200, 4: 1350, 5: 1500, 6: 1650, 7: 1800}

def test_question_validates_mcq_and_rejects_mismatched_domain():
    choices = [
        Choice(key="A", text="1", trap_type=None, why_wrong=None),
        Choice(key="B", text="2", trap_type="sign_error", why_wrong="Dropped negative."),
        Choice(key="C", text="3", trap_type="solved_wrong_target", why_wrong="Solved for x."),
        Choice(key="D", text="4", trap_type="arithmetic", why_wrong="Added instead of subtracted."),
    ]
    q = Question(
        id="00000000-0000-0000-0000-000000000001",
        pool="drill", section="math", domain="algebra", sub_skill="linear_eq_one_var",
        band=3, format="mcq", stimulus_md="", prompt_md="Solve $2x = 2$.",
        choices=choices, correct_answer="A",
        explanation_core="Divide both sides by 2.",
        explanation_steps="1. $2x = 2$\n2. $x = 1$.",
        target_seconds=45, blueprint_tag="alg-lin-1",
    )
    assert q.band_elo == 1200

    with pytest.raises(ValidationError):
        Question(**{**q.model_dump(), "domain": "craft_and_structure"})

def test_question_requires_why_wrong_on_every_distractor_and_spr_answers_for_spr():
    bad_choices = [
        Choice(key="A", text="1", trap_type=None, why_wrong=None),
        Choice(key="B", text="2", trap_type=None, why_wrong=None),
        Choice(key="C", text="3", trap_type="t", why_wrong="No."),
        Choice(key="D", text="4", trap_type="t", why_wrong="No."),
    ]
    with pytest.raises(ValidationError):
        Question(
            id="00000000-0000-0000-0000-000000000002",
            pool="drill", section="math", domain="algebra", sub_skill="linear_eq_one_var",
            band=3, format="mcq", stimulus_md="", prompt_md="x?",
            choices=bad_choices, correct_answer="A",
            explanation_core="Core.", explanation_steps="Steps.", target_seconds=45, blueprint_tag="t",
        )
    with pytest.raises(ValidationError):
        Question(
            id="00000000-0000-0000-0000-000000000003",
            pool="drill", section="math", domain="algebra", sub_skill="linear_eq_one_var",
            band=3, format="spr", stimulus_md="", prompt_md="x?",
            choices=None, correct_answer="5", accepted_spr_answers=None,
            explanation_core="Core.", explanation_steps="Steps.", target_seconds=45, blueprint_tag="t",
        )
```

- [ ] **Step 3: Run test to verify failure**

Run: `pytest tests/test_taxonomy_models.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'easysat'`)

- [ ] **Step 4: Implement `easysat/taxonomy.py` and `easysat/models.py`**

- In `easysat/taxonomy.py`: define exact 8 domains with blueprint weights (R&W: `craft_and_structure=0.28`, `information_and_ideas=0.26`, `standard_english_conventions=0.26`, `expression_of_ideas=0.20`; Math: `algebra=0.35`, `advanced_math=0.35`, `problem_solving_data_analysis=0.15`, `geometry_trigonometry=0.15`) and all 30 canonical sub-skill slugs from Spec Section 6.1, dividing each domain's weight evenly across its sub-skills. Include `BAND_ELO`, `ERROR_REASONS` (`"misread"`, `"trap_choice"`, `"time_pressure"`, `"concept_gap"`, `"missed_desmos"`), and `TRAP_TYPES`.
- In `easysat/models.py`: define all Pydantic v2 models. `Question` model validator must enforce: `(section, domain, sub_skill)` match `taxonomy`, `band` in `1..7`, `pool` in `("drill", "mock")`, `mcq` has exactly 4 choices (`A,B,C,D`) where `correct_answer` is in `A..D` and all 3 distractors have non-empty `trap_type` and `why_wrong`, `spr` is Math-only with non-empty `accepted_spr_answers`, and `explanation_core`/`explanation_steps` are non-empty. Add `@property def band_elo(self) -> int`.

- [ ] **Step 5: Run tests to verify pass**

Run: `pytest tests/test_taxonomy_models.py -v`
Expected: PASS (3 passed)

- [ ] **Step 6: Commit**

```bash
git add pyproject.toml requirements.txt .gitignore .env.example .streamlit easysat/__init__.py easysat/taxonomy.py easysat/models.py tests/test_taxonomy_models.py
git commit -m "feat: scaffold project, canonical DSAT taxonomy, and core models"
```

---

### Task 2: DSAT SPR Parser and Adaptive Rating / Score Estimator Engine

**Files:**
- Create: `easysat/spr.py`, `easysat/rating.py`
- Test: `tests/test_spr.py`, `tests/test_rating.py`

**Interfaces:**
- Consumes: `easysat.taxonomy` (`BAND_ELO`, `subskills_for_section`, `subskill_blueprint_weight`), `easysat.models` (`SkillState`, `ScoreEstimate`)
- Produces:
  - `easysat.spr`: `SPRParseResult` (`valid: bool`, `value: float | None`, `normalized: str | None`, `error: str | None`), `parse_spr(raw: str) -> SPRParseResult`, `is_spr_correct(raw: str, accepted_answers: list[str], tol: float = 1e-4) -> bool`
  - `easysat.rating`:
    - `clamp_elapsed_seconds(seconds: float) -> int` (caps `[0, 600]`)
    - `expected_score(user_rating: float, item_rating: float) -> float`
    - `update_skill_state(state: SkillState, band: int, is_correct: bool, elapsed_seconds: int, target_seconds: int, now: datetime, k_multiplier: float = 1.0) -> SkillState`
    - `seed_section_skills_from_diagnostic(user_id: str, section: str, results: list[tuple[str, int, bool, int, int]], now: datetime) -> list[SkillState]` (tuple: `(sub_skill, band, is_correct, elapsed_seconds, target_seconds)`)
    - `estimate_scores(skills: dict[str, SkillState], recent_band13_by_section: dict[str, list[bool]], total_rw_attempts: int, total_math_attempts: int) -> ScoreEstimate`

- [ ] **Step 1: Write failing SPR and rating tests in `tests/test_spr.py` and `tests/test_rating.py`**

In `tests/test_spr.py` (covers **Review Focus #1**):
```python
import pytest
from easysat.spr import is_spr_correct, parse_spr

@pytest.mark.parametrize("raw,expected", [
    ("3/4", 0.75), ("0.75", 0.75), (".75", 0.75), ("-1.5", -1.5),
    ("-12345", -12345.0), (" 42 ", 42.0), ("6/8", 0.75),
])
def test_parse_spr_valid_inputs(raw, expected):
    res = parse_spr(raw)
    assert res.valid is True
    assert res.value == pytest.approx(expected)

@pytest.mark.parametrize("raw", [
    "", "   ", "1/0", "1 1/2", "+5", "0.333333", "-123456", "abc", "1/2/3", "--2",
])
def test_parse_spr_rejects_malformed_and_overlength_inputs(raw):
    res = parse_spr(raw)
    assert res.valid is False
    assert res.error is not None

def test_spr_equivalence_matching():
    assert is_spr_correct("3/4", ["0.75"]) is True
    assert is_spr_correct(".6667", ["2/3"]) is True
    assert is_spr_correct("1/0", ["0"]) is False
```

In `tests/test_rating.py` (covers **Review Focus #2 and #3**):
```python
from datetime import datetime, timedelta, timezone
from easysat.models import SkillState
from easysat.rating import (
    clamp_elapsed_seconds, estimate_scores,
    seed_section_skills_from_diagnostic, update_skill_state,
)
from easysat.taxonomy import subskills_for_section

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)

def test_afk_elapsed_time_capped_at_600s():
    assert clamp_elapsed_seconds(10_800) == 600
    assert clamp_elapsed_seconds(-5) == 0

def test_slow_correct_and_band13_penalty_and_inactivity_drift():
    base = SkillState(user_id="u1", sub_skill="linear_eq_one_var", rating=1300.0, rd=200.0, updated_at=NOW)
    fast = update_skill_state(base, band=4, is_correct=True, elapsed_seconds=40, target_seconds=60, now=NOW)
    slow = update_skill_state(base, band=4, is_correct=True, elapsed_seconds=150, target_seconds=60, now=NOW)
    assert fast.rating > slow.rating
    assert fast.rd == 180.0

    miss_b2 = update_skill_state(base, band=2, is_correct=False, elapsed_seconds=30, target_seconds=60, now=NOW)
    miss_b4 = update_skill_state(base, band=4, is_correct=False, elapsed_seconds=30, target_seconds=60, now=NOW)
    assert (base.rating - miss_b2.rating) > (base.rating - miss_b4.rating)

    stale = SkillState(user_id="u1", sub_skill="linear_eq_one_var", rating=1400.0, rd=100.0, updated_at=NOW - timedelta(days=28))
    after = update_skill_state(stale, band=5, is_correct=True, elapsed_seconds=50, target_seconds=60, now=NOW)
    assert after.rd > 90.0  # inactivity drift applied before 0.90 decay

def test_diagnostic_seeding_brackets_1000_vs_1500_students():
    rw_subs = subskills_for_section("rw")[:8]
    ace = [(rw_subs[i], min(7, 4 + i), True, 45, 70) for i in range(8)]
    ace_states = seed_section_skills_from_diagnostic("u1", "rw", ace, NOW)
    assert len(ace_states) == 11
    assert min(s.rating for s in ace_states) >= 1650.0
    assert any(s.rd == 200.0 for s in ace_states) and any(s.rd == 175.0 for s in ace_states)

    struggle = [(rw_subs[i], max(1, 4 - i), False if i % 3 != 0 else True, 60, 70) for i in range(8)]
    low_states = seed_section_skills_from_diagnostic("u1", "rw", struggle, NOW)
    assert max(s.rating for s in low_states) <= 1150.0

def test_score_estimator_unlock_inheritance_and_band13_cap():
    locked = estimate_scores({}, {"rw": [], "math": []}, total_rw_attempts=5, total_math_attempts=6)
    assert locked.unlocked is False

    # Partial skills (only 3 tested at 1700) must NOT be dragged down by untouched 1250 defaults
    skills = {
        s: SkillState(user_id="u1", sub_skill=s, rating=1700.0, rd=120.0, attempts_count=3, updated_at=NOW)
        for s in subskills_for_section("rw")[:3] + subskills_for_section("math")[:3]
    }
    est = estimate_scores(skills, {"rw": [True]*6, "math": [True]*6}, total_rw_attempts=9, total_math_attempts=9)
    assert est.unlocked is True
    assert est.rw_score >= 750 and est.math_score >= 750
    assert est.rw_capped is False

    # Band 1-3 accuracy < 75% (with >=5 attempts) caps section toward <= 650
    capped = estimate_scores(skills, {"rw": [True, False, False, True, False, True], "math": [True]*6}, 9, 9)
    assert capped.rw_capped is True
    assert capped.rw_score <= 650
```

- [ ] **Step 2: Run tests to verify failure**

Run: `pytest tests/test_spr.py tests/test_rating.py -v`
Expected: FAIL (`ModuleNotFoundError`)

- [ ] **Step 3: Implement `easysat/spr.py` and `easysat/rating.py`**

- `easysat/spr.py`: strip whitespace; reject empty, leading `+`, spaces inside string (rejects mixed numbers like `1 1/2`), >5 chars if non-negative or >6 chars if negative; parse integer, decimal, or `a/b` via `fractions.Fraction` (catching `ZeroDivisionError`/`ValueError`); compare floats within `tol = 1e-4`.
- `easysat/rating.py`: implement exact formulas from Spec Sections 6.2 & 6.4:
  - Diagnostic seeding: iterate section results starting at `placement = 1250.0` with `K_diag = 150.0` (clamped `[850, 1800]`), then seed all section sub-skills to `placement` (`rd = 200.0` untouched; `rd = 175.0` and `placement + 40` on hit / `placement - 40` on miss for tested sub-skills).
  - Ongoing update: add inactivity drift `+5 * ((days - 14) / 7)` capped at `180.0` when `days > 14`; apply `K = max(24.0, rd * 0.35) * k_multiplier`, `S = 0.0 | 0.75 | 1.0`, `1.25×` negative delta on `band <= 3`, clamp `[800, 1900]`, decay `rd = max(55.0, rd * 0.90)`, update `recent_misses_streak`, `attempts_count`, and rolling `avg_time_ratio` using `clamp_elapsed_seconds`.
  - Score estimator: unlock iff `total_rw_attempts >= 6 and total_math_attempts >= 6 and (total_rw_attempts + total_math_attempts) >= 12`; untouched sub-skills inherit mean of attempted sub-skills in that section (or `1250.0` if none); piecewise linear anchors `(850:375, 900:400, 1100:500, 1300:600, 1500:700, 1650:750, 1800:800)` clamped `[200, 800]` rounded to nearest 10; Band 1–3 reliability cap when `len(recent) >= 5` and accuracy `< 0.75` (`cap = round_10(620 + 30 * (acc / 0.75))`, clamped `<= 650`); uncertainty `±[20, 100]` per section derived from mean `rd` + domain coverage fraction, rounded to nearest 10.

- [ ] **Step 4: Run tests to verify pass**

Run: `pytest tests/test_spr.py tests/test_rating.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add easysat/spr.py easysat/rating.py tests/test_spr.py tests/test_rating.py
git commit -m "feat: add DSAT SPR parser, diagnostic placement, Elo updater, and score estimator"
```

---

### Task 3: Adaptive Drill Selector and Leitner Spaced-Review Engine

**Files:**
- Create: `easysat/selector.py`
- Test: `tests/test_selector.py`

**Interfaces:**
- Consumes: `easysat.taxonomy` (`BAND_ELO`, `DOMAINS`, `subskill_blueprint_weight`, `subskills_for_section`), `easysat.models` (`Question`, `SkillState`, `ReviewItem`)
- Produces:
  - `easysat.selector`:
    - `SelectionResult` (`question: Question | None`, `reason: str`, `exhausted_pool: bool`, `review_item_id: str | None`)
    - `update_review_item(existing: ReviewItem | None, user_id: str, question: Question, is_correct: bool, now: datetime) -> ReviewItem | None`
    - `select_next_drill(questions: list[Question], skills: dict[str, SkillState], review_queue: list[ReviewItem], recent_attempts: dict[str, datetime], target_score: int, session_index: int, now: datetime, section_filter: str | None = None, subskill_filter: str | None = None, band13_capped_sections: set[str] | None = None) -> SelectionResult`
    - `select_next_diagnostic(questions: list[Question], completed_ids: set[str], section: str, covered_domains: list[str], target_band: int) -> Question | None`

- [ ] **Step 1: Write failing selector tests in `tests/test_selector.py`**

Cover Leitner intervals (`1d -> 4d -> 10d -> graduated`, miss resets `1d`), strict `pool == 'drill'` isolation even when drill pool is empty (**Review Focus #4**), 14-day exclusion + `exhausted_pool=True` oldest fallback, unseen isomorphic preference on review (vs ≥48h direct resurface), weakness targeting at `rating + 50`, Band 2–3 recovery injection when `band13_capped_sections` contains the section (**Review Focus #3**), and diagnostic domain coverage.

```python
from datetime import datetime, timedelta, timezone
from easysat.models import Choice, Question, ReviewItem, SkillState
from easysat.selector import select_next_diagnostic, select_next_drill, update_review_item

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)

def _q(qid, pool="drill", section="math", domain="algebra", sub="linear_eq_one_var", band=4, status="active"):
    choices = [
        Choice(key="A", text="1", trap_type=None, why_wrong=None),
        Choice(key="B", text="2", trap_type="t", why_wrong="w"),
        Choice(key="C", text="3", trap_type="t", why_wrong="w"),
        Choice(key="D", text="4", trap_type="t", why_wrong="w"),
    ]
    return Question(
        id=qid, pool=pool, section=section, domain=domain, sub_skill=sub, band=band,
        format="mcq", stimulus_md="", prompt_md=f"Q {qid}", choices=choices,
        correct_answer="A", explanation_core="c", explanation_steps="s",
        target_seconds=60, blueprint_tag="bp", status=status,
    )

def test_leitner_progression_and_reset():
    q = _q("q1")
    r0 = update_review_item(None, "u1", q, is_correct=False, now=NOW)
    assert r0.interval_days == 1 and r0.repetitions == 0 and r0.status == "due"
    r1 = update_review_item(r0, "u1", q, is_correct=True, now=NOW + timedelta(days=1))
    assert r1.interval_days == 4 and r1.repetitions == 1
    r2 = update_review_item(r1, "u1", q, is_correct=True, now=NOW + timedelta(days=5))
    assert r2.interval_days == 10 and r2.repetitions == 2
    r3 = update_review_item(r2, "u1", q, is_correct=True, now=NOW + timedelta(days=15))
    assert r3.status == "graduated"
    reset = update_review_item(r2, "u1", q, is_correct=False, now=NOW + timedelta(days=6))
    assert reset.interval_days == 1 and reset.repetitions == 0 and reset.status == "due"

def test_never_leaks_mock_pool_even_when_drill_pool_empty():
    mock_only = [_q("m1", pool="mock"), _q("d_retired", pool="drill", status="retired")]
    res = select_next_drill(mock_only, {}, [], {}, 1500, 0, NOW)
    assert res.question is None

def test_prefers_isomorphic_review_and_falls_back_after_48h():
    q_missed = _q("q1", band=5)
    q_iso = _q("q2", band=5)
    due = ReviewItem(id="r1", user_id="u1", question_id="q1", sub_skill="linear_eq_one_var", band=5, interval_days=1, due_at=NOW - timedelta(hours=1), repetitions=0, status="due")
    res = select_next_drill([q_missed, q_iso], {}, [due], {"q1": NOW - timedelta(days=1)}, 1500, 0, NOW)
    assert res.question.id == "q2" and res.review_item_id == "r1"

    res_48h = select_next_drill([q_missed], {}, [due], {"q1": NOW - timedelta(hours=50)}, 1500, 0, NOW)
    assert res_48h.question.id == "q1"

def test_band13_cap_injects_band23_recovery_drill():
    qs = [_q("q_hard", band=6), _q("q_rec", band=2)]
    skills = {"linear_eq_one_var": SkillState(user_id="u1", sub_skill="linear_eq_one_var", rating=1600.0, rd=80.0, attempts_count=10, updated_at=NOW)}
    res = select_next_drill(qs, skills, [], {}, 1500, session_index=5, now=NOW, band13_capped_sections={"math"})
    assert res.question.id == "q_rec" and res.reason == "band13_recovery"
```

- [ ] **Step 2: Run test to verify failure**

Run: `pytest tests/test_selector.py -v`
Expected: FAIL (`ModuleNotFoundError`)

- [ ] **Step 3: Implement `easysat/selector.py`**

- Enforce `q.pool == "drill" and q.status == "active"` before any scoring.
- Deterministic bucket cycle per `session_index % 20`: indices `{0, 3, 6, 9, 12, 15, 18}` (7/20 = 35%) → due spaced review if any due item exists; indices `{5, 13, 19}` (3/20 = 15%) → Band 2–3 recovery if section is in `band13_capped_sections`, else stretch / highest-`rd` breadth; remaining 10 slots (50%) → top-3 weakness priority (`domain_blueprint_weight * max(0, target_elo - rating) + rd * 0.25`) selecting closest `band_elo` to `rating + 50`. Fallback cleanly to next non-empty bucket, and if 14-day exclusion empties candidates, pick oldest seen `drill` item with `exhausted_pool=True`.
- `select_next_diagnostic`: prefers domains in `section` not yet in `covered_domains` (ensuring all 4 domains covered across 8 items), picking closest Band to `target_band` among `pool == "drill"` and `status == "active"`.

- [ ] **Step 4: Run tests to verify pass**

Run: `pytest tests/test_selector.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add easysat/selector.py tests/test_selector.py
git commit -m "feat: add adaptive drill selector, Leitner review queue, and diagnostic picker"
```

---

### Task 4: Timed 2-Module MST Mock Engine, Readiness Gate, and Retake Isolation

**Files:**
- Create: `easysat/mock_engine.py`
- Test: `tests/test_mock_engine.py`

**Interfaces:**
- Consumes: `easysat.models` (`Question`, `MockExam`, `MockAttempt`, `SkillState`), `easysat.rating` (`update_skill_state`)
- Produces:
  - `easysat.mock_engine`:
    - `ReadinessStatus` (`ready: bool`, `reason: str`, `drills_done: int`, `drills_needed: int`, `improved_subskills: int`)
    - `PacingReport` (`avg_seconds: float`, `time_sinks: list[str]`, `rushed_misses: list[str]`)
    - `MockScoreResult` (`rw_route: str`, `math_route: str`, `rw_score: int`, `math_score: int`, `total_score: int`, `apply_rating_updates: bool`, `priority_subskills: list[str]`)
    - `evaluate_mock_readiness(diagnostic_completed: bool, total_drills: int, completed_non_retake_mocks: int, drills_since_last_mock: int, subskills_improved_50_since_last_mock: int) -> ReadinessStatus`
    - `route_module_2(m1_items: list[tuple[Question, bool]]) -> str` (`"hard"` iff weighted accuracy `>= 0.65`, weights B1–3 `1.0`, B4–5 `1.2`, B6–7 `1.4`)
    - `remaining_stage_seconds(stage_started_at: datetime, duration_minutes: int, now: datetime) -> int` (clamped `>= 0`)
    - `is_stage_expired(stage_started_at: datetime, duration_minutes: int, now: datetime) -> bool`
    - `score_mock_section(route: str, m1_results: list[tuple[Question, bool]], m2_results: list[tuple[Question, bool]]) -> int`
    - `finalize_mock(attempt: MockAttempt, rw_m1: list[tuple[Question, bool]], rw_m2: list[tuple[Question, bool]], math_m1: list[tuple[Question, bool]], math_m2: list[tuple[Question, bool]]) -> MockScoreResult`
    - `build_pacing_report(item_timings: list[tuple[str, int, bool]]) -> PacingReport`

- [ ] **Step 1: Write failing mock engine tests in `tests/test_mock_engine.py`**

Cover routing threshold (`>= 0.65` weighted -> `"hard"`, `< 0.65` -> `"easy"`), Easy route hard ceiling `<= 650`, Hard route `[450..800]` with steeper Band 1–3 penalty, readiness rules for Mock #1 vs Mock #2+, server-UTC expiry lock (**Review Focus #2**), retake isolation setting `apply_rating_updates = False` (**Review Focus #4**), and pacing flags (`> 150s` sinks, `< 20s` rushed misses).

```python
from datetime import datetime, timedelta, timezone
from easysat.models import Choice, MockAttempt, Question
from easysat.mock_engine import (
    build_pacing_report, evaluate_mock_readiness, finalize_mock,
    is_stage_expired, remaining_stage_seconds, route_module_2, score_mock_section,
)

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)

def _mq(qid, section="math", band=4):
    choices = [
        Choice(key="A", text="1", trap_type=None, why_wrong=None),
        Choice(key="B", text="2", trap_type="t", why_wrong="w"),
        Choice(key="C", text="3", trap_type="t", why_wrong="w"),
        Choice(key="D", text="4", trap_type="t", why_wrong="w"),
    ]
    domain = "algebra" if section == "math" else "craft_and_structure"
    sub = "linear_eq_one_var" if section == "math" else "words_in_context"
    return Question(
        id=qid, pool="mock", section=section, domain=domain, sub_skill=sub, band=band,
        format="mcq", stimulus_md="", prompt_md="Q", choices=choices,
        correct_answer="A", explanation_core="c", explanation_steps="s",
        target_seconds=60, blueprint_tag="bp",
    )

def test_routing_threshold_and_section_score_bounds():
    m1_pass = [(_mq(f"q{i}", band=5), i < 14) for i in range(20)]  # 70%
    m1_fail = [(_mq(f"q{i}", band=5), i < 12) for i in range(20)]  # 60%
    assert route_module_2(m1_pass) == "hard"
    assert route_module_2(m1_fail) == "easy"

    perfect_easy = score_mock_section("easy", [(_mq(f"a{i}"), True) for i in range(6)], [(_mq(f"b{i}"), True) for i in range(6)])
    assert 200 <= perfect_easy <= 650

    perfect_hard = score_mock_section("hard", [(_mq(f"a{i}", band=5), True) for i in range(6)], [(_mq(f"b{i}", band=7), True) for i in range(6)])
    assert perfect_hard == 800

    # Missing a Band 2 item costs more than missing a Band 7 item on Hard route
    miss_b2 = score_mock_section("hard", [(_mq("m1", band=2), False), (_mq("m2", band=7), True)], [(_mq("m3", band=6), True)])
    miss_b7 = score_mock_section("hard", [(_mq("m1", band=2), True), (_mq("m2", band=7), False)], [(_mq("m3", band=6), True)])
    assert miss_b2 < miss_b7

def test_utc_timer_expiry_and_retake_isolation():
    started = NOW - timedelta(minutes=33)
    assert remaining_stage_seconds(started, 32, NOW) == 0
    assert is_stage_expired(started, 32, NOW) is True

    retake = MockAttempt(id="ma1", user_id="u1", mock_exam_id="me1", is_retake=True, status="in_progress", current_stage="math_m2", started_at=NOW)
    items = [(_mq("q1"), True)]
    res = finalize_mock(retake, items, items, items, items)
    assert res.apply_rating_updates is False

def test_readiness_guardrails_and_pacing():
    assert evaluate_mock_readiness(False, 5, 0, 5, 0).ready is False
    assert evaluate_mock_readiness(True, 16, 0, 16, 0).ready is True
    assert evaluate_mock_readiness(True, 30, 1, 12, 1).ready is False
    assert evaluate_mock_readiness(True, 50, 1, 30, 0).ready is True
    assert evaluate_mock_readiness(True, 30, 1, 10, 2).ready is True

    pacing = build_pacing_report([("q1", 180, True), ("q2", 12, False), ("q3", 50, True)])
    assert pacing.time_sinks == ["q1"]
    assert pacing.rushed_misses == ["q2"]
```

- [ ] **Step 2: Run test to verify failure**

Run: `pytest tests/test_mock_engine.py -v`
Expected: FAIL (`ModuleNotFoundError`)

- [ ] **Step 3: Implement `easysat/mock_engine.py`**

Implement all functions matching the interface. For Hard-route scoring, weight Band 1–3 errors heavier than Band 6–7 errors (e.g., penalty weights: Band 1–3 = `1.35`, Band 4–5 = `1.1`, Band 6–7 = `0.85`) mapped cleanly onto `[450..800]` rounded to nearest 10; Easy-route maps weighted accuracy onto `[200..650]` rounded to nearest 10. `finalize_mock` returns `apply_rating_updates = not attempt.is_retake` and collects missed sub-skills (never mock question IDs) in `priority_subskills`.

- [ ] **Step 4: Run tests to verify pass**

Run: `pytest tests/test_mock_engine.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add easysat/mock_engine.py tests/test_mock_engine.py
git commit -m "feat: add 2-stage MST mock engine, UTC timer check, readiness gate, and retake isolation"
```

---

### Task 5: Supabase Schema, RLS, Triggers, Delete-Account Edge Function, and DB Repository

**Files:**
- Create: `supabase/migrations/0001_initial_schema.sql`, `supabase/functions/delete-account/index.ts`
- Create: `easysat/db.py`
- Test: `tests/test_db.py`

**Interfaces:**
- Consumes: `easysat.models` (all models), `easysat.rating`, `easysat.selector`, `easysat.mock_engine`, `easysat.legal` (`TOS_VERSION` — or pass `tos_version: str` param so Task 5 stays independent of Task 8)
- Produces:
  - `supabase/migrations/0001_initial_schema.sql`: all 11 tables (`profiles`, `questions`, `micro_lessons`, `mock_exams`, `mock_exam_items`, `attempts`, `user_skill_state`, `review_queue`, `mock_attempts`, `score_snapshots`, `bluebook_logs`, `question_flags` — 12 tables total including `score_snapshots`), `ON DELETE CASCADE` on every `user_id` FK to `auth.users(id)`, strict RLS policies on every table, `handle_new_user` trigger on `auth.users`, and `auto_flag_question` trigger on `question_flags`.
  - `supabase/functions/delete-account/index.ts`: Deno Edge Function verifying caller Bearer JWT via Supabase client and deleting caller via `auth.admin.deleteUser(user.id)`.
  - `easysat.db`: `AuthResult`, `EasySATDB` wrapping `supabase.Client` with methods:
    - `sign_up(email, password, target_score, tos_version) -> AuthResult`
    - `sign_in(email, password) -> AuthResult` (normalizes all credential errors to `"Invalid email or password"`)
    - `reset_password(email, redirect_to) -> None`
    - `update_password(new_password) -> None`
    - `sign_out() -> None`
    - `get_profile(user_id) -> dict`, `update_target_score(user_id, target_score) -> None`, `mark_diagnostic_completed(user_id) -> None`
    - `list_drill_questions(section=None) -> list[Question]`, `get_micro_lesson(sub_skill) -> MicroLesson | None`, `get_skill_states(user_id) -> dict[str, SkillState]`, `get_review_queue(user_id) -> list[ReviewItem]`, `get_recent_attempt_timestamps(user_id, days=14) -> dict[str, datetime]`, `get_recent_band13_outcomes(user_id, limit=15) -> dict[str, list[bool]]`, `get_attempt_counts(user_id) -> tuple[int, int]`
    - `record_drill_attempt(...) -> SkillState`, `update_attempt_error_reason(attempt_id, user_id, reason) -> None`, `flag_question(user_id, question_id, reason) -> None`
    - `save_diagnostic_completion(user_id, rw_results, math_results) -> ScoreEstimate`
    - `list_mock_exams() -> list[MockExam]`, `get_mock_module_questions(mock_exam_id, section, module_key) -> list[Question]`, `start_or_resume_mock(user_id, mock_exam_id, allow_retake=False) -> MockAttempt`, `save_mock_draft(mock_attempt_id, draft_answers) -> None`, `advance_mock_stage(...) -> MockAttempt`, `complete_mock(...) -> MockScoreResult`, `list_mock_attempts(user_id) -> list[MockAttempt]`
    - `list_score_snapshots(user_id) -> list[dict]`, `add_bluebook_log(...) -> BluebookLog`, `list_bluebook_logs(user_id) -> list[BluebookLog]`
    - `export_user_data(user_id) -> dict`, `delete_user_account(access_token) -> None`

- [ ] **Step 1: Write failing DB repository & SQL migration tests in `tests/test_db.py`**

Test SQL migration invariants (all 12 tables present, `ENABLE ROW LEVEL SECURITY` on all 12 tables, `ON DELETE CASCADE` on all user tables, `handle_new_user` and `auto_flag_question` `SECURITY DEFINER` triggers present, historical-attempt question read policy present — **Review Focus #4**) AND unit-test `EasySATDB` with a lightweight fake Supabase client (generic `"Invalid email or password"` error masking, `sign_up` passes `tos_version` + `tos_accepted_at` metadata, `record_drill_attempt` never writes plaintext password, `complete_mock` skips `user_skill_state` and `score_snapshots` when `is_retake=True`, `export_user_data` excludes passwords/tokens).

```python
from pathlib import Path
from unittest.mock import MagicMock
from easysat.db import EasySATDB

SQL_PATH = Path("supabase/migrations/0001_initial_schema.sql")

def test_migration_contains_all_tables_rls_cascades_and_triggers():
    sql = SQL_PATH.read_text(encoding="utf-8")
    tables = [
        "profiles", "questions", "micro_lessons", "mock_exams", "mock_exam_items",
        "attempts", "user_skill_state", "review_queue", "mock_attempts",
        "score_snapshots", "bluebook_logs", "question_flags",
    ]
    for t in tables:
        assert f"create table if not exists public.{t}" in sql.lower()
        assert f"alter table public.{t} enable row level security" in sql.lower()
    assert "on delete cascade" in sql.lower()
    assert "handle_new_user" in sql
    assert "auto_flag_question" in sql
    assert "security definer" in sql.lower()

def test_sign_in_masks_auth_errors_to_prevent_enumeration():
    client = MagicMock()
    client.auth.sign_in_with_password.side_effect = RuntimeError("User not found")
    db = EasySATDB(client)
    res = db.sign_in("nobody@example.com", "secret123")
    assert res.ok is False
    assert res.error == "Invalid email or password"

def test_sign_up_sends_tos_metadata_for_trigger():
    client = MagicMock()
    client.auth.sign_up.return_value = MagicMock(user=MagicMock(id="u1", email="a@b.com"), session=None)
    db = EasySATDB(client)
    res = db.sign_up("a@b.com", "strongpass1", target_score=1520, tos_version="1.0")
    assert res.ok is True
    payload = client.auth.sign_up.call_args[0][0]
    assert payload["options"]["data"]["tos_version"] == "1.0"
    assert payload["options"]["data"]["target_score"] == 1520
    assert "tos_accepted_at" in payload["options"]["data"]
```

- [ ] **Step 2: Run test to verify failure**

Run: `pytest tests/test_db.py -v`
Expected: FAIL (`FileNotFoundError` / `ModuleNotFoundError`)

- [ ] **Step 3: Implement `supabase/migrations/0001_initial_schema.sql`, `supabase/functions/delete-account/index.ts`, and `easysat/db.py`**

- In `0001_initial_schema.sql`: define all 12 tables with exact columns/constraints from Spec Section 7, indexes on `(pool, section, sub_skill, band, status)`, `(user_id, created_at)`, `(user_id, due_at)`, `ENABLE ROW LEVEL SECURITY` on all 12 tables, strict `auth.uid() = user_id` policies on user tables, `SELECT` on `questions` permitting `status = 'active'` OR existence in caller's `attempts` or active `mock_attempts` items, `handle_new_user` `AFTER INSERT ON auth.users` trigger, and `auto_flag_question` `AFTER INSERT ON public.question_flags` trigger flipping `status = 'flagged'` at `count(distinct user_id) >= 3`.
- In `supabase/functions/delete-account/index.ts`: verify caller JWT with anon client (`getUser`), then call `adminClient.auth.admin.deleteUser(user.id)` using Edge Function's built-in `SUPABASE_SERVICE_ROLE_KEY` env var; return `200 { deleted: true }`.
- In `easysat/db.py`: implement `EasySATDB` using only `anon` client + user JWT (`set_session`), mapping Postgres `choices_json` cleanly to/from `Question.choices`. Ensure `sign_up` validates `len(password) >= 8`, `sign_in` never leaks raw auth errors, `record_drill_attempt` records a `score_snapshots` row every 10 drills, and `complete_mock` honors `apply_rating_updates` (`is_retake` guard).

- [ ] **Step 4: Run tests to verify pass**

Run: `pytest tests/test_db.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add supabase/migrations/0001_initial_schema.sql supabase/functions/delete-account/index.ts easysat/db.py tests/test_db.py
git commit -m "feat: add Supabase schema, RLS, triggers, delete-account Edge Function, and DB layer"
```

---

### Task 6: Zero-API-Cost Offline Content Pipeline CLI (`tools/content_pipeline/`)

**Files:**
- Create: `tools/content_pipeline/__init__.py`, `tools/content_pipeline/prompts.py`, `tools/content_pipeline/validator.py`, `tools/content_pipeline/publisher.py`, `tools/content_pipeline/__main__.py`
- Test: `tests/test_content_pipeline.py`

**Interfaces:**
- Consumes: `easysat.taxonomy`, `easysat.models` (`Question`, `MicroLesson`, `MockExam`, `MockExamItem`), `easysat.spr` (`parse_spr`)
- Produces:
  - `tools.content_pipeline.prompts`: `build_author_prompt(pool, section, domain, sub_skill, band, fmt, count) -> str`, `build_blind_verifier_prompt(draft_items: list[dict]) -> str`
  - `tools.content_pipeline.validator`: `ValidationReport` (`passed: list[Question]`, `rejected: list[tuple[str, list[str]]]`), `validate_draft_batch(draft_items: list[dict], existing_prompts: set[str] | None = None, blind_answers: dict[str, dict] | None = None) -> ValidationReport`
  - `tools.content_pipeline.publisher`: `publish_pack(supabase_admin_client, pack_path: Path) -> dict[str, int]`
  - CLI (`python -m tools.content_pipeline`): subcommands `prompt-author`, `prompt-verify`, `validate`, `publish`, `seed`.

- [ ] **Step 1: Write failing pipeline tests in `tests/test_content_pipeline.py`**

Pin **Review Focus #5** (blind-verifier prompt must contain zero answer keys, `why_wrong`, `trap_type`, `explanation_core`, `explanation_steps`, or `desmos_tip`), plus test duplicate detection, SPR invalid-answer rejection, blind-answer mismatch rejection, and idempotent publish counts.

```python
from tools.content_pipeline.prompts import build_author_prompt, build_blind_verifier_prompt
from tools.content_pipeline.validator import validate_draft_batch

SAMPLE_ITEM = {
    "id": "11111111-1111-1111-1111-111111111111",
    "pool": "drill", "section": "math", "domain": "algebra",
    "sub_skill": "linear_eq_one_var", "band": 4, "format": "mcq",
    "stimulus_md": "", "svg_markup": None, "prompt_md": "If $3x + 2 = 11$, what is $2x$?",
    "choices": [
        {"key": "A", "text": "3", "trap_type": "solved_wrong_target", "why_wrong": "Gives x instead of 2x."},
        {"key": "B", "text": "6", "trap_type": None, "why_wrong": None},
        {"key": "C", "text": "9", "trap_type": "arithmetic", "why_wrong": "Multiplied by 3."},
        {"key": "D", "text": "11", "trap_type": "copied_constant", "why_wrong": "Copied right side."},
    ],
    "correct_answer": "B", "accepted_spr_answers": None,
    "explanation_core": "Solve for x first, then double it.",
    "explanation_steps": "1. $3x = 9$ so $x = 3$.\n2. $2x = 6$.",
    "desmos_tip": "Graph y=3x+2 and y=11, intersect at x=3.",
    "target_seconds": 50, "blueprint_tag": "alg-lin-b4",
}

def test_blind_verifier_prompt_strips_all_answer_and_explanation_fields():
    prompt = build_blind_verifier_prompt([SAMPLE_ITEM])
    for forbidden in ["correct_answer", "explanation_core", "explanation_steps", "desmos_tip", "why_wrong", "trap_type", "Gives x instead of 2x", "Solve for x first"]:
        assert forbidden not in prompt
    assert "If $3x + 2 = 11$, what is $2x$?" in prompt

def test_validate_rejects_blind_mismatch_ambiguity_and_duplicates():
    rep_ok = validate_draft_batch([SAMPLE_ITEM], blind_answers={SAMPLE_ITEM["id"]: {"answer": "B", "ambiguous": False}})
    assert len(rep_ok.passed) == 1 and len(rep_ok.rejected) == 0

    rep_mismatch = validate_draft_batch([SAMPLE_ITEM], blind_answers={SAMPLE_ITEM["id"]: {"answer": "A", "ambiguous": False}})
    assert len(rep_mismatch.passed) == 0 and len(rep_mismatch.rejected) == 1

    rep_ambig = validate_draft_batch([SAMPLE_ITEM], blind_answers={SAMPLE_ITEM["id"]: {"answer": "B", "ambiguous": True}})
    assert len(rep_ambig.passed) == 0

    rep_dup = validate_draft_batch([SAMPLE_ITEM, SAMPLE_ITEM])
    assert len(rep_dup.passed) == 1 and len(rep_dup.rejected) == 1

def test_author_prompt_forbids_copying_college_board():
    text = build_author_prompt("drill", "rw", "craft_and_structure", "words_in_context", 6, "mcq", 5)
    assert "original" in text.lower() and "never copy" in text.lower()
```

- [ ] **Step 2: Run test to verify failure**

Run: `pytest tests/test_content_pipeline.py -v`
Expected: FAIL (`ModuleNotFoundError`)

- [ ] **Step 3: Implement `tools/content_pipeline/`**

- `prompts.py`: `build_author_prompt` includes the exact JSON schema, 3-block explanation brevity limit, trap tags, copyright-originality rule, and monochrome SVG rules; `build_blind_verifier_prompt` whitelists ONLY `id`, `section`, `format`, `stimulus_md`, `svg_markup`, `prompt_md`, and choice `{key, text}` — zero answer or explanation fields.
- `validator.py`: validates via `Question`, verifies every `accepted_spr_answers` entry passes `parse_spr`, enforces concise `explanation_core` (<= 280 chars), detects duplicates via normalized `stimulus_md + prompt_md`, and reconciles `blind_answers` (rejects mismatches or `ambiguous=True`).
- `publisher.py`: reads `SUPABASE_URL` + `SUPABASE_SERVICE_ROLE_KEY` from local `.env` (never Streamlit secrets) and upserts `micro_lessons`, `questions`, `mock_exams`, and `mock_exam_items`.
- `__main__.py`: clean `argparse` CLI with `prompt-author`, `prompt-verify`, `validate`, `publish`, `seed`.

- [ ] **Step 4: Run tests to verify pass**

Run: `pytest tests/test_content_pipeline.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add tools/content_pipeline tests/test_content_pipeline.py
git commit -m "feat: add zero-API-cost Gemini Pro offline content pipeline CLI"
```

---

### Task 7: Hand-Verified Starter Seed Bank (`content/seed/`)

**Files:**
- Create: `content/seed/micro_lessons.json`, `content/seed/starter_drills.json`, `content/seed/smoke_mock.json`
- Test: `tests/test_seed_integrity.py`

**Interfaces:**
- Consumes: `easysat.taxonomy`, `easysat.models`, `tools.content_pipeline.validator`
- Produces: validated JSON seed assets ready for `python -m tools.content_pipeline seed`:
  - `content/seed/micro_lessons.json`: 30 concise micro-lessons (1 per canonical sub-skill).
  - `content/seed/starter_drills.json`: 48 original, hand-verified `pool = "drill"` questions covering all 8 domains, all 30 sub-skills (≥1 each), all 7 Difficulty Bands (`1..7`), both MCQ and SPR Math items (≥6 SPR), at least 3 clean monochrome inline SVGs, authentic Bluebook R&W styles (underlined grammar, `______` blanks, `Text 1 / Text 2`, `Student Notes`, data table), and crisp 3-block explanations with Desmos tips where relevant.
  - `content/seed/smoke_mock.json`: 1 compact `mock_exam` (`slug="smoke-test-mock-1"`, `rw_module_minutes=10`, `math_module_minutes=10`) with 36 isolated `pool = "mock"` questions (`6` per module across `rw: m1/m2_easy/m2_hard` and `math: m1/m2_easy/m2_hard`).

- [ ] **Step 1: Write failing seed integrity tests in `tests/test_seed_integrity.py`**

```python
import json
from pathlib import Path
from easysat.models import MicroLesson
from easysat.taxonomy import DOMAINS, SUBSKILLS
from tools.content_pipeline.validator import validate_draft_batch

SEED_DIR = Path("content/seed")

def test_micro_lessons_cover_all_30_subskills():
    raw = json.loads((SEED_DIR / "micro_lessons.json").read_text(encoding="utf-8"))
    lessons = [MicroLesson(**item) for item in raw]
    assert {m.sub_skill for m in lessons} == set(SUBSKILLS.keys())

def test_starter_drills_valid_complete_and_isolated():
    drills = json.loads((SEED_DIR / "starter_drills.json").read_text(encoding="utf-8"))
    rep = validate_draft_batch(drills)
    assert len(rep.rejected) == 0, f"Rejected: {rep.rejected}"
    assert len(rep.passed) >= 48
    assert all(q.pool == "drill" for q in rep.passed)
    assert {q.domain for q in rep.passed} == set(DOMAINS.keys())
    assert {q.sub_skill for q in rep.passed} == set(SUBSKILLS.keys())
    assert {q.band for q in rep.passed} == {1, 2, 3, 4, 5, 6, 7}
    assert sum(1 for q in rep.passed if q.format == "spr") >= 6
    assert sum(1 for q in rep.passed if q.svg_markup) >= 3

def test_smoke_mock_valid_36_items_zero_overlap_with_drills():
    drills = json.loads((SEED_DIR / "starter_drills.json").read_text(encoding="utf-8"))
    mock_pack = json.loads((SEED_DIR / "smoke_mock.json").read_text(encoding="utf-8"))
    rep = validate_draft_batch(mock_pack["questions"])
    assert len(rep.rejected) == 0, f"Rejected: {rep.rejected}"
    assert len(rep.passed) == 36
    assert all(q.pool == "mock" for q in rep.passed)
    drill_ids = {q["id"] for q in drills}
    mock_ids = {q.id for q in rep.passed}
    assert drill_ids.isdisjoint(mock_ids)
    # Verify exact 6 items per (section, module_key)
    counts = {}
    for item in mock_pack["items"]:
        key = (item["section"], item["module_key"])
        counts[key] = counts.get(key, 0) + 1
    assert counts == {
        ("rw", "m1"): 6, ("rw", "m2_easy"): 6, ("rw", "m2_hard"): 6,
        ("math", "m1"): 6, ("math", "m2_easy"): 6, ("math", "m2_hard"): 6,
    }
```

- [ ] **Step 2: Run test to verify failure**

Run: `pytest tests/test_seed_integrity.py -v`
Expected: FAIL (`FileNotFoundError`)

- [ ] **Step 3: Author `content/seed/micro_lessons.json`, `content/seed/starter_drills.json`, and `content/seed/smoke_mock.json`**

Write 100% original, mathematically and grammatically double-checked SAT content matching real Digital SAT rigor across Bands 1–7, with crisp 3-block explanations (zero AI fluff), Desmos tips on appropriate Math items, and clean monochrome SVG diagrams. Double-check every Math answer numerically before saving.

- [ ] **Step 4: Run tests to verify pass**

Run: `pytest tests/test_seed_integrity.py -v`
Expected: PASS (3 passed)

- [ ] **Step 5: Commit**

```bash
git add content/seed tests/test_seed_integrity.py
git commit -m "feat: add verified v1 starter seed bank (30 micro-lessons, 48 drills, 36-item smoke mock)"
```

---

### Task 8: Auth Gate, Legal Pages, Account Settings, Bluebook Styles, and App Shell

**Files:**
- Create: `easysat/legal.py`, `easysat/ui/__init__.py`, `easysat/ui/styles.py`, `easysat/ui/auth_view.py`, `easysat/ui/settings_view.py`, `app.py`
- Test: `tests/test_app_flows.py` (Part 1)

**Interfaces:**
- Consumes: `easysat.db` (`EasySATDB`), `easysat.models`
- Produces:
  - `easysat.legal`: `TOS_VERSION = "1.0"`, `TRADEMARK_DISCLAIMER: str`, `TERMS_OF_SERVICE_MD: str`, `PRIVACY_POLICY_MD: str`
  - `easysat.ui.styles`: `inject_exam_css() -> None`, `sanitize_stimulus_html(md_or_html: str) -> str` (allows only safe inline formatting tags `<u>`, `<em>`, `<strong>`, `<br>` and escapes `<script>`/`<iframe>`/event handlers), `render_desmos_drawer() -> None` (iframe to `https://www.desmos.com/testing/cb-sat-ap/graphing` with toggleable fallback link/embed to `https://www.desmos.com/calculator`), `render_math_reference_sheet() -> None`, `render_countdown_timer(remaining_seconds: int) -> None`
  - `easysat.ui.auth_view`: `render_auth_gate(db: EasySATDB) -> None`
  - `easysat.ui.settings_view`: `render_settings(db: EasySATDB, user: dict, profile: dict) -> None`
  - `app.py`: Streamlit entrypoint with `get_db()` dependency hook (patchable in `AppTest`), auth guard, legal dialog/pages, and `st.navigation` shell for Dashboard, Diagnostic, Drill, Mocks, and Settings.

- [ ] **Step 1: Write failing UI & security tests in `tests/test_app_flows.py`**

Covers **Review Focus #5** (XSS/script escaping in stimulus sanitizer and user notes), required signup gate notice, 13+/ToS checkbox enforcement before `sign_up` can submit, College Board trademark disclaimer presence, logout wiping `st.session_state`, JSON export button, and explicit confirmation guard on Delete My Account.

```python
from streamlit.testing.v1 import AppTest
from easysat.legal import PRIVACY_POLICY_MD, TERMS_OF_SERVICE_MD, TRADEMARK_DISCLAIMER
from easysat.ui.styles import sanitize_stimulus_html

def test_legal_copy_includes_mandatory_trademark_disclaimer():
    assert "SAT® and Bluebook™ are trademarks registered by the College Board" in TRADEMARK_DISCLAIMER
    assert TRADEMARK_DISCLAIMER in TERMS_OF_SERVICE_MD
    assert "never sold" in PRIVACY_POLICY_MD.lower() or "do not sell" in PRIVACY_POLICY_MD.lower()

def test_stimulus_sanitizer_allows_underline_and_strips_scripts():
    safe = sanitize_stimulus_html("The <u>author's</u> claim <script>alert(1)</script> stands.")
    assert "<u>author's</u>" in safe
    assert "<script>" not in safe

def test_unauthenticated_visitor_sees_signup_gate_and_tos_requirement(monkeypatch):
    at = AppTest.from_file("app.py", default_timeout=10).run()
    assert not at.exception
    markdown_text = "\n".join(m.value for m in at.markdown)
    assert "save your progress" in markdown_text.lower()
    assert "13" in "\n".join(c.label for c in at.checkbox)
```

- [ ] **Step 2: Run test to verify failure**

Run: `pytest tests/test_app_flows.py -v`
Expected: FAIL (`FileNotFoundError` / `ModuleNotFoundError`)

- [ ] **Step 3: Implement `easysat/legal.py`, `easysat/ui/styles.py`, `easysat/ui/auth_view.py`, `easysat/ui/settings_view.py`, and `app.py`**

- Enforce minimum 8-char password + matching confirm password + checked 13+/ToS box before calling `db.sign_up`.
- Display clear email-verification instructions when `sign_up` succeeds without an active session.
- Wire Terms of Service & Privacy Policy views into persistent footer links available both before and after login.
- In `settings_view.py`: editable `target_score` (`1000–1600`, step `10`), Change Password form, `st.download_button` for `easysat-export.json`, and two-step Delete My Account confirmation (typing `"DELETE"` before calling `db.delete_user_account` + clearing `st.session_state`).
- In `app.py`: register placeholder callables for Dashboard/Diagnostic/Drill/Mocks until Tasks 9 & 10 fill them in.

- [ ] **Step 4: Run tests to verify pass**

Run: `pytest tests/test_app_flows.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add easysat/legal.py easysat/ui/__init__.py easysat/ui/styles.py easysat/ui/auth_view.py easysat/ui/settings_view.py app.py tests/test_app_flows.py
git commit -m "feat: add auth gate, legal policies, account settings, Bluebook styles, and app shell"
```

---

### Task 9: Baseline Diagnostic, Home Dashboard, and Targeted Adaptive Drill UI

**Files:**
- Create: `easysat/ui/diagnostic_view.py`, `easysat/ui/dashboard_view.py`, `easysat/ui/drill_view.py`
- Modify: `app.py` (wire real Dashboard, Diagnostic, and Drill views)
- Modify: `tests/test_app_flows.py` (add Part 2 integration tests)

**Interfaces:**
- Consumes: `easysat.db`, `easysat.rating`, `easysat.selector`, `easysat.spr`, `easysat.taxonomy`, `easysat.ui.styles`
- Produces:
  - `easysat.ui.diagnostic_view`: `render_diagnostic(db: EasySATDB, user_id: str) -> None`
  - `easysat.ui.dashboard_view`: `render_dashboard(db: EasySATDB, user_id: str, profile: dict) -> None`
  - `easysat.ui.drill_view`: `render_drill(db: EasySATDB, user_id: str, profile: dict) -> None`

- [ ] **Step 1: Add failing integration tests for diagnostic, dashboard, and drill flow to `tests/test_app_flows.py`**

Test using `AppTest` with an in-memory fake `EasySATDB` backed by `content/seed/`:
1. Authenticated new user sees Baseline Diagnostic prompt and locked Estimated Score message until ≥12 attempts (≥6 R&W, ≥6 Math).
2. Drill view hides domain/band before submit, validates bad SPR input (`"1/0"`) inline without crashing or recording an attempt, and on submit renders all 3 explanation blocks (`Core Takeaway`, `Clean Solution`, `Why Wrong Choices Fail`) plus error-reason tags and Flag button.
3. Missing the same sub-skill twice in a row renders the inline 30-second **Quick Concept Card** from `micro_lessons.json`.

- [ ] **Step 2: Run new tests to verify failure**

Run: `pytest tests/test_app_flows.py -v`
Expected: FAIL

- [ ] **Step 3: Implement `diagnostic_view.py`, `dashboard_view.py`, `drill_view.py`, and wire into `app.py`**

- `diagnostic_view.py`: 16-question flow (8 R&W then 8 Math via `select_next_diagnostic`), stepping Band ±1–2 on hit/miss, no mid-diagnostic explanations, calling `db.save_diagnostic_completion` at Q16 and showing initial estimated score + weak domains. Allows Pause/Skip (while keeping score card locked until ≥12 attempts across both sections).
- `dashboard_view.py`: Estimated Score Card (`400–1600 ± u`, R&W + Math split, Band 1–3 reliability warning when capped), trend line chart (`st.line_chart` combining `score_snapshots` + `bluebook_logs`), primary **"Start Targeted Practice"** button, 8-domain sub-skill mastery breakdown with top R&W trap types missed, and Mock readiness summary.
- `drill_view.py`: section/sub-skill filter, `st.fragment`-friendly Bluebook two-column R&W / Math card, per-choice strikethrough toggles, SPR input with `parse_spr` validation before submit, collapsible Desmos drawer + Reference Sheet on Math, UTC `shown_at` timing, immediate 3-block explanation + Desmos Shortcut + 1-click error-reason tags + Flag button + automatic inline micro-lesson when `recent_misses_streak >= 2`.

- [ ] **Step 4: Run tests to verify pass**

Run: `pytest tests/test_app_flows.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add easysat/ui/diagnostic_view.py easysat/ui/dashboard_view.py easysat/ui/drill_view.py app.py tests/test_app_flows.py
git commit -m "feat: add baseline diagnostic, estimated score dashboard, and adaptive drill UI"
```

---

### Task 10: Timed 2-Module MST Mock UI, Official Bluebook Companion Tracker, and Documentation

**Files:**
- Create: `easysat/ui/mock_view.py`, `README.md`
- Modify: `app.py` (wire real Mock view)
- Modify: `tests/test_app_flows.py` (add Part 3 mock & Bluebook tracker tests)

**Interfaces:**
- Consumes: `easysat.db`, `easysat.mock_engine`, `easysat.spr`, `easysat.ui.styles`
- Produces:
  - `easysat.ui.mock_view`: `render_mocks(db: EasySATDB, user_id: str, profile: dict) -> None`
  - `README.md`: complete local dev, Supabase migration + Edge Function deploy, Streamlit Community Cloud deployment, and `$0` Gemini Pro offline content CLI guide.

- [ ] **Step 1: Add failing integration tests for mock guardrails, 4-stage MST runner, and Bluebook tracker to `tests/test_app_flows.py`**

Test using `AppTest` + fake `EasySATDB` loaded with `smoke_mock.json`:
1. Unready user sees the anti-memorization banner, `"Drill Weak Skills First (Recommended)"` primary CTA, and soft override toggle before starting Mock #1.
2. Completing R&W M1 → R&W M2 → Break → Math M1 → Math M2 hides explanations during all 4 stages, routes Module 2 accurately, and renders the post-mock score report (`400–1600`, routing badges, pacing report, item-by-item 3-block review).
3. Previously completed mock shows `Completed` badge and requires explicit retake confirmation checkbox; completed retake displays `Retake (Practice Only)` and never mutates `user_skill_state`.
4. Official Bluebook Companion Tracker lets user log an official Bluebook test score (escaped notes, valid 200–800 range) and links to College Board's official Bluebook app.

- [ ] **Step 2: Run new tests to verify failure**

Run: `pytest tests/test_app_flows.py -v`
Expected: FAIL

- [ ] **Step 3: Implement `easysat/ui/mock_view.py`, wire into `app.py`, and write `README.md`**

- `mock_view.py`:
  - Tab 1 (`Timed Mocks`): Anti-memorization callout banner, readiness check via `evaluate_mock_readiness`, soft override + explicit retake checkbox, 4-stage MST exam runner (`rw_m1`, `rw_m2`, `break`, `math_m1`, `math_m2`) with Question Navigator (`Answered / Flagged / Unanswered`), autosave to `draft_answers_json`, client JS countdown backed by UTC `remaining_stage_seconds` / `is_stage_expired`, Desmos + Reference Sheet on Math, zero mid-exam explanations, and Post-Mock Report.
  - Tab 2 (`Official Bluebook Tracker`): Lists official College Board Bluebook Practice Tests (Practice Tests 4–10) with mastery-first milestone recommendations, link to official Bluebook app, and validated score-logging form (`200–800` R&W / Math, weak domain multiselect, escaped notes).
- `README.md`: Concise operator guide covering Supabase setup (`0001_initial_schema.sql`, Auth settings, `supabase functions deploy delete-account`), seeding (`python -m tools.content_pipeline seed`), adding more drills or 147-item mocks via Gemini Pro (`prompt-author` → `prompt-verify` → `validate` → `publish`), and Streamlit Community Cloud `st.secrets` setup.

- [ ] **Step 4: Run full test suite**

Run: `pytest -v`
Expected: PASS (all unit, seed-integrity, pipeline, DB, and Streamlit `AppTest` suites green)

- [ ] **Step 5: Commit**

```bash
git add easysat/ui/mock_view.py app.py README.md tests/test_app_flows.py
git commit -m "feat: add timed 2-module MST mock UI, Bluebook companion tracker, and setup docs"
```
