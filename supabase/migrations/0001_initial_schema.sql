-- EasySAT initial Postgres schema, Row-Level Security policies, indexes, and triggers.

-- ---------------------------------------------------------------------------
-- 1. Core tables (ordered so all foreign keys resolve cleanly)
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS public.profiles (
    user_id UUID PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
    target_score INTEGER NOT NULL DEFAULT 1500 CHECK (target_score BETWEEN 400 AND 1600),
    diagnostic_completed BOOLEAN NOT NULL DEFAULT FALSE,
    tos_version TEXT NOT NULL DEFAULT '1.0',
    tos_accepted_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT timezone('utc', now())
);

CREATE TABLE IF NOT EXISTS public.questions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    pool TEXT NOT NULL CHECK (pool IN ('drill', 'mock')),
    section TEXT NOT NULL CHECK (section IN ('rw', 'math')),
    domain TEXT NOT NULL,
    sub_skill TEXT NOT NULL,
    band INTEGER NOT NULL CHECK (band BETWEEN 1 AND 7),
    format TEXT NOT NULL CHECK (format IN ('mcq', 'spr')),
    stimulus_md TEXT NOT NULL DEFAULT '',
    svg_markup TEXT,
    prompt_md TEXT NOT NULL,
    choices_json JSONB,
    correct_answer TEXT NOT NULL,
    accepted_spr_answers JSONB,
    explanation_core TEXT NOT NULL,
    explanation_steps TEXT NOT NULL,
    desmos_tip TEXT,
    target_seconds INTEGER NOT NULL CHECK (target_seconds > 0),
    blueprint_tag TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'flagged', 'retired')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT timezone('utc', now())
);

