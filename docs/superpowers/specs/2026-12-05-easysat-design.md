# EasySAT — Digital SAT Adaptive Prep Web App (1000 to 1500+)

**Date:** 2026-12-05
**Status:** Draft (pending builder review and owner approval)
**Size:** Full Project

---

## 1. Intent and Why

EasySAT is a public Python Streamlit web application built to take students from **1000 to 1500+** on the Digital SAT using one focused site.

Students fail to reach 1500+ for two distinct reasons depending on their score band:
- **1000 to 1300:** Missing core rules in algebra, geometry, data analysis, grammar conventions, and transitions. Grinding raw questions without short concept explanations causes frustration.
- **1300 to 1500+:** Content is mostly learned. Score plateaus come from nonlinear Module 1 careless mistakes, Hard Module 2 time collapse, subtle Reading & Writing distractor traps, skipping Desmos shortcuts on parametric math, and repeating fresh questions without reviewing past error patterns.

Existing prep platforms fail this audience by drowning students in verbose AI chatbot prose, distracting gamification, or unguided exam repetition that wastes limited practice tests through memorization. EasySAT solves this with four tight pillars:
1. Required email/password accounts so multi-week progress persists safely across visits.
2. Plain, structured, human-clear explanations (never rambling live AI text).
3. Mistake-targeted adaptive drills plus 30-second concept micro-lessons across official Difficulty Bands 1–7.
4. Honest 400–1600 score estimation anchored by isolated, mastery-gated 2-module timed mock exams.

---

## 2. Goals, Non-Goals, and Anti-Goals

### Goals
- Support the full **1000 → 1500+** study loop across all 8 official College Board Digital SAT domains (30 canonical sub-skills) and Difficulty Bands 1–7.
- Require free **email + password signup** upfront, clearly communicating that an account is required to save progress, retain mistake history, and track estimated scores.
- Onboard new users with a **16-question adaptive baseline diagnostic** (8 R&W, 8 Math) to seed initial sub-skill ratings.
- Deliver **mistake-targeted adaptive drills** that resurface missed skills on a spaced schedule, prioritize weak high-weight sub-skills, and weight both accuracy and solving speed.
- Automatically trigger a **30-second plain-English micro-lesson** when a student misses the same sub-skill twice in recent attempts.
- Enforce a **3-block structured explanation** on every question: (1) 1-line core takeaway, (2) clean step-by-step solution + Desmos shortcut when faster, and (3) 1-line reason each wrong choice fails with its distractor trap tag.
- Display a live **400–1600 estimated score range** (split into 200–800 R&W and 200–800 Math with explicit `± uncertainty` that narrows over time), heavily penalizing Band 1–3 misses to mirror Bluebook Module 1 routing.
- Provide **timed 2-module adaptive mock exams** matching the exact Digital SAT structure (27+27 R&W, 22+22 Math, Hard/Easy Module 2 routing) backed by a strictly isolated `mock` question pool so drill questions never spill over into mocks.
- Enforce **anti-memorization guardrails** on timed mocks: mastery-first readiness nudges before taking a mock and explicit warnings before retaking a seen mock.
- Provide an **Official Bluebook Companion Tracker** for College Board's official Bluebook Practice Tests (taken inside College Board's free Bluebook app) with readiness milestones and real-vs-estimated score tracking.
- Replicate authentic College Board Bluebook formatting in Streamlit: clean exam cards, underlined grammar portions, `______` blanks, `Text 1 / Text 2`, `Student Notes`, data tables, LaTeX math, monochrome SVG figures, MCQ and Student-Produced Response (SPR / numeric grid-in), toggleable Desmos graphing calculator, and official Math Reference Sheet.
- Include a **zero-API-cost offline content CLI** (prompt generator + schema/dedup validator + blind-verification checker + Supabase publisher) so the owner can add new drill packs and full 147-item mocks anytime using their existing Gemini Pro chat (or manual JSON) with zero app code changes and zero API spend.