CREATE TABLE IF NOT EXISTS public.micro_lessons (
    sub_skill TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    rule_summary_md TEXT NOT NULL,
    worked_example_md TEXT NOT NULL,
    common_trap_md TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS public.mock_exams (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    slug TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    rw_module_minutes INTEGER NOT NULL DEFAULT 32 CHECK (rw_module_minutes > 0),
    math_module_minutes INTEGER NOT NULL DEFAULT 35 CHECK (math_module_minutes > 0),
    sort_order INTEGER NOT NULL DEFAULT 0,
    is_published BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE IF NOT EXISTS public.mock_exam_items (
    mock_exam_id UUID NOT NULL REFERENCES public.mock_exams(id) ON DELETE CASCADE,
    section TEXT NOT NULL CHECK (section IN ('rw', 'math')),
    module_key TEXT NOT NULL CHECK (module_key IN ('m1', 'm2_easy', 'm2_hard')),
    position INTEGER NOT NULL CHECK (position >= 1),
    question_id UUID NOT NULL REFERENCES public.questions(id) ON DELETE CASCADE,
    PRIMARY KEY (mock_exam_id, section, module_key, position)
);

CREATE TABLE IF NOT EXISTS public.mock_attempts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    mock_exam_id UUID NOT NULL REFERENCES public.mock_exams(id) ON DELETE CASCADE,
    is_retake BOOLEAN NOT NULL DEFAULT FALSE,
    status TEXT NOT NULL DEFAULT 'in_progress' CHECK (status IN ('in_progress', 'completed', 'abandoned')),
    current_stage TEXT NOT NULL DEFAULT 'rw_m1' CHECK (current_stage IN ('rw_m1', 'rw_m2', 'break', 'math_m1', 'math_m2', 'done')),
    stage_started_at TIMESTAMPTZ,
    draft_answers_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    rw_route TEXT CHECK (rw_route IN ('easy', 'hard')),
    math_route TEXT CHECK (math_route IN ('easy', 'hard')),
    rw_score INTEGER CHECK (rw_score BETWEEN 200 AND 800),
    math_score INTEGER CHECK (math_score BETWEEN 200 AND 800),
    total_score INTEGER CHECK (total_score BETWEEN 400 AND 1600),
    started_at TIMESTAMPTZ NOT NULL DEFAULT timezone('utc', now()),
    completed_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS public.attempts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    question_id UUID NOT NULL REFERENCES public.questions(id) ON DELETE CASCADE,
    mode TEXT NOT NULL CHECK (mode IN ('diagnostic', 'drill', 'mock')),
    mock_attempt_id UUID REFERENCES public.mock_attempts(id) ON DELETE CASCADE,
    selected_answer TEXT NOT NULL,
    is_correct BOOLEAN NOT NULL,
    elapsed_seconds INTEGER NOT NULL CHECK (elapsed_seconds >= 0 AND elapsed_seconds <= 600),
    error_reason TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT timezone('utc', now())
);

CREATE TABLE IF NOT EXISTS public.user_skill_state (
    user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    sub_skill TEXT NOT NULL,
    rating DOUBLE PRECISION NOT NULL DEFAULT 1250.0,
    rd DOUBLE PRECISION NOT NULL DEFAULT 250.0,
    attempts_count INTEGER NOT NULL DEFAULT 0 CHECK (attempts_count >= 0),
    recent_misses_streak INTEGER NOT NULL DEFAULT 0 CHECK (recent_misses_streak >= 0),
    avg_time_ratio DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT timezone('utc', now()),
    PRIMARY KEY (user_id, sub_skill)
);

CREATE TABLE IF NOT EXISTS public.review_queue (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    question_id UUID NOT NULL REFERENCES public.questions(id) ON DELETE CASCADE,
    sub_skill TEXT NOT NULL,
    band INTEGER NOT NULL CHECK (band BETWEEN 1 AND 7),
    interval_days INTEGER NOT NULL DEFAULT 1 CHECK (interval_days >= 1),
    due_at TIMESTAMPTZ NOT NULL,
    repetitions INTEGER NOT NULL DEFAULT 0 CHECK (repetitions >= 0),
    status TEXT NOT NULL DEFAULT 'due' CHECK (status IN ('due', 'graduated')),
    UNIQUE (user_id, question_id)
);

CREATE TABLE IF NOT EXISTS public.score_snapshots (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    source TEXT NOT NULL CHECK (source IN ('diagnostic', 'drill_milestone', 'mock')),
    rw_score INTEGER NOT NULL CHECK (rw_score BETWEEN 200 AND 800),
    math_score INTEGER NOT NULL CHECK (math_score BETWEEN 200 AND 800),
    total_score INTEGER NOT NULL CHECK (total_score BETWEEN 400 AND 1600),
    uncertainty INTEGER NOT NULL CHECK (uncertainty >= 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT timezone('utc', now())
);

CREATE TABLE IF NOT EXISTS public.bluebook_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    test_name TEXT NOT NULL,
    rw_score INTEGER NOT NULL CHECK (rw_score BETWEEN 200 AND 800),
    math_score INTEGER NOT NULL CHECK (math_score BETWEEN 200 AND 800),
    weak_domains JSONB NOT NULL DEFAULT '[]'::jsonb,
    notes TEXT NOT NULL DEFAULT '',
    taken_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS public.question_flags (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    question_id UUID NOT NULL REFERENCES public.questions(id) ON DELETE CASCADE,
    reason TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT timezone('utc', now()),
    UNIQUE (user_id, question_id)
);

-- ---------------------------------------------------------------------------
-- 2. Indexes
-- ---------------------------------------------------------------------------

CREATE INDEX IF NOT EXISTS idx_questions_pool_section_subskill_band_status
    ON public.questions (pool, section, sub_skill, band, status);

CREATE INDEX IF NOT EXISTS idx_attempts_user_created
    ON public.attempts (user_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_attempts_user_question
    ON public.attempts (user_id, question_id);

CREATE INDEX IF NOT EXISTS idx_review_queue_user_due
    ON public.review_queue (user_id, due_at);

CREATE INDEX IF NOT EXISTS idx_mock_attempts_user_exam_started
    ON public.mock_attempts (user_id, mock_exam_id, started_at DESC);

CREATE INDEX IF NOT EXISTS idx_score_snapshots_user_created
    ON public.score_snapshots (user_id, created_at ASC);

CREATE INDEX IF NOT EXISTS idx_bluebook_logs_user_taken
    ON public.bluebook_logs (user_id, taken_at DESC);

-- ---------------------------------------------------------------------------
-- 3. Row-Level Security (RLS)
-- ---------------------------------------------------------------------------

ALTER TABLE public.profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.questions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.micro_lessons ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.mock_exams ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.mock_exam_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.attempts ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.user_skill_state ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.review_queue ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.mock_attempts ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.score_snapshots ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.bluebook_logs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.question_flags ENABLE ROW LEVEL SECURITY;

-- Content tables: read-only for authenticated users; writes strictly via service_role.

DROP POLICY IF EXISTS questions_select_authenticated ON public.questions;
CREATE POLICY questions_select_authenticated
    ON public.questions
    FOR SELECT
    TO authenticated
    USING (
        status = 'active'
        OR EXISTS (
            SELECT 1
            FROM public.attempts a
            WHERE a.question_id = questions.id
              AND a.user_id = auth.uid()
        )
        OR EXISTS (
            SELECT 1
            FROM public.mock_exam_items mei
            JOIN public.mock_attempts ma
              ON ma.mock_exam_id = mei.mock_exam_id
            WHERE mei.question_id = questions.id
              AND ma.user_id = auth.uid()
        )
    );

DROP POLICY IF EXISTS micro_lessons_select_authenticated ON public.micro_lessons;
CREATE POLICY micro_lessons_select_authenticated
    ON public.micro_lessons
    FOR SELECT
    TO authenticated
    USING (TRUE);

DROP POLICY IF EXISTS mock_exams_select_authenticated ON public.mock_exams;
CREATE POLICY mock_exams_select_authenticated
    ON public.mock_exams
    FOR SELECT
    TO authenticated
    USING (
        is_published = TRUE
        OR EXISTS (
            SELECT 1
            FROM public.mock_attempts ma
            WHERE ma.mock_exam_id = mock_exams.id
              AND ma.user_id = auth.uid()
        )
    );

DROP POLICY IF EXISTS mock_exam_items_select_authenticated ON public.mock_exam_items;
CREATE POLICY mock_exam_items_select_authenticated
    ON public.mock_exam_items
    FOR SELECT
    TO authenticated
    USING (
        EXISTS (
            SELECT 1
            FROM public.mock_exams me
            WHERE me.id = mock_exam_items.mock_exam_id
              AND (
                  me.is_published = TRUE
                  OR EXISTS (
                      SELECT 1
                      FROM public.mock_attempts ma
                      WHERE ma.mock_exam_id = me.id
                        AND ma.user_id = auth.uid()
                  )
              )
        )
    );

-- User tables: strict auth.uid() = user_id isolation across SELECT, INSERT, UPDATE.

DROP POLICY IF EXISTS profiles_select_own ON public.profiles;
CREATE POLICY profiles_select_own
    ON public.profiles FOR SELECT TO authenticated
    USING (auth.uid() = user_id);

DROP POLICY IF EXISTS profiles_insert_own ON public.profiles;
CREATE POLICY profiles_insert_own
    ON public.profiles FOR INSERT TO authenticated
    WITH CHECK (auth.uid() = user_id);

DROP POLICY IF EXISTS profiles_update_own ON public.profiles;
CREATE POLICY profiles_update_own
    ON public.profiles FOR UPDATE TO authenticated
    USING (auth.uid() = user_id)
    WITH CHECK (auth.uid() = user_id);

DROP POLICY IF EXISTS attempts_select_own ON public.attempts;
CREATE POLICY attempts_select_own
    ON public.attempts FOR SELECT TO authenticated
    USING (auth.uid() = user_id);

DROP POLICY IF EXISTS attempts_insert_own ON public.attempts;
CREATE POLICY attempts_insert_own
    ON public.attempts FOR INSERT TO authenticated
    WITH CHECK (
        auth.uid() = user_id
        AND (
            mock_attempt_id IS NULL
            OR EXISTS (
                SELECT 1
                FROM public.mock_attempts ma
                WHERE ma.id = mock_attempt_id
                  AND ma.user_id = auth.uid()
            )
        )
    );

DROP POLICY IF EXISTS attempts_update_own ON public.attempts;
CREATE POLICY attempts_update_own
    ON public.attempts FOR UPDATE TO authenticated
    USING (auth.uid() = user_id)
    WITH CHECK (
        auth.uid() = user_id
        AND (
            mock_attempt_id IS NULL
            OR EXISTS (
                SELECT 1
                FROM public.mock_attempts ma
                WHERE ma.id = mock_attempt_id
                  AND ma.user_id = auth.uid()
            )
        )
    );

DROP POLICY IF EXISTS user_skill_state_select_own ON public.user_skill_state;
CREATE POLICY user_skill_state_select_own
    ON public.user_skill_state FOR SELECT TO authenticated
    USING (auth.uid() = user_id);

DROP POLICY IF EXISTS user_skill_state_insert_own ON public.user_skill_state;
CREATE POLICY user_skill_state_insert_own
    ON public.user_skill_state FOR INSERT TO authenticated
    WITH CHECK (auth.uid() = user_id);

DROP POLICY IF EXISTS user_skill_state_update_own ON public.user_skill_state;
CREATE POLICY user_skill_state_update_own
    ON public.user_skill_state FOR UPDATE TO authenticated
    USING (auth.uid() = user_id)
    WITH CHECK (auth.uid() = user_id);

DROP POLICY IF EXISTS review_queue_select_own ON public.review_queue;
CREATE POLICY review_queue_select_own
    ON public.review_queue FOR SELECT TO authenticated
    USING (auth.uid() = user_id);

DROP POLICY IF EXISTS review_queue_insert_own ON public.review_queue;
CREATE POLICY review_queue_insert_own
    ON public.review_queue FOR INSERT TO authenticated
    WITH CHECK (auth.uid() = user_id);

DROP POLICY IF EXISTS review_queue_update_own ON public.review_queue;
CREATE POLICY review_queue_update_own
    ON public.review_queue FOR UPDATE TO authenticated
    USING (auth.uid() = user_id)
    WITH CHECK (auth.uid() = user_id);

DROP POLICY IF EXISTS mock_attempts_select_own ON public.mock_attempts;
CREATE POLICY mock_attempts_select_own
    ON public.mock_attempts FOR SELECT TO authenticated
    USING (auth.uid() = user_id);

DROP POLICY IF EXISTS mock_attempts_insert_own ON public.mock_attempts;
CREATE POLICY mock_attempts_insert_own
    ON public.mock_attempts FOR INSERT TO authenticated
    WITH CHECK (auth.uid() = user_id);

DROP POLICY IF EXISTS mock_attempts_update_own ON public.mock_attempts;
CREATE POLICY mock_attempts_update_own
    ON public.mock_attempts FOR UPDATE TO authenticated
    USING (auth.uid() = user_id)
    WITH CHECK (auth.uid() = user_id);

DROP POLICY IF EXISTS score_snapshots_select_own ON public.score_snapshots;
CREATE POLICY score_snapshots_select_own
    ON public.score_snapshots FOR SELECT TO authenticated
    USING (auth.uid() = user_id);

DROP POLICY IF EXISTS score_snapshots_insert_own ON public.score_snapshots;
CREATE POLICY score_snapshots_insert_own
    ON public.score_snapshots FOR INSERT TO authenticated
    WITH CHECK (auth.uid() = user_id);

DROP POLICY IF EXISTS score_snapshots_update_own ON public.score_snapshots;
CREATE POLICY score_snapshots_update_own
    ON public.score_snapshots FOR UPDATE TO authenticated
    USING (auth.uid() = user_id)
    WITH CHECK (auth.uid() = user_id);

DROP POLICY IF EXISTS bluebook_logs_select_own ON public.bluebook_logs;
CREATE POLICY bluebook_logs_select_own
    ON public.bluebook_logs FOR SELECT TO authenticated
    USING (auth.uid() = user_id);

DROP POLICY IF EXISTS bluebook_logs_insert_own ON public.bluebook_logs;
CREATE POLICY bluebook_logs_insert_own
    ON public.bluebook_logs FOR INSERT TO authenticated
    WITH CHECK (auth.uid() = user_id);

DROP POLICY IF EXISTS bluebook_logs_update_own ON public.bluebook_logs;
CREATE POLICY bluebook_logs_update_own
    ON public.bluebook_logs FOR UPDATE TO authenticated
    USING (auth.uid() = user_id)
    WITH CHECK (auth.uid() = user_id);

DROP POLICY IF EXISTS question_flags_select_own ON public.question_flags;
CREATE POLICY question_flags_select_own
    ON public.question_flags FOR SELECT TO authenticated
    USING (auth.uid() = user_id);

DROP POLICY IF EXISTS question_flags_insert_own ON public.question_flags;
CREATE POLICY question_flags_insert_own
    ON public.question_flags FOR INSERT TO authenticated
    WITH CHECK (auth.uid() = user_id);

DROP POLICY IF EXISTS question_flags_update_own ON public.question_flags;
CREATE POLICY question_flags_update_own
    ON public.question_flags FOR UPDATE TO authenticated
    USING (auth.uid() = user_id)
    WITH CHECK (auth.uid() = user_id);

-- ---------------------------------------------------------------------------
-- 4. SECURITY DEFINER Triggers
-- ---------------------------------------------------------------------------

-- Auto-create profiles row at signup so email-confirmation users have metadata persisted upfront.
CREATE OR REPLACE FUNCTION public.handle_new_user()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    v_target_score INTEGER := 1500;
    v_tos_version TEXT := '1.0';
    v_tos_accepted_at TIMESTAMPTZ := timezone('utc', now());
    v_raw_target TEXT;
    v_raw_tos_at TEXT;
BEGIN
    v_raw_target := NEW.raw_user_meta_data ->> 'target_score';
    IF v_raw_target IS NOT NULL AND v_raw_target ~ '^\d+$' THEN
        v_target_score := LEAST(1600, GREATEST(400, v_raw_target::INTEGER));
    END IF;

    IF NULLIF(NEW.raw_user_meta_data ->> 'tos_version', '') IS NOT NULL THEN
        v_tos_version := NEW.raw_user_meta_data ->> 'tos_version';
    END IF;

    v_raw_tos_at := NEW.raw_user_meta_data ->> 'tos_accepted_at';
    IF v_raw_tos_at IS NOT NULL THEN
        BEGIN
            v_tos_accepted_at := v_raw_tos_at::TIMESTAMPTZ;
        EXCEPTION WHEN others THEN
            v_tos_accepted_at := timezone('utc', now());
        END;
    END IF;

    INSERT INTO public.profiles (user_id, target_score, diagnostic_completed, tos_version, tos_accepted_at)
    VALUES (NEW.id, v_target_score, FALSE, v_tos_version, v_tos_accepted_at)
    ON CONFLICT (user_id) DO NOTHING;

    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS on_auth_user_created ON auth.users;
CREATE TRIGGER on_auth_user_created
    AFTER INSERT ON auth.users
    FOR EACH ROW
    EXECUTE FUNCTION public.handle_new_user();

-- Auto-flag active questions once 3+ distinct users flag them without granting write access to questions.
CREATE OR REPLACE FUNCTION public.auto_flag_question()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    v_flag_count INTEGER;
BEGIN
    SELECT COUNT(DISTINCT user_id)
      INTO v_flag_count
      FROM public.question_flags
     WHERE question_id = NEW.question_id;

    IF v_flag_count >= 3 THEN
        UPDATE public.questions
           SET status = 'flagged'
         WHERE id = NEW.question_id
           AND status = 'active';
    END IF;

    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS on_question_flag_inserted ON public.question_flags;
CREATE TRIGGER on_question_flag_inserted
    AFTER INSERT ON public.question_flags
    FOR EACH ROW
    EXECUTE FUNCTION public.auto_flag_question();