### Non-Goals (Out of Scope for v1)
- Live runtime LLM tutoring chat or live on-demand question generation.
- Gamification (XP, streaks, badges, avatars, leaderboards).
- Video courses, full textbook CMS, social feeds, or parent/teacher admin portals.
- Native mobile apps (desktop/tablet web is the actual Digital SAT test medium).
- Deterministic parametric Python Math generators (deferred cleanly to v2 if heavy Math drillers encounter repeats).
- Full 3-Parameter Logistic (3PL) IRT calibration (requires 500–1,000 responses per item; Elo/Glicko + Bands 1–7 works accurately from user #1).

### Anti-Goals (Failure Even If Software Runs)
- **Republishing copyrighted College Board Bluebook tests verbatim** on a public site (DMCA/legal liability).
- Long, vague, AI-sounding explanations.
- Allowing drill questions to spill over into timed mocks, or encouraging students to spam mock exams instead of drilling weak topics first.
- Losing student progress when Streamlit Community Cloud restarts or puts containers to sleep.
- Displaying false score precision (e.g., an exact `1460` after 4 questions instead of an honest range).

---

## 3. Hard Constraints

1. **Hosting & Persistence:** Hosted on **Streamlit Community Cloud**, whose local filesystem is ephemeral and wiped on every sleep or redeploy. All persistent user data, attempts, skill states, and question content MUST live in **Supabase (managed Postgres)**, accessed using credentials in `st.secrets`.
2. **Authentication:** Handled exclusively by **Supabase Auth (Email + Password)** via `supabase-py`. Do not hand-roll password hashing, token signing, or custom auth tables.
3. **Zero Runtime LLM Costs:** The deployed Streamlit app must make **zero** LLM API calls during student sessions. All question authoring and QA run offline on the developer's machine.
4. **Copyright Boundary:** Official College Board Bluebook passages and test items must **never** be scraped, committed, or hosted verbatim. All hosted `drill` and `mock` items are original isomorphic questions matching College Board's public assessment framework (domains, sub-skills, bands, timing, and visual formatting). Official College Board Bluebook exams are supported via a Companion Milestone Tracker linking students to College Board's official free Bluebook app.
5. **Streamlit Rerun Model:** Every widget click reruns the Python script.
   - Elapsed drill time and mock module expiration MUST be calculated from persisted UTC timestamps (`shown_at`, `stage_started_at`), never Python `time.sleep` loops.
   - Live countdown clocks in timed mocks render as a lightweight client-side HTML/JS snippet initialized from server-computed remaining seconds; server-side submit enforces actual time expiry.
   - Use `st.fragment` where appropriate to keep interactive controls (strikethroughs, Desmos toggle, question switching) snappy.

---

## 4. Approaches Considered and Decision

### Approach 1 (Selected): Unified Verified DB Bank + Offline Pipeline + Timed Mock Layer
- **How it works:** All Math and R&W items live in one Supabase Postgres `questions` table segmented by `pool` (`'drill'` vs `'mock'`). An offline Python CLI authors and blind-verifies original Blueprint-aligned items before publishing to Supabase. The Streamlit app runs a pure Python Elo/Leitner adaptive engine for drills and a 2-module MST runner for mocks.
- **Pros:** Single unified schema for both sections, every question and explanation is auditable and fixable, zero live LLM cost/latency, fastest clean path to launch, and both parametric Math generators and additional mocks plug in later without a schema rewrite.
- **Cons:** Requires scaling the offline verified bank (~400–800+ drill items and 147 items per full mock over time) to prevent repeats for heavy long-term users.

### Approach 2 (Rejected for v1): Hybrid Parametric Python Math + Static R&W Bank
- **How it works:** Deterministic Python templates generate infinite Math variants dynamically while R&W lives in Postgres.
- **Why rejected for v1:** Doubles question-rendering, distractor-engineering, and testing complexity upfront before real user volume proves Math drill exhaustion. Can be added in v2 via an optional template hook without breaking Approach 1.

### Rejected Anti-Approach: Live Runtime LLM Generation
- **Why rejected:** Generates ambiguous Band 6–7 R&W distractors, produces the verbose AI explanations the owner explicitly rejects, adds 4–8s latency per question, and incurs unbounded API costs on a public site.

---

## 5. User Flows and Product Behavior

### 5.1 Landing & Required Email/Password Auth
- Unauthenticated visitors see a clean, single-column landing + auth view:
  - Brief value proposition ("Go from 1000 to 1500+ with targeted practice, clear explanations, and realistic score tracking").
  - Explicit notice: **"Sign up with your email and password to save your progress, track weak topics, and build your estimated score."**
  - Tabs for **Sign Up** (email, password, confirm password, optional target score defaulting to `1500`, and a required checkbox: *"I am at least 13 years old and agree to the Terms of Service and Privacy Policy"*), **Log In**, and **Reset Password**.
  - Persistent footer links to in-app **Terms of Service** and **Privacy Policy** views (accessible both before and after login).
- No guest drill mode in v1 (owner decision: require signup upfront).
- **Email verification ON by default:** Supabase sends a verification link on signup before allowing login, blocking fake/bot signups and preventing unverified-email takeover. Generic auth error messages (*"Invalid email or password"*) prevent account enumeration.
- **Account Settings view (authenticated):** Lets users change their password, download a JSON copy of their study data, or permanently delete their account and all associated data.

### 5.2 Onboarding — 16-Question Adaptive Baseline Diagnostic
- Authenticated users with `profiles.diagnostic_completed = false` are directed to the **Baseline Diagnostic** (16 questions total from `pool = 'drill'`: 8 R&W covering all 4 R&W domains, then 8 Math covering all 4 Math domains).
- Adaptive stepping inside the diagnostic: starts at **Band 4** per section; moves `+1` to `+2` bands on fast correct answers and `-1` to `-2` bands on misses to bracket the student's starting level (1000 vs. 1400+) quickly.
- Explanations are hidden until the diagnostic finishes (or shown as a clean summary at the end) so onboarding takes ~15–20 minutes.
- *(Design call)* Users may exit the diagnostic mid-way and resume where they left off, or skip straight to drills; however, the **Estimated Score** card remains locked (`Complete X more questions across R&W and Math to unlock your estimate`) until at least 12 total items (≥6 R&W and ≥6 Math) are completed.

### 5.3 Home Dashboard
1. **Estimated Score Card:**
   - Total estimated score (`400–1600`, e.g., `1240 ± 60`), R&W (`200–800 ± u`), Math (`200–800 ± u`), progress bar toward editable `target_score` (default `1500`), and score history chart plotting both EasySAT estimates and any completed mock / logged official Bluebook scores.
2. **Primary Action:** **"Start Targeted Practice"** button (launches adaptive drill queue) + quick selector (`Smart Mix`, `Reading & Writing`, `Math`, or a specific weak sub-skill).
3. **Sub-Skill Mastery Map:**
   - Grouped by the 8 official domains, highlighting weakest high-weight sub-skills, current estimated band (1–7), accuracy, average speed vs. target seconds, and most frequent R&W trap types missed.
4. **Timed Mocks & Official Bluebook Panel:**
   - Summary of readiness status and direct navigation to the Mocks page.

### 5.4 Targeted Adaptive Drill Mode
- Exclusively serves items with `pool = 'drill'` and `status = 'active'`. **Never** serves items from `pool = 'mock'`.
- **Bluebook Question Presentation:**
  - Hides domain, sub-skill, and difficulty band until after submission so the student cannot guess by topic label.
  - **R&W layout:** Two-column desktop layout (stimulus left, question + choices right) where supported by Streamlit columns, cleanly stacked on narrower widths. Supports underlined spans (`<u>...</u>` via controlled HTML rendering), `______` blanks, `Text 1 / Text 2` blocks, bulleted `Student Notes`, and markdown tables.
  - **Math layout:** Native KaTeX/LaTeX rendering (`$...$` / `$$...$$`), crisp monochrome inline SVG figures when present, toggleable **Desmos Graphing Calculator** iframe + collapsible **Official SAT Math Reference Sheet**.
  - **Answer Controls:**
    - `mcq`: 4 choices (`A`, `B`, `C`, `D`) with optional per-choice strikethrough toggles so students can practice elimination.
    - `spr` (Student-Produced Response): Text input validated against official DSAT SPR rules (up to 5 characters for positive answers, 6 for negative; accepts equivalent integers, decimals, and simplified/unsimplified fractions such as `3/4` = `0.75` within float tolerance `1e-4` against `accepted_spr_answers`).
- **Post-Submit Review (Plain Explanations — No AI Wall of Text):**
  - Displays Correct / Incorrect banner, elapsed time vs. target time (e.g., `58s / 75s target`), revealed domain/sub-skill/Band, and the **3 fixed explanation blocks**:
    1. **Core Takeaway:** 1–2 plain sentences naming the exact rule or strategy.
    2. **Clean Solution:** Concise numbered steps; includes a dedicated **Desmos Shortcut** callout whenever Desmos solves the item faster than algebra.
    3. **Why Wrong Choices Fail:** One crisp sentence per distractor paired with its trap label (e.g., `[Out of Scope]`, `[Too Extreme]`, `[Solved for x instead of 2x+1]`).
  - **Optional Error-Reason Tag (on misses):** 1-click buttons (`Misread prompt`, `Fell for trap`, `Rushed / time`, `Didn't know rule`, `Missed Desmos`) saved to `attempts.error_reason` for personal diagnostics.
  - **Quality Control:** Subtle **"Flag confusing question"** link logging to `question_flags` (auto-marks item `flagged` for developer review if flagged by ≥3 distinct users).
  - **Automatic 30-Second Micro-Lesson Trigger:** When a user misses an item and now has `recent_misses_streak >= 2` (or ≥2 misses in the last 3 attempts on that `sub_skill`), an inline **Quick Concept Card** from `micro_lessons` renders directly below the explanation (plain-English rule + 1 short worked example + 1 classic SAT trap).

### 5.5 Timed 2-Module Adaptive Mock Exams & Anti-Memorization Guardrails
- **Two sections on the Mocks page:**
  1. **On-Site Timed Mocks (Original Bluebook-Spec Exams):** Full 2-module MST exams built solely from `pool = 'mock'` items.
  2. **Official Bluebook Companion Tracker:** Readiness-gated list of College Board's official Bluebook Practice Tests (e.g., Practice Tests 4–10) with a link to College Board's official Bluebook app and a form to log real scores + missed domains.
- **Anti-Memorization Readiness Guardrail (Soft Gate):**
  - Top callout banner clearly states the study philosophy: *"Timed mocks measure real test-day readiness—not question memorization. Drill and master your weak skills first so every fresh mock gives you an honest score."*
  - **Readiness criteria** (computed per user):
    - *Before Mock #1:* Baseline diagnostic completed (or ≥16 drills completed).
    - *Before Mock #N (N ≥ 2):* Either ≥30 targeted drills completed since the last mock **or** at least 2 weak sub-skills improved by ≥50 Elo points since the last mock.
  - If criteria are **not** met, the UI highlights **"Drill Weak Skills First (Recommended)"** as the primary button, displays exactly what remains (e.g., `12/30 targeted drills completed since last mock`), and places **"Take Mock Anyway"** behind a secondary confirmation toggle so students are informed without being hard-locked.
  - **Retake Warning & Isolation:** Any previously completed mock displays a `Completed (Score: XXXX on YYYY-MM-DD)` badge. Clicking it requires checking a confirmation box: *"I understand retaking a seen mock inflates my score through memorization rather than measuring real improvement."* Retakes are recorded with `is_retake = true`, graded for personal review, and labeled `Retake (Practice Only)` — they **never** update `user_skill_state`, do **not** plot on the primary Estimated Score trend, and do **not** reset the drill readiness counter.
- **2-Stage Multistage Adaptive (MST) Mock Execution:**
  - **Stage 1:** R&W Module 1 — 27 questions, **32 minutes**.
  - **Routing Gate 1:** Weighted Module 1 performance (`>= 65%` weighted accuracy, where Band 1–3 items carry weight `1.0`, Band 4–5 carry `1.2`, Band 6–7 carry `1.4`) routes to **R&W Module 2 Hard**; otherwise **R&W Module 2 Easy**.
  - **Stage 2:** R&W Module 2 (Hard or Easy) — 27 questions, **32 minutes**.
  - **Break:** Optional 10-minute break screen (skip anytime).
  - **Stage 3:** Math Module 1 — 22 questions, **35 minutes**.
  - **Routing Gate 2:** Same weighted threshold (`>= 65%`) routes to **Math Module 2 Hard**; otherwise **Math Module 2 Easy**.
  - **Stage 4:** Math Module 2 (Hard or Easy) — 22 questions, **35 minutes**.
  - **In-Mock UX:**
    - Answers autosave to Supabase (`attempts` / `mock_attempts`) as students navigate so page refreshes or brief disconnects never lose completed answers.
    - Question Navigator panel showing `Current`, `Answered`, `Unanswered`, and `Flagged` states for all questions in the active module.
    - Client-side JS countdown timer initialized from `module_duration - (now_utc - stage_started_at)`; submitting after expiry auto-locks the module using saved answers.
    - Desmos calculator and Math Reference Sheet available during Math modules; **zero** explanations or correctness feedback shown until the entire mock finishes.
- **Post-Mock Report:**
  - Section scores (`200–800`), total score (`400–1600`), Module 2 routing badges (`Hard Module 2` vs `Easy Module 2`), pacing diagnostics (avg seconds/question, list of time sinks `> 150s` and rushed misses `< 20s`), and full item-by-item review with 3-block explanations.
  - **Zero-Spillover Feedback Loop:** Mock attempts update `user_skill_state` (sub-skill ratings) and boost weak sub-skills in the drill selector, and queue **sub-skill** reinforcement in drills—**never** adding `pool = 'mock'` question IDs into the drill queue.

---

## 6. Domain Taxonomy, Adaptive Algorithm, and Score Estimator

### 6.1 Canonical Digital SAT Taxonomy (8 Domains, 30 Sub-Skills)

**Reading & Writing (4 Domains, 11 Sub-Skills):**
- **Craft and Structure (~28%):** `words_in_context`, `text_structure_purpose`, `cross_text_connections`
- **Information and Ideas (~26%):** `central_ideas`, `inferences`, `command_evidence_textual`, `command_evidence_quantitative`
- **Standard English Conventions (~26%):** `boundaries`, `form_structure_sense`
- **Expression of Ideas (~20%):** `rhetorical_synthesis`, `transitions`

**Math (4 Domains, 19 Sub-Skills):**
- **Algebra (~35%):** `linear_eq_one_var`, `linear_functions`, `linear_eq_two_var`, `systems_linear_eq`, `linear_inequalities`
- **Advanced Math (~35%):** `nonlinear_functions`, `nonlinear_eq_systems`, `equivalent_expressions`
- **Problem-Solving and Data Analysis (~15%):** `ratios_rates_proportions`, `percentages`, `one_var_data`, `two_var_data`, `probability`, `inference_margin_error`, `evaluating_claims`
- **Geometry and Trigonometry (~15%):** `area_volume`, `lines_angles_triangles`, `right_triangles_trig`, `circles`

### 6.2 Difficulty Band Mapping, Diagnostic Seeding & Sub-Skill Rating Update
- Each question carries an official-style Difficulty Band `1–7` mapped linearly to item rating $R_{\text{item}}$:
  - Band 1 = `900`, Band 2 = `1050`, Band 3 = `1200`, Band 4 = `1350`, Band 5 = `1500`, Band 6 = `1650`, Band 7 = `1800`.
- **Diagnostic Section-Level Seeding *(Design Call)*:**
  - Updating individual sub-skills one question at a time during a 16-question diagnostic compresses initial scores into the 1060–1280 range and traps 1400+ students in Band 4 drills.
  - Instead, during the diagnostic, each section maintains a **section placement rating** starting at `1250.0` with a larger placement step $K_{\text{diag}} = 150$ across its 8 adaptive items (reaching `~950` on low performance and `~1750` on Band 7 sweeps).
  - On diagnostic completion, every sub-skill in that section initializes to `rating = section_placement_rating` (`rd = 200.0` for untested sub-skills; `rd = 175.0` and `rating ± 40` for each sub-skill directly tested in the diagnostic).
- **Ongoing Per-Attempt Update (Drills & First-Time Mocks):**
  - Untouched sub-skills for users who skip the diagnostic initialize at `rating = 1250.0`, `rd = 250.0`.
  - Expected probability: $E = \frac{1}{1 + 10^{(R_{\text{item}} - R_{\text{user}}) / 400}}$.
  - Observed score $S$:
    - Incorrect: $S = 0.0$
    - Correct with `elapsed_seconds <= 1.5 * target_seconds`: $S = 1.0$
    - Correct with `elapsed_seconds > 1.5 * target_seconds`: $S = 0.75$ (slow correct caps gain so grinding easy questions slowly does not inflate a 1500+ estimate)
  - Dynamic step $K = \max(24, \text{rd} \times 0.35)$.
  - Careless-error penalty: if incorrect and `band <= 3`, multiply negative delta by `1.25`.
  - Rating update: $R_{\text{new}} = \text{clamp}(R_{\text{user}} + K \cdot (S - E), 800, 1900)$.
  - Uncertainty decay: $\text{rd}_{\text{new}} = \max(55, \text{rd} \times 0.90)$ (with a gentle +5/week inactivity drift capped at `180` if a skill goes untouched for >14 days).

### 6.3 Adaptive Drill Question Selection
Each next-question request for a user (within optional section/domain filter) runs this deterministic selector over `pool = 'drill'` and `status = 'active'`:
1. **Exclude recently seen:** Filter out any question answered by the user in the last 14 days (unless the filtered sub-skill pool is exhausted, in which case allow oldest seen item and surface a small notice: *"Pool exhausted for this sub-skill—revisiting oldest item"*).
2. **Bucket selection (deterministic weighted mix):**
   - **Due Spaced Review (target ~35% when due items exist):** Select the most overdue `review_queue` entry (`due_at <= now()`). Prefer an **unseen isomorphic item** with matching `(sub_skill, band ± 1)`; if none exist and the missed item is ≥48 hours old, resurface the missed item itself.
     - Review intervals (Leitner schedule): Miss → due in `1 day` (`repetitions = 0`); Pass #1 → `4 days`; Pass #2 → `10 days`; Pass #3 → `graduated`. Any miss resets to `1 day`.
   - **Targeted Weakness Repair (target ~50%):** Score every eligible sub-skill by `priority = domain_blueprint_weight * max(0, target_elo - user_rating) + (rd * 0.25)` where `target_elo` maps from `profiles.target_score` (e.g., `1500 → 1650`). Pick among the top 3 sub-skills and select an unseen item whose `band_elo` is closest to `user_rating + 50` (Zone of Proximal Development, clamped to Bands 1–7).
   - **Stretch & Breadth Maintenance (target ~15%):** Pick either an under-sampled sub-skill (highest `rd`) to tighten score uncertainty, or a Band 5–7 stretch item when the user's section rating exceeds `1400`.

### 6.4 400–1600 Estimated Score & Mock Scoring
- **Live Estimated Score (from drills + mocks):**
  - For each section (R&W and Math), compute `section_rating` as the blueprint-weighted average of sub-skill ratings (sub-skills with 0 attempts inherit the user's current section mean rather than dragging the score artificially to `1250`).
  - Map `section_rating` `[850..1800]` smoothly to `[200..800]` (rounded to nearest `10`):
    - `900 → 400`, `1100 → 500`, `1300 → 600`, `1500 → 700`, `1650 → 750`, `1800 → 800` (piecewise linear interpolation across anchors, clamped to `[200, 800]`).
  - **Module 1 Reliability Cap:** Compute recent accuracy across the user's last 15 Band 1–3 attempts in that section (when ≥5 such attempts exist). If Band 1–3 accuracy is `< 75%`, smoothly cap the estimated section score toward `620–650`, surface an explicit dashboard insight (*"Careless Band 1–3 misses would risk routing you to Easy Module 2 on test day"*), and allow the adaptive selector to inject occasional Band 2–3 accuracy-check items so the student can actively clear the cap.
  - **Uncertainty `±u`:** Computed per section from average `rd` and domain coverage fraction, clamped to `[±20, ±100]` per section (total `±u` = combined uncertainty rounded to nearest 10).
- **Timed Mock Exam Scoring:**
  - **Easy Module 2 route:** Section score maps weighted accuracy across M1 + M2-Easy onto `[200..650]` (strictly capped at `650`, mirroring Bluebook).
  - **Hard Module 2 route:** Section score maps weighted accuracy across M1 + M2-Hard onto `[450..800]`, with Band 1–3 misses deducting steeper points than Band 7 misses.
  - **First-time** completed mock attempts (`is_retake = false`) update `user_skill_state` at `1.5×` standard $K$ weight and append a `score_snapshots` point so the live estimated score and trend chart immediately reflect real timed performance. Retaken mocks (`is_retake = true`) do not modify `user_skill_state` or live estimates.

---

## 7. Data Model and Security (Supabase Postgres)

All tables live in Supabase Postgres with **Row-Level Security (RLS) enabled on every table**.

| Table | Purpose & Key Columns |
|---|---|
| `profiles` | `user_id` (PK, FK `auth.users` `ON DELETE CASCADE`), `target_score` (int, default `1500`), `diagnostic_completed` (bool), `tos_version` (text), `tos_accepted_at` (timestamptz), `created_at` |
| `questions` | `id` (UUID PK), `pool` (`'drill' \| 'mock'`), `section` (`'rw' \| 'math'`), `domain`, `sub_skill`, `band` (1–7), `format` (`'mcq' \| 'spr'`), `stimulus_md`, `svg_markup` (nullable), `prompt_md`, `choices_json` (nullable JSONB array of `{key, text, trap_type, why_wrong}`), `correct_answer`, `accepted_spr_answers` (nullable JSONB array), `explanation_core`, `explanation_steps`, `desmos_tip` (nullable), `target_seconds` (int), `blueprint_tag`, `status` (`'active' \| 'flagged' \| 'retired'`), `created_at` |
| `micro_lessons` | `sub_skill` (PK), `title`, `rule_summary_md`, `worked_example_md`, `common_trap_md` |
| `mock_exams` | `id` (UUID PK), `slug` (unique), `title`, `description`, `rw_module_minutes` (int, default `32`), `math_module_minutes` (int, default `35`), `sort_order`, `is_published` (bool) |
| `mock_exam_items` | `mock_exam_id` (FK), `section`, `module_key` (`'m1' \| 'm2_easy' \| 'm2_hard'`), `position` (int), `question_id` (FK `questions`); unique `(mock_exam_id, section, module_key, position)` |
| `attempts` | `id` (UUID PK), `user_id`, `question_id`, `mode` (`'diagnostic' \| 'drill' \| 'mock'`), `mock_attempt_id` (nullable FK), `selected_answer`, `is_correct` (bool), `elapsed_seconds` (int, capped at 600), `error_reason` (nullable), `created_at` |
| `user_skill_state` | `user_id`, `sub_skill`, `rating` (float), `rd` (float), `attempts_count` (int), `recent_misses_streak` (int), `avg_time_ratio` (float), `updated_at`; PK `(user_id, sub_skill)` |
| `review_queue` | `id` (UUID PK), `user_id`, `question_id`, `sub_skill`, `band` (int), `interval_days` (int), `due_at` (timestamptz), `repetitions` (int), `status` (`'due' \| 'graduated'`) |
| `mock_attempts` | `id` (UUID PK), `user_id`, `mock_exam_id`, `is_retake` (bool), `status` (`'in_progress' \| 'completed' \| 'abandoned'`), `current_stage` (`'rw_m1' \| 'rw_m2' \| 'break' \| 'math_m1' \| 'math_m2' \| 'done'`), `stage_started_at` (timestamptz), `draft_answers_json` (JSONB map of `question_id -> {answer, flagged}`), `rw_route` (nullable), `math_route` (nullable), `rw_score` (nullable), `math_score` (nullable), `total_score` (nullable), `started_at`, `completed_at` |
| `score_snapshots` | `id` (UUID PK), `user_id`, `source` (`'diagnostic' \| 'drill_milestone' \| 'mock'`), `rw_score` (int), `math_score` (int), `total_score` (int), `uncertainty` (int), `created_at` (recorded on diagnostic completion, every 10 drills, and every first-time mock completion) |
| `bluebook_logs` | `id` (UUID PK), `user_id`, `test_name`, `rw_score` (int), `math_score` (int), `weak_domains` (JSONB array), `notes`, `taken_at` |
| `question_flags` | `id` (UUID PK), `user_id`, `question_id`, `reason`, `created_at`; unique `(user_id, question_id)` |

### RLS, Credential Security, and Legal Protections
- **Password & Credential Safety:**
  - Passwords travel directly over HTTPS/TLS to **Supabase Auth (GoTrue)**, which hashes them with **bcrypt** inside Supabase's isolated `auth.users` schema. EasySAT Python code **never** stores, logs, or retains plaintext passwords in `st.session_state` or Postgres tables.
  - Enforce minimum 8-character passwords in both UI and Supabase Auth settings, and enable Supabase's built-in **auth rate limiting** and **leaked-password check** (HaveIBeenPwned, if enabled on plan) plus email confirmation.
  - **Key separation:** Deployed Streamlit app uses **only** Supabase's `anon` key (`st.secrets`) paired with each logged-in user's JWT; `service_role` key stays strictly in a local gitignored `.env` on the owner's machine for offline CLI publishing.
  - **Data minimization:** Collect **only** email, password (in Supabase Auth), and SAT study activity. Collect no real names, phone numbers, schools, addresses, or birthdates.
  - **Self-service account deletion & export:** Every user table references `auth.users(id) ON DELETE CASCADE`. An Account Settings section provides 1-click JSON export of user study data and a **"Delete My Account"** button backed by a minimal Supabase Edge Function (`delete-account`, verifying the caller's JWT and invoking `auth.admin.deleteUser(uid)`) so both auth credentials and all study records are permanently removed.
  - **Session hygiene:** Log Out calls `supabase.auth.sign_out()` and wipes all auth tokens and user data from `st.session_state`. Never render raw exception tracebacks or secrets in Streamlit UI.
- **Row-Level Security (RLS) & Trust Boundaries:**
  - Content tables (`questions`, `micro_lessons`, `mock_exams`, `mock_exam_items`): `SELECT` allowed for authenticated users when `status = 'active'` / `is_published = true`, **plus** any question already referenced by the user's own `attempts` or an active `mock_attempts` session so historical review never breaks when an item is later flagged or retired. `INSERT`/`UPDATE`/`DELETE` restricted exclusively to Supabase `service_role` (used only by the offline CLI).
  - **Auto-profile creation on signup:** A standard Postgres `SECURITY DEFINER` trigger on `auth.users` (`handle_new_user`) creates the `profiles` row (`target_score`, `tos_version`, `tos_accepted_at`) from signup metadata so email confirmation works cleanly before the user's first authenticated session.
- **Auto-flagging:** A `SECURITY DEFINER` Postgres trigger on `question_flags` flips `questions.status = 'flagged'` when distinct user flag count reaches `>= 3`, keeping `questions` non-writable by regular users.
  - User tables (`profiles`, `attempts`, `user_skill_state`, `review_queue`, `mock_attempts`, `score_snapshots`, `bluebook_logs`, `question_flags`): strict `auth.uid() = user_id` RLS policies for `SELECT`, `INSERT`, and `UPDATE`, with `ON DELETE CASCADE` from `auth.users(id)`.
  - Streamlit runs server-side Python with the user's Supabase JWT attached per session, so `correct_answer` and explanations are never sent to the browser DOM before the user clicks Submit.
  - All user inputs (`spr` text, `bluebook_logs` scores, `question_flags` notes) are validated and sanitized before rendering; `svg_markup` and HTML formatting spans originate exclusively from verified `service_role` content tables, never user input.
- **Legal Pages & Compliance Basics (In-App Terms of Service & Privacy Policy):**
  - **13+ Age Gate (COPPA boundary):** Required signup checkbox confirming the user is at least 13 years old and accepts the Terms of Service and Privacy Policy (persisting `tos_version` and `tos_accepted_at` on `profiles`).
  - **Terms of Service:** Plain-English in-app page stating the app is an educational tool provided "as-is" with no guaranteed SAT score outcome, acceptable use (no scraping/abuse), right to suspend/modify the free service, and the required **College Board trademark disclaimer** (*"SAT® and Bluebook™ are trademarks registered by the College Board, which is not affiliated with, and does not endorse, EasySAT."*).
  - **Privacy Policy:** Plain-English in-app page disclosing exact data stored (email + study history), HTTPS + Supabase Auth password hashing, zero sale/ad sharing of user emails, and instructions for in-app data export and permanent account deletion. *(Note: standard starter templates reduce common risk for a free student app; consult a lawyer before monetizing or collecting payments.)*

---

## 8. Offline Content Pipeline & v1 Seed Scope

To scale original College Board-authentic questions anytime with **$0 extra API cost** (using the owner's existing Gemini Pro subscription) and zero app code changes, the repository includes an offline CLI (`tools/content_pipeline/`) run locally by the owner:

1. **Zero-API-Cost Workflow (Gemini Pro Chat or Manual JSON):**
   - `prompt-author`: Accepts `(pool, section, domain, sub_skill, band, format, count)` or a 147-item full-mock manifest and prints/writes a ready-to-paste blueprint prompt enforcing the exact JSON schema, concise 3-block explanations, trap-type labels on all 3 distractors, SPR rules, optional monochrome SVG markup, and zero copying of official College Board text.
   - `prompt-verify <draft.json>`: Strips answer keys and explanations from the draft JSON and outputs a blind-verifier prompt to paste into a fresh Gemini Pro chat so a clean session solves every item independently and flags ambiguity or bloated explanations.
   - `validate <draft.json> [--blind-answers <blind.json>]`: Runs strict Pydantic schema validation, SPR numeric parsing checks, duplicate detection against existing items, and compares blind-verifier answers against author keys (rejecting mismatches or ambiguity). Writes passing items to a local staging file for quick spot-checking.
   - `publish <verified.json>`: Upserts verified `drill` items, `mock_exams` + `mock_exam_items`, or `micro_lessons` directly into Supabase via `service_role` key. Adding hundreds of new drill questions or full 98-question (147-item) adaptive mocks later requires only running `validate` + `publish` — zero app code edits or redeploys.
   - No paid LLM API SDK or API key is required for v1.

### Initial v1 Starter Bank (Owner Pick: Option 1)
- Ships with a compact, hand-verified starter seed committed in `content/seed/` so the full app works end-to-end immediately:
  - **30 micro-lessons** (1 concise plain-English concept card per canonical sub-skill).
  - **~48–60 hand-verified starter `drill` items** spanning all 8 domains and Bands 1–7 (powering the 16-question baseline diagnostic and immediate multi-session adaptive drills).
  - **1 compact smoke-test `mock` exam** (e.g., 6 items per module × 3 modules per section = 36 isolated `pool = 'mock'` items, shorter module timers configured on `mock_exams`) to verify the complete 2-stage MST routing, timer, autosave, Desmos drawer, and score report end-to-end. Full 98-question (147-item) adaptive mocks use the exact same `mock_exams` / `mock_exam_items` schema and publish anytime via the offline CLI.

---

## 9. Left to the Builder

The following implementation details are intentionally left to the builder during planning and implementation:
- Exact Streamlit file/module structure (`st.navigation` pages vs. sidebar routing) and clean custom CSS for Bluebook-style exam cards.
- Exact `supabase-py` session refresh handling inside `st.session_state` and SQL migration file layout (`supabase/migrations/`).
- Verifying whether College Board's Desmos testing embed URL (`https://www.desmos.com/testing/cb-sat-ap/graphing`) permits third-party iframe embedding (CSP `frame-ancestors`), falling back cleanly to `https://www.desmos.com/calculator` or the official Desmos JS API inside `st.components.v1.html` if blocked.
- Exact SVG generation helpers or prompt guidelines for Math diagrams (coordinate planes, geometry figures, scatterplots) in `tools/content_pipeline/`.
- Unit test layout covering the Elo/Glicko updater, diagnostic section-level seeding, Leitner review selector, SPR numeric/fraction parser, Module 1 → Module 2 routing threshold, retake isolation, score estimator + Band 1–3 cap, and mock-pool isolation invariant.
